"""Hands-free mode: new videos and live streams in, private YouTube Shorts out.

One run does this, in order:

1. upload clips that an earlier run could not upload;
2. clip the video links that were pasted by hand;
3. look at every channel in `channels.txt`;
4. hunt the chat of a channel that is live right now, for a limited time;
5. clip videos and finished streams that appeared since the last run;
6. upload each clip as private.

Nothing here ever opens a browser, asks a question or publishes publicly: a run is
started by Windows Task Scheduler with nobody watching. Anything that needs a
person (a Google sign-in, an unconfirmed upload) is kept and reported instead.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from . import (
    cleanup,
    clip,
    fetch,
    livehunt,
    livestream,
    runlock,
    studio_publish,
    templates,
    vidiq,
)
from . import state as ledger
from .config import ROOT, Cfg
from .util import log, warn

TASK_NAME = "Shorts Studio Auto"
LISTED = 10  # newest entries read per channel tab
MAX_TRIES = 3

DEFAULTS = {
    "videos_per_run": 2,
    "clips_per_video": 3,
    "template": "creator-reel",
    "gameplay_only": False,
    "min_minutes": 3,
    "max_age_days": 3,
    "live": True,
    "live_minutes": 60,
    "live_moments": 3,
    "keep_days": 14,
}

CHANNELS_HELP = """\
# Channels to clip automatically, one per line. For example:
#   https://www.youtube.com/@channelname
#   @channelname
# Lines that start with # are ignored.
# Only list channels you own or have permission to clip.
"""


class AutoError(RuntimeError):
    """The run cannot start. The message says why."""


# ---------------------------------------------------------------------- channels


def channels_path(cfg) -> Path:
    return cfg.file("auto.channels_file", "channels.txt")


def channel_url(text: str) -> str:
    """'@name', 'name' or any link to the channel -> its plain channel link."""
    raw = str(text or "").strip()
    match = re.fullmatch(
        r"(?:(?:https?://)?(?:www\.|m\.)?youtube\.com/)?"
        r"(@[\w.\-]+|channel/UC[\w\-]{22}|(?:c|user)/[\w.\-]+)"
        r"(?:/(?:videos|streams|shorts|live|featured|playlists|community)?)?(?:\?.*)?",
        raw,
    )
    if match:
        return f"https://www.youtube.com/{match.group(1)}"
    if re.fullmatch(r"[\w.\-]{3,}", raw) and "youtube.com" not in raw:
        return f"https://www.youtube.com/@{raw}"
    raise AutoError(f"{raw!r} is not a YouTube channel - use a link like https://www.youtube.com/@name")


def read_channels(cfg) -> list[str]:
    path = channels_path(cfg)
    if not path.exists():
        path.write_text(CHANNELS_HELP, encoding="utf-8")
    found: list[str] = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            url = channel_url(line)
        except AutoError as exc:
            warn(f"channels.txt: {exc}")
            continue
        if url.lower() not in (known.lower() for known in found):
            found.append(url)
    return found


def add_channel(cfg, text: str) -> str:
    url = channel_url(text)
    if url.lower() in (known.lower() for known in read_channels(cfg)):
        return url
    path = channels_path(cfg)
    current = path.read_text(encoding="utf-8-sig")
    if current and not current.endswith("\n"):
        current += "\n"
    path.write_text(f"{current}{url}\n", encoding="utf-8")
    return url


def remove_channel(cfg, text: str) -> bool:
    url = channel_url(text).lower()
    path = channels_path(cfg)
    read_channels(cfg)
    kept, removed = [], False
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        try:
            same = not line.strip().startswith("#") and channel_url(line).lower() == url
        except AutoError:
            same = False
        removed = removed or same
        if not same:
            kept.append(line)
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    return removed


# ------------------------------------------------------------------------- state


def folder(cfg) -> Path:
    path = cfg.dir("paths.work", "work") / "auto"
    path.mkdir(parents=True, exist_ok=True)
    return path


class Memory:
    """What earlier runs did: videos seen, clips waiting, downloads to tidy."""

    def __init__(self, cfg):
        self.path = folder(cfg) / "state.json"
        data: dict = {}
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except ValueError as exc:
                # Starting over would clip and upload everything a second time.
                raise AutoError(f"{self.path} is damaged ({exc}); fix or delete it") from None
        self.channels: list = data.get("channels", [])
        self.videos: dict = data.get("videos", {})
        self.clips: list = data.get("clips", [])
        self.downloads: dict = data.get("downloads", {})
        self.last_run: dict = data.get("last_run", {})

    def save(self) -> None:
        partial = self.path.with_suffix(".tmp")
        partial.write_text(
            json.dumps(
                {
                    "channels": self.channels,
                    "videos": self.videos,
                    "clips": self.clips,
                    "downloads": self.downloads,
                    "last_run": self.last_run,
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        os.replace(partial, self.path)

    def waiting(self) -> list[dict]:
        return [item for item in self.clips if item["status"] == "waiting"]

    def add_clips(self, files: list[str]) -> None:
        self.clips += [{"file": str(f), "status": "waiting"} for f in files]


@contextlib.contextmanager
def single_run(cfg):
    """Only one run at a time."""
    with runlock.hold(folder(cfg) / "lock") as held:
        if not held:
            raise AutoError("an automatic run is already in progress")
        yield


# ----------------------------------------------------------------- pasted links


def read_link(text: str) -> tuple[str, str]:
    """(key, url) of a pasted video link. YouTube links are reduced to the video."""
    url = str(text or "").strip().strip("\"'<>")
    if not re.match(r"https?://", url) and re.match(r"(www\.|m\.)?(youtube\.com|youtu\.be)/", url):
        url = "https://" + url
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or re.search(r"\s", url):
        raise AutoError(f"{text!r} is not a link - copy the full https:// link of the video")
    if re.search(r"(^|\.)(youtube\.com|youtu\.be)$", parts.hostname):
        try:
            video = livehunt.video_id(url)
        except livehunt.HuntError:
            raise AutoError(
                "that YouTube link is not a single video. Open the video and copy its link "
                "(a channel goes into the channel list instead)"
            ) from None
        return video, f"https://www.youtube.com/watch?v={video}"
    return url, url


def add_link(cfg, text: str) -> str:
    """Put a link in the inbox. Separate from the state file, which a run may hold."""
    _, url = read_link(text)
    with (folder(cfg) / "links.txt").open("a", encoding="utf-8") as inbox:
        inbox.write(url + "\n")
    return url


def uploads_dir(cfg) -> Path:
    """Videos sent from the phone or PC app."""
    path = cfg.dir("paths.work", "work") / "uploads"
    path.mkdir(parents=True, exist_ok=True)
    return path


def add_file(cfg, name: str) -> str:
    """Queue a video that is already in the uploads folder."""
    if Path(name).name != name or not (uploads_dir(cfg) / name).is_file():
        raise AutoError(f"no uploaded video {name!r}")
    with (folder(cfg) / "links.txt").open("a", encoding="utf-8") as inbox:
        inbox.write(f"upload:{name}\n")
    return name


def take_links(cfg, memory: Memory) -> None:
    """Move pasted links from the inbox into the queue."""
    inbox = folder(cfg) / "links.txt"
    taken = inbox.with_name("links.taken.txt")  # still there if a run was cut off
    for _ in range(2):
        if taken.exists():
            for line in taken.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    _queue_link(memory, line)
            memory.save()
            taken.unlink()
        if inbox.exists():
            os.replace(inbox, taken)


def _queue_link(memory: Memory, line: str) -> None:
    if line.startswith("upload:"):
        name = line[len("upload:"):].strip()
        # "<id>-<title>.mp4"
        memory.videos[f"upload:{name}"] = {
            "status": "new", "asked": True, "title": Path(name).stem.partition("-")[2] or name,
            "url": "", "file": name, "found_at": time.time(), "tries": 0,
        }
        return
    key, url = read_link(line)
    known = memory.videos.get(key, {})
    if known.get("status") == "done":
        log(f"already clipped, skipped: {known.get('title') or url}")
        return
    if known.get("asked") and known["status"] == "new":
        return
    memory.videos[key] = {
        "status": "new", "asked": True, "title": known.get("title") or "", "url": url,
        "found_at": time.time(), "tries": 0,
    }


def clip_link(cfg, memory: Memory, key: str, settings: dict, cookies: str) -> int:
    """Clip a pasted link: a video, or the chat moments of a stream that is live."""
    entry = memory.videos[key]
    if entry.get("file"):
        return clip_video(cfg, memory, key, settings)
    meta = None
    # A failure is left to clip_video, which records it and counts the attempt.
    with contextlib.suppress(fetch.FetchError):
        meta = fetch._dump_metadata(entry["url"], cookies_from_browser=cookies)
        entry["title"] = str(meta.get("title") or "")
    if not (meta and livestream.is_live(meta) and "youtube.com/" in entry["url"]):
        return clip_video(cfg, memory, key, settings, meta)
    made = hunt_live(cfg, memory, key, settings)
    if not made:
        entry["tries"] += 1
        entry["problem"] = "no busy chat moment was found while it was live"
        if entry["tries"] >= MAX_TRIES:
            entry["status"] = "failed"
        memory.save()
    return made


# ------------------------------------------------------------------- discovering


def list_tab(url: str, tab: str, cookies: str = "") -> list[dict] | None:
    """The newest entries of a channel tab, newest first. None = could not read it."""
    try:
        p = fetch._run(
            ["--flat-playlist", "--dump-json", "--no-warnings", "--playlist-end", str(LISTED),
             *fetch._cookie_args(cookies), f"{url}/{tab}"],
            timeout=180,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if p.returncode != 0:
        # A channel that never streamed has no such tab. That is an empty list.
        return [] if f"does not have a {tab} tab" in (p.stderr or "") else None
    rows = []
    for line in (p.stdout or "").splitlines():
        with contextlib.suppress(ValueError):
            row = json.loads(line)
            if row.get("id"):
                rows.append(row)
    return rows


def discover(memory: Memory, url: str, tabs: list[list[dict]], settings: dict) -> list[str]:
    """Queue what is new on one channel. Returns the ids that are live right now."""
    first_time = url.lower() not in memory.channels
    live: list[str] = []
    fresh: list[dict] = []
    for rows in tabs:
        reached_known = False
        for row in rows:
            video = row["id"]
            known = memory.videos.get(video)
            if row.get("live_status") in ("is_live", "is_upcoming"):
                if row["live_status"] == "is_live":
                    live.append(video)
                # Remembered, so it is recognised as new once it has finished.
                memory.videos.setdefault(video, {"status": "live"})
                continue
            if known and known["status"] != "live":
                reached_known = True
                continue
            entry = {
                "status": "new",
                "title": row.get("title") or "",
                "url": f"https://www.youtube.com/watch?v={video}",
                "found_at": time.time(),
                "tries": 0,
            }
            if reached_known and not known:
                # Below a video we already knew, so it is older, not new.
                entry["status"] = "old"
            elif row.get("duration") and row["duration"] < settings["min_minutes"] * 60:
                entry["status"] = "short"
            else:
                fresh.append(entry)
            memory.videos[video] = entry
    if first_time:
        # A newly added channel starts with its latest video, not its back catalogue.
        for entry in fresh[1:]:
            entry["status"] = "old"
        memory.channels.append(url.lower())
    return live


# ---------------------------------------------------------------------- uploading


def upload_waiting(cfg, memory: Memory) -> str:
    """Upload waiting clips as private. Returns what stopped it, or ''."""
    waiting = memory.waiting()
    if not waiting:
        return ""
    path = studio_publish.account_path(cfg, "youtube")
    if not path.is_file():
        return "YouTube is not connected. Open Shorts Studio, go to Settings and connect YouTube."
    account = json.loads(path.read_text(encoding="utf-8"))
    for item in waiting:
        video = Path(item["file"])
        if not video.is_file() or not video.with_suffix(".json").is_file():
            item["status"] = "deleted"  # reviewed and thrown away
            memory.save()
            continue
        meta = json.loads(video.with_suffix(".json").read_text(encoding="utf-8-sig"))
        body = {
            "account_id": account["id"],
            "file": str(video),
            "title": str(meta.get("title") or video.stem)[:100],
            "description": str(meta.get("description") or "#Shorts")[:5000],
            "tags": _tags(meta.get("tags")),
            "privacy": "private",
            "cover_seconds": round(float(meta.get("duration") or 0) * 0.45, 2),
        }
        try:
            result = studio_publish.publish(cfg, "youtube", body)
        except Exception as exc:  # noqa: BLE001 - every failure has to be survivable
            reason = _upload_problem(cfg, body, exc, item)
            memory.save()
            if reason:
                return reason
            continue
        item.update(status="uploaded", url=result.get("studio_url") or result.get("url") or "")
        log(f"uploaded as private: {video.name}")
        memory.save()
    return ""


def _tags(tags) -> list[str]:
    """YouTube allows 500 characters of tags in total."""
    kept: list[str] = []
    for tag in (str(t).strip() for t in tags or []):
        if tag and len(kept) < 15 and sum(len(t) + 3 for t in kept) + len(tag) + 3 <= 450:
            kept.append(tag)
    return kept


def _upload_problem(cfg, body: dict, exc: Exception, item: dict) -> str:
    """Decide what a failed upload means. Returns a reason to stop, or '' to go on."""
    from publishers.base import redact

    text = redact(str(exc).splitlines()[0] if str(exc) else type(exc).__name__)[:300]
    if type(exc).__name__ == "RefreshError":
        return "the Google sign-in expired. Open Shorts Studio, go to Settings and connect YouTube again."
    if "daily limit" in text or "daily YouTube API quota" in text:
        # Google refused it outright, so it was certainly not posted.
        with contextlib.suppress(Exception):
            studio_publish.publish(cfg, "youtube", body, "reset")
        return "today's YouTube upload limit is reached. The rest is uploaded next time."
    try:
        unconfirmed = studio_publish.publish(cfg, "youtube", body, "status")["pending"]
    except Exception:  # noqa: BLE001
        unconfirmed = False
    if unconfirmed:
        # It may be on YouTube. Only a person can tell, so never send it twice.
        item.update(status="check", problem=text)
        warn(f"{Path(item['file']).name}: upload is unconfirmed, check it in Web Studio ({text})")
        return ""
    if isinstance(exc, OSError) or type(exc).__name__ in ("TransportError", "ServerNotFoundError"):
        return f"YouTube could not be reached ({text}). The clips are uploaded next time."
    item["tries"] = item.get("tries", 0) + 1
    item["problem"] = text
    if item["tries"] >= MAX_TRIES:
        item["status"] = "failed"
    warn(f"{Path(item['file']).name}: {text}")
    return ""


# ----------------------------------------------------------------------- clipping


def run_config(cfg, settings: dict, clips: int):
    """The normal config with the automatic-mode choices on top."""
    name = settings["template"]
    if name not in templates.list_names():
        if name:
            warn(f"auto.template {name!r} does not exist; using the look in config.json")
        name = ""
    cfg = Cfg({
        **cfg.data,
        "clips_per_video": clips,
        "moments": {**(cfg("moments", {}) or {}), "require_game": bool(settings["gameplay_only"])},
        "studio": {**(cfg("studio", {}) or {}), "batch": "", "template": name},
    })
    return templates.apply_look(cfg, templates.load_look(name)) if name else cfg


def budget(cfg, memory: Memory) -> int:
    """How many more clips can still be uploaded today."""
    limit = int(cfg("publish.youtube.daily_limit", 6))
    if limit <= 0:
        return 1000
    return max(0, limit - ledger.uploads_today("youtube") - len(memory.waiting()))


def clip_video(cfg, memory: Memory, video: str, settings: dict, meta: dict | None = None) -> int:
    entry = memory.videos[video]
    entry["tries"] = entry.get("tries", 0) + 1
    memory.save()
    count = min(settings["clips_per_video"], budget(cfg, memory))
    log(f"=== {entry['title'] or video} ===")
    began = datetime.now(timezone.utc).replace(microsecond=0)
    try:
        if entry.get("file"):
            info = {"file": str(uploads_dir(cfg) / entry["file"]), "channel": "",
                    "fetched_at": datetime.now(timezone.utc).isoformat()}
        else:
            info = fetch.fetch(cfg, "", entry["url"], metadata=meta, reuse=True)
        if datetime.fromisoformat(info["fetched_at"]) >= began:
            # Only what this mode downloaded itself is tidied up later.
            memory.downloads[info["file"]] = time.time()
        results = clip.clip_video(
            Path(info["file"]),
            run_config(cfg, settings, count),
            channel=info["channel"],
            count=count,
            source_url=entry["url"],
        )
    except Exception as exc:  # noqa: BLE001 - one bad video must not stop the rest
        entry["problem"] = str(exc).splitlines()[0][:300] if str(exc) else type(exc).__name__
        entry["status"] = "failed" if entry["tries"] >= MAX_TRIES else "new"
        memory.save()
        warn(f"could not clip {video}: {entry['problem']}")
        return 0
    entry["status"] = "done"
    memory.add_clips([item["file"] for item in results])
    memory.save()
    return len(results)


def hunt_live(cfg, memory: Memory, video: str, settings: dict) -> int:
    moments = min(settings["live_moments"], budget(cfg, memory))
    log(f"=== live now: {video} - watching the chat for up to {settings['live_minutes']} minutes ===")
    try:
        session = livehunt.hunt(
            run_config(cfg, settings, 1),
            f"https://www.youtube.com/watch?v={video}",
            auto_clip=True,
            top=moments,
            max_minutes=settings["live_minutes"],
        )
    except Exception as exc:  # noqa: BLE001 - chat can be off, members-only, ...
        warn(f"could not hunt {video}: {str(exc).splitlines()[0][:300] if str(exc) else exc!r}")
        return 0
    already = {item["file"] for item in memory.clips}
    files = [f for spike in session["spikes"] for f in spike.get("clips") or [] if f not in already]
    for spike in session["spikes"]:
        if spike.get("source"):
            memory.downloads.setdefault(spike["source"], time.time())
    if files:
        # Its recording must not be clipped again once the stream ends.
        memory.videos[video] = {"status": "hunted"}
        memory.add_clips(files)
    memory.save()
    return len(files)


def tidy(memory: Memory, keep_days: float) -> None:
    """Delete this mode's own downloads once they are old. 0 keeps them forever."""
    if keep_days <= 0:
        return
    limit = time.time() - keep_days * 86400
    old = [Path(p) for p, when in memory.downloads.items() if when < limit]
    failed = {str(p) for p in cleanup.delete([p for p in old if p.exists()])}
    for path in old:
        if str(path) not in failed:
            memory.downloads.pop(str(path), None)
    if old:
        log(f"removed {len(old) - len(failed)} source download(s) older than {keep_days:g} days")
    memory.save()


