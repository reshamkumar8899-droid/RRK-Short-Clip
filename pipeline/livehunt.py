"""Watch a YouTube live stream's chat and clip the moments it went wild.

The flow mirrors how a viewer would hunt for highlights:

1. the link must be live right now - `yt-dlp --dump-json` is read first, and a
   finished video is refused before anything is recorded;
2. `chat_downloader` streams the running stream's chat directly (yt-dlp's
   `live_chat` subtitles only exist on finished VODs), and each message is
   weighted: normal 1.0, member 1.5, superchats 2-10 by amount;
3. messages are counted in `moments.chat_bucket` windows (10s by default) and a
   bucket that runs `--threshold` times its rolling baseline is a spike;
4. spikes are written to `work/livehunt/<stream-id>/` as they arrive, so a
   Ctrl+C or a crash never loses the moments already found;
5. when the hunt ends, each spike is saved as a 30s-before / 60s-after window
   and clipped with the normal clip pipeline. A finished stream goes through
   `fetch`; one that is still running is read from its rewind window.

Only counts and weights ever leave the chat: message text and authors are never
logged, stored, or printed. Browser cookies follow `fetch`'s rules too - only the
browser name is ever passed, and no cookie data is read, logged or written here.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from . import fetch, livestream
from .util import log, short_hash, warn

# A spike is this many times the rolling average, unless a paid/member message
# is in the bucket - those are already weighted, so 2x is enough.
DEFAULT_THRESHOLD = 3.0
PAID_RATIO = 2.0 / 3.0
MIN_SPACING = 60.0
BASELINE_BUCKETS = 12
# Watched time needed before "more than usual" means anything.
WARMUP_BUCKETS = 3
# An unattended hunt ignores smaller moments: in a quiet chat two messages are 10x.
TIMED_MIN_MESSAGES = 5
WINDOW_BEFORE = 30.0
WINDOW_AFTER = 60.0
# Once chat is flowing, a heartbeat proves the monitor is not frozen.
CHAT_PROGRESS_NOTICE = 60.0
# A superchat's weight grows with its amount, but never dominates the bucket.
PAID_BASE = 2.0
PAID_PER_UNIT = 0.1
PAID_CAP = 8.0
MEMBER_WEIGHT = 1.5


class HuntError(RuntimeError):
    """A hunt that must not proceed. The message always says why."""


# ------------------------------------------------------------------ the detector


def _paid_bar(threshold: float) -> float:
    return max(1.5, float(threshold) * PAID_RATIO)


class SpikeDetector:
    """Counts weighted chat messages per bucket and keeps the spikes.

    The baseline is the mean of the previous `baseline_buckets` buckets, so a
    spike does not raise the bar that detects it. `seeded` spikes are an
    interrupted run's findings: they are kept, and a new candidate within
    `min_spacing` of one is merged instead of counted twice.
    """

    def __init__(
        self,
        threshold: float = DEFAULT_THRESHOLD,
        bucket: float = 10.0,
        min_spacing: float = MIN_SPACING,
        baseline_buckets: int = BASELINE_BUCKETS,
        seeded: list[dict] | None = None,
    ):
        self.threshold = float(threshold) if float(threshold) > 0 else DEFAULT_THRESHOLD
        self.bucket = max(1.0, float(bucket))
        self.min_spacing = max(0.0, float(min_spacing))
        self.baseline_buckets = max(1, int(baseline_buckets))
        self.spikes: list[dict] = [dict(spike) for spike in (seeded or [])]
        self._counts: dict[int, int] = {}
        self._weights: dict[int, float] = {}
        self._paid: set[int] = set()
        self._closed = 0
        self._first: int | None = None
        self.last_time = max(
            (float(spike.get("time_seconds") or 0.0) for spike in self.spikes),
            default=0.0,
        )

    def add(self, when: float, weight: float = 1.0, paid: bool = False) -> None:
        when = max(0.0, float(when))
        index = int(when // self.bucket)
        self._first = index if self._first is None else min(self._first, index)
        self._counts[index] = self._counts.get(index, 0) + 1
        self._weights[index] = self._weights.get(index, 0.0) + float(weight)
        if paid or float(weight) > 1.0:
            self._paid.add(index)
        self.last_time = max(self.last_time, when)

    def _baseline(self, index: int) -> float:
        # Nothing is known about the time before the first message: a hunt usually
        # joins midway, and counting that time as silence makes every chat a spike.
        low = max(self._first or 0, index - self.baseline_buckets)
        if index - low < WARMUP_BUCKETS:
            return 0.0
        values = [self._weights.get(bucket, 0.0) for bucket in range(low, index)]
        return sum(values) / len(values) if values else 0.0

    def _nearest(self, seconds: float) -> dict | None:
        if not self.spikes:
            return None
        return min(self.spikes, key=lambda spike: abs(float(spike.get("time_seconds") or 0.0) - seconds))

    def _evaluate(self, index: int) -> dict | None:
        baseline = self._baseline(index)
        if baseline <= 0.0:
            return None
        rate = self._weights.get(index, 0.0) / baseline
        bar = _paid_bar(self.threshold) if index in self._paid else self.threshold
        if rate < bar:
            return None
        spike = {
            "time_seconds": round((index + 0.5) * self.bucket, 1),
            "rate_multiple": round(rate, 2),
            "message_count": int(self._counts.get(index, 0)),
            "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        existing = self._nearest(spike["time_seconds"])
        if existing is not None:
            gap = abs(float(existing.get("time_seconds") or 0.0) - spike["time_seconds"])
            if gap <= self.min_spacing:
                # One event, not two: keep the stronger reading.
                if spike["rate_multiple"] > float(existing.get("rate_multiple") or 0.0):
                    existing.update(spike)
                return None
        self.spikes.append(spike)
        return spike

    def advance(self, now: float | None = None) -> list[dict]:
        """Evaluate every bucket that has fully passed by `now`."""
        now = self.last_time if now is None else float(now)
        complete = int(now // self.bucket)
        found: list[dict] = []
        while self._closed < complete:
            spike = self._evaluate(self._closed)
            if spike:
                found.append(spike)
            self._closed += 1
        return found

    def flush(self) -> list[dict]:
        """Score the final bucket too - the stream has stopped, so it is complete."""
        return self.advance(self.last_time + self.bucket)


def detect(
    entries,
    threshold: float = DEFAULT_THRESHOLD,
    bucket: float = 10.0,
    min_spacing: float = MIN_SPACING,
) -> list[dict]:
    """Offline spike detection over (when, weight[, paid]) tuples."""
    detector = SpikeDetector(threshold=threshold, bucket=bucket, min_spacing=min_spacing)
    for entry in entries:
        when, weight = float(entry[0]), float(entry[1])
        paid = bool(entry[2]) if len(entry) > 2 else False
        detector.add(when, weight, paid)
    detector.flush()
    return detector.spikes


# -------------------------------------------------------------------- the stream


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _hms(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def stream_id(meta: dict, url: str = "") -> str:
    """The video id, or a stable stand-in when yt-dlp did not report one."""
    found = str((meta or {}).get("id") or "").strip()
    if found and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", found):
        return found
    return "stream-" + short_hash(str(url or ""))


def _metadata(url: str, cookies: str = "") -> dict:
    try:
        return fetch._dump_metadata(url, cookies_from_browser=cookies)
    except fetch.FetchError as exc:
        raise HuntError(str(exc)) from None


def check_live(meta: dict) -> None:
    """Refuse anything that is not live right now - there is no chat to watch."""
    if meta.get("is_live") is True:
        return
    if str(meta.get("live_status") or "") == "is_live":
        return
    raise HuntError(
        "that link is not live - Live Hunt only watches a stream that is running "
        "right now. Wait until it starts, then paste the live URL (a finished VOD "
        "can be clipped with the normal fetch command)."
    )


# ------------------------------------------------------------------- the session


def session_dir(cfg, sid: str) -> Path:
    return cfg.dir("paths.work", "work") / "livehunt" / sid


def _merge_spikes(*groups) -> list[dict]:
    merged: list[dict] = []
    seen: set[float] = set()
    for group in groups:
        for spike in group or []:
            if not isinstance(spike, dict):
                continue
            when = round(float(spike.get("time_seconds") or 0.0), 1)
            if when in seen:
                continue
            seen.add(when)
            merged.append(dict(spike))
    merged.sort(key=lambda spike: float(spike.get("time_seconds") or 0.0))
    return merged


class HuntSession:
    """The on-disk state of one stream: session.json + spikes.json."""

    def __init__(self, cfg, sid: str, url: str, channel: str = "", title: str = ""):
        self.sid = sid
        self.root = session_dir(cfg, sid)
        self.path = self.root / "session.json"
        self.spikes_path = self.root / "spikes.json"
        previous = _read_json(self.path)
        if not isinstance(previous, dict):
            previous = {}
        self.spikes = _merge_spikes(
            previous.get("spikes"), _read_json(self.spikes_path)
        )
        self.data = {
            "stream_id": sid,
            "stream_url": url,
            "channel": channel or str(previous.get("channel") or ""),
            "title": title or str(previous.get("title") or ""),
            "started_at": previous.get("started_at") or _now(),
            "ended_at": None,
            "spikes": self.spikes,
            "clips_made": int(previous.get("clips_made") or 0),
        }
        self.save()

    def save(self) -> None:
        self.data["spikes"] = self.spikes
        _write_json(self.spikes_path, self.spikes)
        _write_json(self.path, self.data)

    def add_spike(self, spike: dict) -> None:
        if self.known(spike.get("time_seconds")):
            return
        self.spikes.append(spike)
        self.spikes.sort(key=lambda item: float(item.get("time_seconds") or 0.0))
        self.save()

    def known(self, seconds, tolerance: float = 1.0) -> bool:
        try:
            target = float(seconds)
        except (TypeError, ValueError):
            return False
        return any(
            abs(float(spike.get("time_seconds") or 0.0) - target) <= tolerance
            for spike in self.spikes
        )

    def finish(self, duration: float | None = None) -> None:
        self.data["ended_at"] = _now()
        if duration is not None:
            self.data["duration_seconds"] = round(float(duration), 1)
        self.save()


# ------------------------------------------------------------------- the monitor


def _announce(spike: dict, bucket: float = 10.0) -> None:
    log(
        f"[SPIKE] {_hms(spike['time_seconds'])} \u2014 chat rate "
        f"{spike['rate_multiple']:.1f}x average "
        f"({spike['message_count']} messages in {bucket:.0f}s)"
    )


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.SubprocessError:
        proc.kill()


def _weight(item) -> tuple[float, bool]:
    """(weight, paid) for one chat item. Text is never read."""
    try:
        amount = float(getattr(item, "amountValue", 0) or 0)
    except (TypeError, ValueError):
        amount = 0.0
    kind = str(getattr(item, "type", "") or "").lower()
    member = "sponsor" in kind or "member" in kind
    author = getattr(item, "author", None)
    if getattr(author, "isChatSponsor", False):
        member = True

    weight = 1.0
    if amount > 0:
        weight = PAID_BASE + min(amount * PAID_PER_UNIT, PAID_CAP)
    if member:
        weight = max(weight, MEMBER_WEIGHT)
    return weight, bool(amount or member)


def video_id(url: str) -> str:
    """The 11-character video id from a watch, /live/, youtu.be or embed link."""
    text = str(url or "").strip()
    match = re.search(r"(?:v=|/live/|/embed/|youtu\.be/|/shorts/)([A-Za-z0-9_-]{11})", text)
    if match:
        return match.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", text):
        return text
    raise HuntError(
        f"could not read a video id from {text!r}. Pass the full live stream link, "
        "for example https://www.youtube.com/watch?v=XXXXXXXXXXX or "
        "https://youtube.com/live/XXXXXXXXXXX"
    )


def stream_start(meta: dict) -> float | None:
    """When the stream began, in epoch seconds (release_timestamp or timestamp)."""
    for key in ("release_timestamp", "timestamp"):
        value = (meta or {}).get(key)
        try:
            started = float(value)
        except (TypeError, ValueError):
            continue
        if started > 0:
            return started
    return None


def _message_seconds(item, started_at: float | None, monitor_start: float) -> float:
    """Seconds since the stream started, for detector.add().

    pytchat gives an epoch-milliseconds `timestamp`; the clip step downloads a
    range of the video, so the time must be stream-relative, not wall-clock.
    """
    try:
        epoch_ms = float(getattr(item, "timestamp", 0) or 0)
    except (TypeError, ValueError):
        epoch_ms = 0.0
    if epoch_ms > 0 and started_at is not None:
        return max(0.0, epoch_ms / 1000.0 - started_at)
    return max(0.0, time.monotonic() - monitor_start)


def _monitor(
    url: str,
    detector: SpikeDetector,
    root: Path,
    cookies: str = "",
    meta: dict | None = None,
    stop_after: int = 0,
    max_minutes: float = 0,
) -> str:
    """Stream the live chat until the stream ends. Returns 'ended' or 'stopped'."""
    try:
        import pytchat
    except ImportError:
        raise HuntError(
            "pytchat is not installed. Install it with:\n"
            "  .\\.venv\\Scripts\\python.exe -m pip install pytchat"
        ) from None

    vid = video_id(url)
    started_at = stream_start(meta or {})
    if started_at is None:
        warn(
            "the stream metadata has no start time, so chat times are measured "
            "from this monitor instead of the stream start"
        )

    log("connecting to the live chat ...")
    try:
        chat = pytchat.create(video_id=vid)
    except Exception as exc:  # noqa: BLE001 - pytchat raises many types
        raise HuntError(
            f"could not connect to the live chat: {exc}. Check that the stream is "
            "running and has a chat panel; a members-only chat may need cookies."
        ) from None

    limit = max(0, int(stop_after or 0))
    messages = 0
    started = time.monotonic()
    next_progress = CHAT_PROGRESS_NOTICE

    def publish(found) -> None:
        for spike in found:
            _announce(spike, detector.bucket)
            _write_json(root / "spikes.json", detector.spikes)

    try:
        while chat.is_alive():
            try:
                batch = chat.get()
            except KeyboardInterrupt:
                raise
            except Exception as exc:  # noqa: BLE001 - the connection dropped
                if messages == 0:
                    raise HuntError(f"could not read the live chat: {exc}") from None
                warn(f"the live chat stopped after {messages} messages ({exc})")
                break
            for item in batch.sync_items():
                when = _message_seconds(item, started_at, started)
                weight, paid = _weight(item)
                detector.add(when, weight, paid=paid)
                messages += 1
                publish(detector.advance())

                if time.monotonic() - started >= next_progress:
                    log(f"chat active ({messages} messages)")
                    next_progress += CHAT_PROGRESS_NOTICE

            if max_minutes and time.monotonic() - started >= max_minutes * 60:
                log(f"watched for {max_minutes:g} minutes - stopping the hunt")
                return "stopped"

            # Enough moments: stop watching and let the clip step take over.
            if limit and len(detector.spikes) >= limit:
                log(f"found {len(detector.spikes)} moments - stopping the hunt")
                return "stopped"
    finally:
        try:
            chat.terminate()
        except Exception:  # noqa: BLE001 - terminating must never mask an error
            pass
        # The last bucket only closes here; its spikes still need announcing.
        publish(detector.flush())
    return "ended"


# ----------------------------------------------------------------- the clipping


def _wall_clock(meta: dict, spike: dict) -> float | None:
    """When the spike happened, in epoch seconds."""
    started = stream_start(meta)
    if started is not None:
        return started + float(spike.get("time_seconds") or 0.0)
    # No start time: spike times count from the monitor, but each one was also
    # stamped with the clock when it was found.
    try:
        return datetime.fromisoformat(str(spike.get("timestamp_utc") or "")).timestamp()
    except ValueError:
        return None


def _save_live(cfg, meta: dict, spike: dict) -> dict:
    """Save the window around a spike from a stream that is still running."""
    when = _wall_clock(meta, spike)
    if when is None:
        raise HuntError("the time of this moment is unknown")
    seconds = int(float(spike.get("time_seconds") or 0.0))
    folder = cfg.dir("paths.work", "work") / "downloads"
    path = folder / f"{stream_id(meta)}-live-{_hms(seconds).replace(':', '-')}.mp4"
    length = livestream.save_window(meta, when - WINDOW_BEFORE, when + WINDOW_AFTER, path)
    log(f"saved: {path} ({length:.0f}s)")
    return {"file": str(path), "channel": meta.get("channel") or meta.get("uploader") or ""}


def _clip_all(cfg, url: str, channel: str, spikes: list[dict], cookies: str = "") -> int:
    """Download a window around each spike and run the normal clip pipeline."""
    from . import clip as clipmod

    made = 0
    for index, spike in enumerate(spikes, start=1):
        moment = float(spike.get("time_seconds") or 0.0)
        start = max(0.0, moment - WINDOW_BEFORE)
        end = moment + WINDOW_AFTER
        log(f"[{index}/{len(spikes)}] downloading {_hms(start)}-{_hms(end)} ...")
        try:
            # Asked again for every moment: the stream can end while we clip.
            meta = fetch._dump_metadata(url, cookies_from_browser=cookies)
            if livestream.is_live(meta):
                info = _save_live(cfg, meta, spike)
            else:
                info = fetch.fetch(
                    cfg,
                    channel,
                    url,
                    start=_hms(start),
                    end=_hms(end),
                    cookies_from_browser=cookies or None,
                    download_chat=False,
                    metadata=meta,
                )
        except (fetch.FetchError, OSError, RuntimeError, ValueError) as exc:
            warn(f"could not download the moment at {_hms(moment)}: {exc}")
            continue
        path = Path(str(info.get("file") or ""))
        if not path.exists():
            warn(f"the download for {_hms(moment)} produced no file")
            continue
        log(f"clipping {path.name} ...")
        try:
            results = clipmod.clip_video(
                path,
                cfg,
                channel=str(info.get("channel") or channel or ""),
                source_url=url,
            )
        except (OSError, RuntimeError, ValueError) as exc:
            warn(f"could not clip the moment at {_hms(moment)}: {exc}")
            continue
        made += len(results)
        # Recorded per moment, so a resumed hunt does not clip it a second time.
        spike["source"] = str(path)
        spike["clips"] = [str(item.get("file") or "") for item in results]
        log(f"made {len(results)} clip(s) from {_hms(moment)}")
    return made


def _ask_yes(question: str) -> bool:
    try:
        answer = input(question).strip().lower()
    except EOFError:
        return False
    return answer in ("", "y", "yes")


def top_spikes(spikes: list[dict], top: int = 0) -> list[dict]:
    """The strongest `top` spikes by chat rate, ties going to more messages.

    The result keeps the stream's time order, so the clip log reads left to right.
    """
    limit = max(0, int(top or 0))
    if not limit or len(spikes) <= limit:
        return list(spikes)
    ranked = sorted(
        spikes,
        key=lambda spike: (
            float(spike.get("rate_multiple") or 0.0),
            int(spike.get("message_count") or 0),
        ),
        reverse=True,
    )[:limit]
    chosen = {float(spike.get("time_seconds") or 0.0) for spike in ranked}
    return [spike for spike in spikes if float(spike.get("time_seconds") or 0.0) in chosen]


# -------------------------------------------------------------------- public API


def hunt(
    cfg,
    url: str,
    channel: str | None = None,
    threshold: float = DEFAULT_THRESHOLD,
    auto_clip: bool = False,
    cookies_from_browser: str | None = None,
    stop_after: int = 0,
    top: int = 0,
    max_minutes: float = 0,
) -> dict:
    """Watch one live stream and optionally clip its chat spikes."""
    url = str(url or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        raise HuntError(f"'{url}' is not a link - pass the full https:// live stream URL")

    try:
        cookies = fetch.cookies_setting(cfg, cookies_from_browser)
    except fetch.FetchError as exc:
        raise HuntError(str(exc)) from None
    if cookies:
        log(f"using browser cookies: {cookies}")

    meta = _metadata(url, cookies)
    check_live(meta)

    sid = stream_id(meta, url)
    title = str(meta.get("title") or "")
    owner = str(meta.get("channel") or meta.get("uploader") or "")
    log(f"live: {title or sid}" + (f" ({owner})" if owner else ""))

    session = HuntSession(cfg, sid, url, channel=str(channel or owner), title=title)
    if session.spikes:
        log(f"resuming: {len(session.spikes)} moment(s) already found")

    # A timed hunt returns to the same stream again and again. What an earlier one
    # left behind is probably past the rewind window, so only new moments count.
    skipped = {spike.get("time_seconds") for spike in session.spikes} if max_minutes else set()

    bucket = float(cfg("moments.chat_bucket", 10) or 10)
    detector = SpikeDetector(
        threshold=threshold,
        bucket=bucket,
        seeded=session.spikes,
    )

    try:
        limits = {"max_minutes": max_minutes} if max_minutes else {}
        _monitor(url, detector, session.root, cookies, meta, stop_after, **limits)
    except KeyboardInterrupt:
        print()  # clean line after ^C
        warn("stopped - saving what was found")
    finally:
        for spike in detector.spikes:
            session.add_spike(spike)
        session.save()

    duration = max(
        [float(detector.last_time or 0.0)]
        + [float(spike.get("time_seconds") or 0.0) for spike in session.spikes]
    )
    log(f"Found {len(session.spikes)} moments in {_hms(duration)} of stream")

    try:
        if session.spikes:
            if not auto_clip:
                auto_clip = _ask_yes("Download and clip these moments? (Y/N): ")
            if auto_clip:
                unclipped = [
                    spike for spike in session.spikes
                    if not spike.get("clips")
                    and spike.get("time_seconds") not in skipped
                    and (not max_minutes or int(spike.get("message_count") or 0) >= TIMED_MIN_MESSAGES)
                ]
                chosen = top_spikes(unclipped, top)
                if len(chosen) < len(unclipped):
                    log(f"keeping the top {len(chosen)} moment(s) by chat rate:")
                    for spike in chosen:
                        log(
                            f"  {_hms(spike.get('time_seconds') or 0.0)} - "
                            f"{float(spike.get('rate_multiple') or 0.0):.1f}x "
                            f"({int(spike.get('message_count') or 0)} messages)"
                        )
                made = _clip_all(
                    cfg, url, session.data.get("channel") or "", chosen, cookies
                )
                session.data["clips_made"] = (
                    int(session.data.get("clips_made") or 0) + made
                )
                log(f"{made} clip(s) saved to out/")
            else:
                log("nothing downloaded - the moments are saved in " + str(session.root))
    finally:
        session.finish(duration)
    return session.data
