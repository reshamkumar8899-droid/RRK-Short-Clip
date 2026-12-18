"""Fetch a video from a link, but only from a channel you are allowed to clip.

The order of operations is the point of this module:

1. the channel's metadata is optional: `allowed_sources` supplies a credit, a
   source URL and a facecam box when present, but an unlisted channel is allowed;
2. the link's metadata is read with `yt-dlp --dump-json` *before* any bytes are
   fetched, and the uploader must match the channel you named. A link to somebody
   else's video is refused here, not after a 2 GB download;
3. live streams still running and videos over the length cap are refused;
   a finished live stream's chat replay is downloaded when available;
4. only then is the video downloaded, at 1080p maximum.

Browser cookies are optional. When `fetch.cookies_from_browser` is set, yt-dlp
extracts them itself, in memory; this module only ever passes the browser name
(and an optional profile) and never reads, logs or writes cookie data.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from .util import log, warn

# Refuse anything longer than this unless config says otherwise. Four hours is
# already 240 minutes of transcription on CPU.
DEFAULT_MAX_HOURS = 4.0
# 1080p is the ceiling: a Short is 1080x1920, so a bigger source is wasted bytes.
MAX_HEIGHT = 1080
# yt-dlp can read a signed-in browser's cookie jar in memory. Only these names
# are accepted, so a stray config value can never become an unexpected argv.
BROWSERS = ("firefox", "chrome", "edge", "brave")


class FetchError(RuntimeError):
    """A fetch that must not proceed. The message always says why."""


# --------------------------------------------------------------------- metadata


def have_ytdlp() -> tuple[bool, str]:
    """(installed?, version string) - used by doctor and as a preflight check."""
    try:
        import yt_dlp

        return True, str(yt_dlp.version.__version__)
    except ImportError:
        pass
    for exe in ("yt-dlp", "yt-dlp.exe"):
        try:
            p = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            continue
        if p.returncode == 0 and p.stdout.strip():
            return True, p.stdout.strip()
    return False, ""


def _run(args: list[str], timeout: int | None = None) -> subprocess.CompletedProcess:
    """Run yt-dlp through *this* interpreter, so the venv install is the one used."""
    return subprocess.run(
        [sys.executable, "-m", "yt_dlp", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _browser_name(spec: str) -> str:
    """The browser part of a 'browser[:profile]' spec, for messages only."""
    return str(spec or "").split(":", 1)[0].strip() or "the browser"


def cookies_setting(cfg, override: str | None = None) -> str:
    """Validated `--cookies-from-browser` value for this run, or '' for off.

    A CLI override, when given, wins for one run - including an explicit empty
    value, which switches cookies off. Only the browser name and an optional
    profile name are ever built here; cookie data stays inside yt-dlp.
    """
    raw = override if override is not None else cfg("fetch.cookies_from_browser", "")
    browser = str(raw or "").strip().lower()
    if not browser:
        return ""
    if browser not in BROWSERS:
        raise FetchError(
            f"unknown browser {browser!r} for cookies-from-browser - use one of: "
            + ", ".join(BROWSERS)
        )
    profile = str(cfg("fetch.browser_profile", "") or "").strip()
    if not profile:
        return browser
    # A profile is a name, not a path: yt-dlp joins a/b/c itself. ':' is its
    # separator and line breaks (or paths) here could only confuse it.
    if any(ch in profile for ch in ":\\/\r\n"):
        raise FetchError(
            "fetch.browser_profile must be a profile name (for example 'Profile 1'), "
            "not a path and not a ':' list"
        )
    return f"{browser}:{profile}"


def _cookie_args(cookies_from_browser: str) -> list[str]:
    """yt-dlp flags for reusing a browser's cookies. Only the browser name is
    passed - yt-dlp reads the cookie jar itself, so nothing secret is ever
    logged or stored by this module."""
    browser = str(cookies_from_browser or "").strip()
    return ["--cookies-from-browser", browser] if browser else []


def _cookie_failure_message(spec: str, p: subprocess.CompletedProcess) -> str | None:
    """A safe replacement for yt-dlp's own error when cookies were requested.

    yt-dlp's cookie errors can quote cookie-database paths and keyring details,
    so they are never echoed. Returns None for an unrelated failure, which then
    uses the normal error path.
    """
    text = f"{p.stderr or ''}\n{p.stdout or ''}".lower()
    browser = _browser_name(spec)
    other = next((name for name in BROWSERS if name != browser), "chrome")
    if "sign in to confirm" in text or "not a bot" in text:
        return (
            f"YouTube asked for a sign-in while using cookies from {browser}. Make "
            f"sure you are signed in there, or try another browser (for example "
            f"{other}) - no cookie data is printed or saved."
        )
    if any(marker in text for marker in ("cookie", "decrypt", "dpapi", "keyring")):
        return (
            f"could not read cookies from {browser}. Try another browser (for "
            f"example {other}) with fetch.cookies_from_browser, and sign in to "
            "YouTube there first. No cookie data is printed or saved."
        )
    return None


def _dump_metadata(
    url: str, timeout: int = 120, cookies_from_browser: str = ""
) -> dict:
    """Read the video's metadata without downloading it."""
    ok, _ = have_ytdlp()
    if not ok:
        raise FetchError(
            "yt-dlp is not installed. Install it with:\n"
            "  .\\.venv\\Scripts\\python.exe -m pip install yt-dlp\n"
            "(or `winget install yt-dlp`), then rerun."
        )
    try:
        p = _run(
            [
                "--dump-json",
                "--no-playlist",
                "--no-warnings",
                *_cookie_args(cookies_from_browser),
                url,
            ],
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise FetchError(f"yt-dlp timed out reading {url}") from None
    except (OSError, subprocess.SubprocessError) as exc:
        raise FetchError(f"could not run yt-dlp: {exc}") from None

    if p.returncode != 0:
        if cookies_from_browser:
            safe = _cookie_failure_message(cookies_from_browser, p)
            if safe:
                raise FetchError(safe)
        detail = (p.stderr or p.stdout or "").strip().splitlines()
        tail = detail[-1] if detail else f"exit code {p.returncode}"
        raise FetchError(f"yt-dlp could not read that link: {tail}")

    line = next((ln for ln in (p.stdout or "").splitlines() if ln.strip().startswith("{")), "")
    if not line:
        raise FetchError("yt-dlp returned no metadata for that link")
    try:
        return json.loads(line)
    except ValueError as exc:
        raise FetchError(f"yt-dlp returned unreadable metadata: {exc}") from None


# ------------------------------------------------------------------- the checks


def _norm(text: str) -> str:
    """Loose comparison key, so '@Aansh.AI' and 'aansh_ai' are one name."""
    return re.sub(r"[\s_.\-@]+", "", str(text or "").lower())


def uploader_matches(channel: str, meta: dict, expected_id: str = "") -> bool:
    """True when the link's uploader is the channel that was named.

    When the allow-list records a `channel_id`, that id is the only thing that
    counts: a display name can be changed, or copied by an impostor, but a UC...
    id cannot. Without an id this falls back to a name comparison, which is
    convenient but weaker - the caller warns about that.
    """
    if expected_id:
        actual = str(meta.get("channel_id") or "").strip()
        # An exact, case-sensitive id match. No normalisation: ids are opaque.
        return bool(actual) and actual == expected_id.strip()

    wanted = _norm(channel)
    if not wanted:
        return False
    candidates = {
        _norm(meta.get("uploader")),
        _norm(meta.get("channel")),
        _norm(meta.get("uploader_id")),
        _norm(meta.get("channel_id")),
    }
    candidates.discard("")
    return wanted in candidates


def check_length(meta: dict, max_hours: float) -> None:
    duration = meta.get("duration")
    if not isinstance(duration, (int, float)) or duration <= 0:
        # A live stream that is still running has no duration; that is caught below.
        return
    limit = max_hours * 3600.0
    if duration > limit:
        hours = duration / 3600.0
        raise FetchError(
            f"that video is {hours:.1f} hours long; the limit is {max_hours:g} hours. "
            "Raise fetch.max_hours in config.json if you really want to transcribe it "
            "(expect a long CPU run)."
        )


def parse_timecode(text: str) -> float:
    """HH:MM:SS, MM:SS or plain seconds -> seconds. Rejects nonsense loudly."""
    raw = str(text or "").strip()
    if not raw:
        raise FetchError("empty timecode - use HH:MM:SS (for example 00:12:30)")
    parts = raw.split(":")
    if len(parts) > 3 or any(not part.strip() for part in parts):
        raise FetchError(f"{raw!r} is not a timecode - use HH:MM:SS, MM:SS or seconds")
    try:
        values = [float(part) for part in parts]
    except ValueError:
        raise FetchError(f"{raw!r} is not a timecode - use HH:MM:SS, MM:SS or seconds") from None
    if any(value < 0 for value in values):
        raise FetchError(f"{raw!r} is negative - the range must move forward")
    if len(values) == 1:
        return values[0]
    if len(values) == 2:
        return values[0] * 60.0 + values[1]
    hours, minutes, seconds = values
    if minutes >= 60 or seconds >= 60:
        raise FetchError(f"{raw!r} is not a timecode - minutes and seconds stop at 59")
    return hours * 3600.0 + minutes * 60.0 + seconds


def parse_range(
    start: str | None, end: str | None, duration: float | None
) -> tuple[float, float] | None:
    """Validate --start/--end. Returns None when neither was given."""
    if (start is None) != (end is None):
        raise FetchError("pass both --start and --end, or neither - a range needs two ends")
    if start is None:
        return None
    begin = parse_timecode(start)
    finish = parse_timecode(end)
    if finish <= begin:
        raise FetchError(
            f"--end ({end}) must be after --start ({start}); that range is empty or backwards"
        )
    if isinstance(duration, (int, float)) and duration > 0 and finish > float(duration) + 0.5:
        raise FetchError(
            f"--end ({end}) is past the end of that video "
            f"({int(float(duration) // 60)}m {int(float(duration) % 60):02d}s)."
        )
    return begin, finish


def _hms(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _file_time(seconds: float) -> str:
    """HHhMMmSS, safe for a Windows file name (colons are not)."""
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}h{minutes:02d}m{secs:02d}"


def check_live(meta: dict) -> None:
    """Refuse a stream that is still running: there is no end to clip."""
    if meta.get("is_live") is True:
        raise FetchError(
            "that is a live stream that is still running. Wait until it ends and the VOD "
            "appears, then fetch the VOD link - a running stream has no fixed length to clip."
        )
    # yt-dlp sets live_status=was_live for a finished stream, which is fine.
    if str(meta.get("live_status") or "") == "is_live":
        raise FetchError("that stream is still live; fetch the recording once it ends.")


# ------------------------------------------------------------------ the download


def _format_selector(max_height: int = MAX_HEIGHT) -> str:
    """Best video up to 1080p, plus the best audio; never a 4K file."""
    return (
        f"bestvideo[height<={max_height}][ext=mp4]+bestaudio[ext=m4a]/"
        f"bestvideo[height<={max_height}]+bestaudio/"
        f"best[height<={max_height}]/best"
    )


def build_download_args(
    url: str,
    out_tmpl: str,
    max_height: int = MAX_HEIGHT,
    section: tuple[float, float] | None = None,
    cookies_from_browser: str = "",
) -> list[str]:
    """yt-dlp arguments. A section downloads only that slice of the video.

    `--force-keyframes-at-cuts` is what makes the cut land on a frame boundary
    instead of the nearest keyframe tens of seconds away.
    """
    args = [
        "--no-playlist",
        "--no-warnings",
        # yt-dlp skips a file it already has; a fetch always means download.
        "--force-overwrites",
        "--newline",
        "-f", _format_selector(max_height),
        "--merge-output-format", "mp4",
        "-o", out_tmpl,
    ]
    if section:
        begin, finish = section
        args += [
            "--download-sections",
            f"*{_hms(begin)}-{_hms(finish)}",
            "--force-keyframes-at-cuts",
        ]
    args += _cookie_args(cookies_from_browser)
    args.append(url)
    return args


def build_chat_args(
    url: str,
    out_tmpl: str,
    cookies_from_browser: str = "",
) -> list[str]:
    """yt-dlp arguments that fetch only the finished stream's chat replay."""
    args = [
        "--no-playlist",
        "--no-warnings",
        "--skip-download",
        "--write-subs",
        "--sub-langs", "live_chat",
        "--sub-format", "json",
        "--force-overwrites",
        "-o", out_tmpl,
    ]
    args += _cookie_args(cookies_from_browser)
    args.append(url)
    return args


def _download_chat(url: str, video: Path, cookies_from_browser: str = "") -> Path | None:
    """Chat is optional: a failure warns and leaves the audio/LLM path alone."""
    base = str(video.with_suffix(""))
    out_tmpl = base + ".%(ext)s"
    before = {path.name for path in video.parent.glob("*.json")}
    log("downloading the live-chat replay ...")
    try:
        p = _run(build_chat_args(url, out_tmpl, cookies_from_browser))
    except (FileNotFoundError, subprocess.SubprocessError) as exc:
        warn(f"could not download the live-chat replay: {exc}")
        return None
    if p.returncode != 0:
        if cookies_from_browser:
            safe = _cookie_failure_message(cookies_from_browser, p)
            if safe:
                warn(safe)
                return None
        warn("live-chat replay was not available; clipping from audio and transcript only")
        return None

    fresh = [
        path for path in video.parent.glob("*.json")
        if path.name not in before and "chat" in path.name.lower()
    ]
    if not fresh:
        warn("yt-dlp wrote no live-chat file; clipping from audio and transcript only")
        return None
    fresh.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    target = video.with_suffix(".live_chat.json")
    if fresh[0].resolve() != target.resolve():
        fresh[0].replace(target)
    return target


def _download(
    url: str,
    dest_dir: Path,
    max_height: int = MAX_HEIGHT,
    section: tuple[float, float] | None = None,
    cookies_from_browser: str = "",
) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    # The range is part of the name so two ranges of one video never collide.
    suffix = ""
    if section:
        suffix = f"-{_file_time(section[0])}-{_file_time(section[1])}"
    out_tmpl = str(dest_dir / f"%(id)s-%(title).60s{suffix}.%(ext)s")

    # Remember what was already here: this folder is shared by every fetch, so
    # "the newest .mp4" can be somebody else's download.
    before = {p.name for p in dest_dir.glob("*.mp4")}

    args = build_download_args(url, out_tmpl, max_height, section, cookies_from_browser)
    where = "range" if section else "whole video"
    log(f"downloading {where} (max {max_height}p) ...")
    try:
        p = _run(args)
    except FileNotFoundError:
        raise FetchError("could not run the yt-dlp module - is it installed in this venv?") from None
    if p.returncode != 0:
        if cookies_from_browser:
            safe = _cookie_failure_message(cookies_from_browser, p)
            if safe:
                raise FetchError(safe)
        tail = [ln for ln in (p.stderr or "").splitlines() if ln.strip()]
        detail = tail[-1] if tail else f"exit code {p.returncode}"
        raise FetchError(f"download failed: {detail}")

    fresh = sorted(
        (p for p in dest_dir.glob("*.mp4") if p.name not in before),
        key=lambda f: f.stat().st_mtime,
        reverse=True,
    )
    if fresh:
        return fresh[0]
    files = sorted(dest_dir.glob("*.mp4"), key=lambda f: f.stat().st_mtime, reverse=True)
    if not files:
        raise FetchError(f"the download reported success but no .mp4 appeared in {dest_dir}")
    return files[0]


def find_download(folder: Path, video_id: str) -> dict | None:
    """The record of an earlier whole-video download, if its file is still there.

    The record is written last, so its presence means the download completed.
    """
    if not video_id:
        return None
    for record in folder.glob("*.fetch.json"):
        if not record.name.startswith(f"{video_id}-"):
            continue
        try:
            info = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        # Next to the record, not the recorded path: the project may have moved.
        video = record.with_name(record.name[: -len(".fetch.json")] + ".mp4")
        if isinstance(info, dict) and info.get("start") is None and video.is_file():
            return {**info, "file": str(video)}
    return None


# ------------------------------------------------------------------- public API


def fetch(
    cfg,
    channel: str,
    url: str,
    do_clip: bool = False,
    max_hours: float | None = None,
    max_height: int = MAX_HEIGHT,
    start: str | None = None,
    end: str | None = None,
    cookies_from_browser: str | None = None,
    download_chat: bool | None = None,
    metadata: dict | None = None,
    reuse: bool = False,
) -> dict:
    """Download one video. Returns a dict describing what was saved.

    `reuse` returns an earlier complete download of the same video when there is one.
    """
    from . import clip as clipmod
    from . import sources

    declared_channel = str(channel or "").strip()
    url = str(url or "").strip()
    if not url:
        raise FetchError("no --url given")
    if not url.lower().startswith(("http://", "https://")):
        raise FetchError(f"'{url}' is not a link - pass the full https:// video URL")

    # Optional: reuse the logged-in browser's cookies for gated links. Only the
    # browser name (and profile) is passed to yt-dlp; this process never reads
    # the cookie jar, and the CLI value wins over config for this run.
    cookies = cookies_setting(cfg, cookies_from_browser)
    if cookies:
        log(f"using browser cookies: {cookies}")

    # Metadata first, so a wrong link costs nothing. When no --channel was given,
    # trust the video's own uploader and use that for the credit/clip step.
    meta = metadata if metadata is not None else _dump_metadata(url, cookies_from_browser=cookies)
    channel = declared_channel or str(
        meta.get("channel") or meta.get("uploader") or meta.get("uploader_id") or "unknown"
    ).strip()
    allowed = sources.resolve(cfg, channel)
    log(f"channel: {allowed.name}" + (f" ({allowed.campaign})" if allowed.campaign else ""))

    if declared_channel:
        expected_id = str(getattr(allowed, "channel_id", "") or "").strip()
        if not expected_id:
            warn(
                f"allowed_sources[{allowed.name!r}] has no channel_id, so this link is matched by "
                "display name only. A name can be changed or copied by an impostor - add the UC... id "
                f'to be certain:\n  "{allowed.name}": {{ "channel_id": "UC..." }}'
            )
        if not uploader_matches(channel, meta, expected_id):
            if expected_id:
                raise FetchError(
                    f"that link belongs to channel id "
                    f"'{meta.get('channel_id') or 'unknown'}' "
                    f"({meta.get('uploader') or meta.get('channel') or 'unknown channel'}), "
                    f"not the recorded id '{expected_id}' for '{channel}'. Refusing.\n"
                    f"  title: {meta.get('title') or '-'}"
                )
            raise FetchError(
                f"that link belongs to "
                f"'{meta.get('uploader') or meta.get('channel') or 'an unknown channel'}', "
                f"not '{channel}'. Refusing: only the channel you named may be clipped.\n"
                f"  title: {meta.get('title') or '-'}"
            )

    # 3. length and live checks, still before any bytes are fetched
    limit = float(max_hours if max_hours is not None else cfg("fetch.max_hours", DEFAULT_MAX_HOURS))
    check_live(meta)
    section = parse_range(start, end, meta.get("duration"))
    if section:
        span = section[1] - section[0]
        # The cap applies to what is being downloaded, not to the whole video.
        if span > limit * 3600.0:
            raise FetchError(
                f"the requested range is {span / 3600.0:.1f} hours; the limit is {limit:g} "
                "hours. Shorten the range or raise fetch.max_hours in config.json."
            )
        log(f"range: {_hms(section[0])}-{_hms(section[1])} ({span:.1f}s of the video)")
    else:
        check_length(meta, limit)

    # 4. download
    dest_dir = (
        cfg.dir("paths.downloads", "work/downloads")
        if cfg("paths.downloads", "")
        else cfg.dir("paths.work", "work") / "downloads"
    )
    if reuse and not section:
        earlier = find_download(dest_dir, str(meta.get("id") or ""))
        if earlier:
            log(f"already downloaded: {earlier['file']}")
            return earlier
    path = _download(url, dest_dir, max_height, section, cookies)
    log(f"saved: {path}")

    # Finished live streams have a chat replay. It sits next to the video, so the
    # clip step finds it automatically and blends chat peaks into moment scoring.
    replay = bool(meta.get("was_live")) or str(meta.get("live_status") or "") == "was_live"
    want_chat = (
        download_chat
        if download_chat is not None
        else bool(cfg("fetch.live_chat", True))
    )
    chat_path = None
    if replay and want_chat:
        chat_path = _download_chat(url, path, cookies)
        if chat_path:
            log(f"chat replay: {chat_path.name}")
            if section:
                shift = path.with_name(path.stem + ".chat_offset.json")
                shift.write_text(
                    json.dumps({"offset": round(section[0], 3)}), encoding="utf-8"
                )

    info = {
        "file": str(path),
        "id": meta.get("id") or "",
        "url": url,
        "title": meta.get("title") or path.stem,
        "channel": meta.get("channel") or meta.get("uploader") or channel,
        "uploader": meta.get("uploader") or "",
        "channel_id": meta.get("channel_id") or "",
        # With --start/--end this is the saved range, not the whole video.
        "duration": (
            round(section[1] - section[0], 3) if section else meta.get("duration")
        ),
        "source_duration": meta.get("duration"),
        "start": round(section[0], 3) if section else None,
        "end": round(section[1], 3) if section else None,
        "range_seconds": round(section[1] - section[0], 3) if section else None,
        "width": meta.get("width"),
        "height": meta.get("height"),
        "live_replay": replay,
        "chat": str(chat_path) if chat_path else "",
        # YouTube's "most replayed" graph and the view count, for the heat graph.
        "heatmap": meta.get("heatmap") or [],
        "view_count": meta.get("view_count"),
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }

    # The download metadata sits next to the video, so a later run (or a rerender)
    # can prove where the file came from.
    sidecar = path.with_suffix(".fetch.json")
    sidecar.write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
    log(f"metadata: {sidecar.name}")

    if do_clip:
        log("clipping the download ...")
        results = clipmod.clip_video(
            path,
            cfg,
            channel=allowed.name,
            source_url=url,
        )
        info["clips"] = [r.get("file") for r in results]
        # Say plainly where the clips went.
        if results:
            log(f"clipped {len(results)} short(s) - saved to out/")
        else:
            warn("the download produced no clips")

    return info