# ----------------------------------------------------------------------- one run


def settings_for(cfg) -> dict:
    chosen = {key: cfg(f"auto.{key}", value) for key, value in DEFAULTS.items()}
    for key, value in DEFAULTS.items():
        if isinstance(value, int) and not isinstance(value, bool):
            if not isinstance(chosen[key], (int, float)) or chosen[key] < 0:
                raise AutoError(f"auto.{key} in config.json must be a number, 0 or more")
    return chosen


def run(cfg, links_only: bool = False) -> dict:
    """One complete automatic run. Returns a summary."""
    settings = settings_for(cfg)
    with single_run(cfg):
        memory = Memory(cfg)
        channels = [] if links_only else read_channels(cfg)
        uploaded_before = sum(item["status"] == "uploaded" for item in memory.clips)
        problems: list[str] = []
        made = 0

        stopped = upload_waiting(cfg, memory)
        cookies = fetch.cookies_setting(cfg, None)

        # Pasted links come first and are not held to videos_per_run or their age.
        # The inbox is read again after each one: the app adds links during a run.
        tried: set[str] = set()
        while True:
            take_links(cfg, memory)
            asked = [key for key, entry in memory.videos.items()
                     if entry.get("asked") and entry["status"] == "new" and key not in tried]
            if not asked:
                break
            if budget(cfg, memory) <= 0:
                problems.append(f"{len(asked)} video(s) wait: the daily upload limit "
                                "is covered by clips that are already made")
                break
            key = asked[0]
            tried.add(key)
            made += clip_link(cfg, memory, key, settings, cookies)
            if memory.videos[key].get("problem"):
                problems.append(f"{memory.videos[key]['title'] or key}: {memory.videos[key]['problem']}")
            stopped = upload_waiting(cfg, memory) or stopped
        if not (channels or tried or problems or links_only):
            problems.append("nothing to do: paste a video link or add a channel in Shorts Studio")

        live: list[str] = []
        for url in channels:
            tabs = [list_tab(url, tab, cookies) for tab in ("videos", "streams")]
            # On the first visit both lists are needed: entries of a tab that only
            # appears later would all look new.
            unread = tabs.count(None)
            if unread == 2 or (unread and url.lower() not in memory.channels):
                problems.append(f"could not read {url}")
                continue
            live += discover(memory, url, [tab or [] for tab in tabs], settings)
            memory.save()

        if settings["live"]:
            for video in dict.fromkeys(live):
                if budget(cfg, memory) <= 0:
                    break
                made += hunt_live(cfg, memory, video, settings)
                stopped = upload_waiting(cfg, memory) or stopped

        oldest = time.time() - settings["max_age_days"] * 86400
        queue = []
        for video, entry in memory.videos.items():
            if entry["status"] != "new" or entry.get("asked"):
                continue
            if entry["found_at"] < oldest:
                entry["status"] = "expired"
            else:
                queue.append(video)
        queue.sort(key=lambda video: memory.videos[video]["found_at"], reverse=True)
        for video in queue[: settings["videos_per_run"]]:
            if budget(cfg, memory) <= 0:
                log("enough clips for today; the remaining videos wait for the next run")
                break
            made += clip_video(cfg, memory, video, settings)
            stopped = upload_waiting(cfg, memory) or stopped

        tidy(memory, settings["keep_days"])
        if stopped and memory.waiting():
            problems.append(stopped)
        check = sum(item["status"] == "check" for item in memory.clips)
        if check:
            problems.append(f"{check} upload(s) need a check in Web Studio")
        memory.last_run = {
            "at": datetime.now().isoformat(timespec="seconds"),
            "made": made,
            "uploaded": sum(i["status"] == "uploaded" for i in memory.clips) - uploaded_before,
            "waiting": len(memory.waiting()),
            "problems": problems,
        }
        memory.save()
    last = memory.last_run
    log(f"finished: {last['made']} clip(s) made, {last['uploaded']} uploaded as private, "
        f"{last['waiting']} waiting")
    for problem in problems:
        warn(problem)
    return last


