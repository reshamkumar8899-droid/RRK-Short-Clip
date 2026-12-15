"""Read a YouTube stream that is still running.

`fetch` handles finished videos. A running stream has no file to download, but its
HLS playlist lists the recent past (usually the last hour) as short pieces with
wall-clock times, so the minutes around a chat spike can be saved while the
stream goes on.
"""

from __future__ import annotations

import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin

import requests

from .util import log

# Shorter than this is not worth clipping (the clip floor is 20 seconds).
MIN_SECONDS = 20.0
# How long to wait for the end of the window to be broadcast.
MAX_WAIT = 120.0


class LiveError(RuntimeError):
    """The requested part of the stream cannot be saved. The message says why."""


def is_live(meta: dict) -> bool:
    return meta.get("is_live") is True or meta.get("live_status") == "is_live"


def pick_formats(meta: dict, max_height: int = 1080) -> list[dict]:
    """[combined] or [video, audio] HLS formats.

    YouTube lists its live audio-only playlists with vcodec "none" and *no*
    acodec at all, so only an explicit "none" means "has no audio".
    """
    formats = [
        item for item in meta.get("formats") or []
        if str(item.get("url") or "").startswith("https://")
        and item.get("protocol") in ("m3u8", "m3u8_native")
    ]
    video = [f for f in formats if f.get("vcodec") not in ("none", None)]
    combined = [f for f in video if f.get("acodec") not in ("none", None)]
    audio = [f for f in formats if f.get("vcodec") == "none" and f.get("acodec") != "none"]
    if not video or not (combined or audio):
        raise LiveError(
            "YouTube did not offer a playable live stream with audio. "
            "Try the replay when the stream ends."
        )

    def height(item: dict) -> tuple[bool, int]:
        tall = int(item.get("height") or 0)
        return (tall <= max_height, tall if tall <= max_height else -tall)

    if combined:
        return [max(combined, key=height)]
    # Without bitrates the higher format id (234, "Default, high") is the better one.
    best_audio = max(audio, key=lambda f: (f.get("abr") or 0, str(f.get("format_id") or "")))
    return [max(video, key=height), best_audio]


def headers_for(meta: dict, item: dict) -> dict:
    return {**(meta.get("http_headers") or {}), **(item.get("http_headers") or {})}


def parse_playlist(text: str, base: str) -> tuple[str, list[dict]]:
    """(init segment url or "", [{start, end, url}]) with wall-clock epoch times."""
    init = ""
    rows: list[dict] = []
    clock: float | None = None
    length = 0.0
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXT-X-PROGRAM-DATE-TIME:"):
            stamp = line.split(":", 1)[1].replace("Z", "+00:00")
            clock = datetime.fromisoformat(stamp).timestamp()
        elif line.startswith("#EXTINF:"):
            length = float(line[8:].split(",")[0])
        elif line.startswith("#EXT-X-MAP:") and 'URI="' in line:
            init = urljoin(base, line.split('URI="', 1)[1].split('"', 1)[0])
        elif line and not line.startswith("#"):
            if clock is not None:
                rows.append({"start": clock, "end": clock + length, "url": urljoin(base, line)})
                clock += length
    return init, rows


def _get(url: str, headers: dict) -> requests.Response:
    for attempt in range(3):
        try:
            response = requests.get(url, headers=headers, timeout=30)
            if response.ok:
                return response
            problem = f"HTTP {response.status_code}"
        except requests.RequestException as exc:
            problem = type(exc).__name__  # the URL is signed, so it is not printed
        if attempt < 2:
            time.sleep(1 + attempt)
    raise LiveError(f"the live stream stopped answering ({problem})")


def save_window(meta: dict, start: float, end: float, dest: Path) -> float:
    """Save wall-clock [start, end] (epoch seconds) to `dest`. Returns its length."""
    formats = pick_formats(meta)

    def playlist(item: dict) -> tuple[str, list[dict]]:
        init, rows = parse_playlist(_get(item["url"], headers_for(meta, item)).text, item["url"])
        if not rows:
            raise LiveError("this stream does not say when its pieces were broadcast")
        return init, rows

    _, rows = playlist(formats[0])
    missing = end - rows[-1]["end"]
    if missing > 0:
        wait = min(missing + 5.0, MAX_WAIT)
        log(f"waiting {wait:.0f}s for the rest of this moment to be broadcast ...")
        time.sleep(wait)
        _, rows = playlist(formats[0])
    if min(end, rows[-1]["end"]) - max(start, rows[0]["start"]) < MIN_SECONDS:
        minutes = (rows[-1]["end"] - rows[0]["start"]) / 60.0
        raise LiveError(
            f"that moment is outside the {minutes:.0f} minutes this live stream can be "
            "rewound - clip it from the recording once the stream ends"
        )

    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as folder:
        args: list[str] = []
        first: float | None = None
        for number, item in enumerate(formats):
            init, rows = playlist(item)
            wanted = [row for row in rows if row["end"] > start and row["start"] < end]
            if not wanted:
                raise LiveError("the live stream no longer offers that moment")
            part = Path(folder) / f"part{number}.bin"
            with part.open("wb") as out:
                if init:
                    out.write(_get(init, headers_for(meta, item)).content)
                for row in wanted:
                    out.write(_get(row["url"], headers_for(meta, item)).content)
            if first is None:
                first = wanted[0]["start"]
            # Video and audio pieces normally start together; keep them in step if not.
            args += ["-itsoffset", f"{wanted[0]['start'] - first:.3f}", "-i", str(part)]
        result = subprocess.run(
            ["ffmpeg", "-y", "-nostdin", "-loglevel", "error", *args,
             "-map", "0:v:0", "-map", f"{len(formats) - 1}:a:0",
             "-c:v", "copy", "-c:a", "aac", "-movflags", "+faststart", str(dest)],
            capture_output=True, timeout=600,
        )
    if result.returncode or not dest.is_file():
        dest.unlink(missing_ok=True)
        raise LiveError("ffmpeg could not save that part of the live stream")
    from .util import ffprobe_duration

    return ffprobe_duration(dest)