# -------------------------------------------------------------------- background


def run_in_background(cfg, links_only: bool = False) -> int:
    """The scheduled run: no window, output to a log file, a notification at the end."""
    path = folder(cfg) / "auto.log"
    if path.exists() and path.stat().st_size > 2_000_000:
        os.replace(path, path.with_name("auto.old.log"))
    with path.open("a", encoding="utf-8", buffering=1) as stream, \
            contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
        print(f"\n######## {datetime.now():%Y-%m-%d %H:%M}")
        _hide_child_windows()
        try:
            last = run(cfg, links_only)
        except Exception as exc:  # noqa: BLE001 - nobody is there to read a traceback
            warn(f"the run failed: {type(exc).__name__}: {exc}")
            notify("The automatic run failed", str(exc)[:200])
            return 1
        if os.name == "nt" and (last["uploaded"] or last["made"] or last["problems"]):
            notify(
                f"{last['made']} clip(s) made, {last['uploaded']} uploaded as private",
                "; ".join(last["problems"])[:200] or "Review them in YouTube Studio.",
            )
    return 0


def _hide_child_windows() -> None:
    """Without a console of our own, every ffmpeg call would flash a window."""
    if os.name != "nt":
        return
    original = subprocess.Popen.__init__

    def quiet(self, *args, **kwargs):
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
        original(self, *args, **kwargs)

    subprocess.Popen.__init__ = quiet


def _powershell(script: str, **values: str) -> subprocess.CompletedProcess:
    """Values travel as environment variables, so no text can become a command."""
    return subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        env={**os.environ, **values},
    )


def notify(title: str, text: str) -> None:
    script = (
        "[void][Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime];"
        "$x=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent(1);"
        "$t=$x.GetElementsByTagName('text');"
        "[void]$t.Item(0).AppendChild($x.CreateTextNode($env:TOAST_TITLE));"
        "[void]$t.Item(1).AppendChild($x.CreateTextNode($env:TOAST_TEXT));"
        "$a='{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($a)"
        ".Show([Windows.UI.Notifications.ToastNotification]::new($x))"
    )
    with contextlib.suppress(Exception):  # a missing notification is not a failed run
        _powershell(script, TOAST_TITLE=f"Shorts Studio: {title}", TOAST_TEXT=text)


def turn_on(hours: int = 12, at: str = "09:00") -> None:
    if not 1 <= hours <= 24:
        raise AutoError("--every must be 1 to 24 hours")
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", at):
        raise AutoError("--at must be a time like 09:00")
    python = Path(sys.executable).with_name("pythonw.exe")
    if not python.is_file():
        raise AutoError(f"{python} is missing")
    script = (
        "$ErrorActionPreference='Stop';"
        "$a=New-ScheduledTaskAction -Execute $env:AUTO_PY -Argument 'run.py auto run --background' "
        "-WorkingDirectory $env:AUTO_DIR;"
        "$t=New-ScheduledTaskTrigger -Once -At ([datetime]::Today.Add([timespan]::Parse($env:AUTO_AT))) "
        "-RepetitionInterval (New-TimeSpan -Hours ([int]$env:AUTO_HOURS));"
        # A run that was missed because the PC was off or asleep starts afterwards.
        "$s=New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
        "-MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 10);"
        "[void](Register-ScheduledTask -TaskName $env:AUTO_NAME -Action $a -Trigger $t -Settings $s -Force "
        "-Description 'Clips new videos from channels.txt and uploads them to YouTube as private.')"
    )
    p = _powershell(script, AUTO_PY=str(python), AUTO_DIR=str(ROOT), AUTO_AT=at,
                    AUTO_HOURS=str(hours), AUTO_NAME=TASK_NAME)
    if p.returncode:
        raise AutoError(f"Windows refused the schedule: {(p.stderr or '').strip()[:300]}")


def turn_off() -> bool:
    p = _powershell(
        "Unregister-ScheduledTask -TaskName $env:AUTO_NAME -Confirm:$false -ErrorAction Stop",
        AUTO_NAME=TASK_NAME,
    )
    return p.returncode == 0


def next_run() -> str:
    p = _powershell(
        "(Get-ScheduledTask -TaskName $env:AUTO_NAME -ErrorAction Stop | Get-ScheduledTaskInfo)"
        ".NextRunTime.ToString('ddd d MMM HH:mm')",
        AUTO_NAME=TASK_NAME,
    )
    return p.stdout.strip() if p.returncode == 0 else ""


def youtube_state(cfg) -> str:
    """One line on the YouTube connection: whether uploads will work right now."""
    path = studio_publish.account_path(cfg, "youtube")
    if not path.is_file():
        return "NOT connected - choose 7 to connect it"
    try:
        account = json.loads(path.read_text(encoding="utf-8"))
        name = account.get("name") or "your channel"
    except (OSError, ValueError):
        return "NOT connected - choose 7 to connect it"
    try:
        studio_publish.youtube_credentials(account, path, timeout=10)
    except Exception as exc:  # noqa: BLE001 - only the kind of failure matters here
        if type(exc).__name__ == "RefreshError":
            return f"sign-in EXPIRED ({name}) - choose 7 to connect it again"
        return f"connected ({name}), could not check it now"
    return f"connected ({name})"


def connect_youtube(cfg) -> None:
    """Sign in to YouTube in the browser and keep the connection for automatic uploads."""
    print("Your browser opens. Choose the Google account and the YouTube channel the clips go to,")
    print("then allow access. Clips are always uploaded as private.")
    try:
        account = studio_publish.connect(cfg, "youtube", {})
    except ValueError as exc:
        raise AutoError(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - a closed browser or no internet must not end the menu
        raise AutoError(f"YouTube was not connected ({type(exc).__name__}). Choose 7 to try again.") from exc
    print(f"YouTube is connected: {account['name']}")


def show_status(cfg) -> None:
    memory = Memory(cfg)
    upcoming = next_run()
    print(f"schedule : {'on, next run ' + upcoming if upcoming else 'off'}")
    print(f"YouTube  : {youtube_state(cfg)}")
    print(f"vidIQ    : {'connected' if vidiq.key() else 'not connected - titles come from the AI only'}")
    channels = read_channels(cfg)
    print(f"channels : {len(channels) or 'none yet'}")
    for url in channels:
        print(f"           {url}")
    last = memory.last_run
    if last:
        print(f"last run : {last['at'].replace('T', ' ')} - {last['made']} made, {last['uploaded']} uploaded")
        for problem in last["problems"]:
            print(f"           ! {problem}")
    links = sum(bool(e.get("asked")) and e["status"] == "new" for e in memory.videos.values())
    inbox = folder(cfg) / "links.txt"
    if inbox.exists():
        links += len(inbox.read_text(encoding="utf-8").split())
    print(f"links    : {links} waiting")
    print(f"waiting  : {len(memory.waiting())} clip(s) to upload")
    print(f"log      : {folder(cfg) / 'auto.log'}")


def clip_now(cfg, texts: list[str]) -> None:
    """Queue pasted links and work on them right away."""
    for text in texts:
        print("queued", add_link(cfg, text))
    try:
        run(cfg, links_only=True)
    except AutoError as exc:
        if "already in progress" not in str(exc):
            raise
        print("another run is busy right now; the link is clipped in the next run")


def connect_vidiq(api_key: str = "") -> None:
    """Ask for a vidIQ key, try it and keep it."""
    if not api_key:
        print("In your browser open app.vidiq.com > Account Settings > MCP, create an API key and copy it.")
        api_key = input("paste the key here: ")
    left = vidiq.connect(api_key)
    print("vidIQ is connected" + (f", {left}" if left else "") + ". Each clip uses about 10 credits.")


def menu(cfg) -> None:
    """The text menu (run.py auto menu)."""
    while True:
        print("\n=== Shorts Studio - automatic clips ===\n")
        show_status(cfg)
        print("\nPaste a video link to clip it now, or choose:\n\n"
              "1  add a channel\n2  remove a channel\n3  run now\n"
              "4  turn the schedule on (every 12 hours)\n5  turn the schedule off\n"
              "6  connect vidIQ (titles, tags and hashtags)\n7  connect YouTube\n0  exit")
        choice = input("\n> ").strip()
        try:
            if "." in choice or "/" in choice:
                clip_now(cfg, choice.split())
            elif choice == "1":
                print("added", add_channel(cfg, input("channel link or @name: ")))
            elif choice == "2":
                print("removed" if remove_channel(cfg, input("channel link or @name: ")) else "not in the list")
            elif choice == "3":
                run(cfg)
            elif choice == "4":
                turn_on()
            elif choice == "5":
                print("schedule is off" if turn_off() else "it was not on")
            elif choice == "6":
                connect_vidiq()
            elif choice == "7":
                connect_youtube(cfg)
            elif choice == "0":
                return
        except (AutoError, fetch.FetchError, vidiq.VidiqError) as exc:
            warn(str(exc))
