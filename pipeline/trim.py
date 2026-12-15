"""Preview/trim helpers for finished clips.

A trim writes a new file and a matching sidecar; the original is never touched.
The clip is already rendered, so this trims the finished video rather than
re-running the source, transcription or the LLM.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from . import state
from .util import ffmpeg, ffprobe_duration


class TrimError(RuntimeError):
    """The requested trim cannot produce a usable clip."""


def parse_time(value: str, default: float) -> float:
    """Seconds from '12', '1:23' or '01:02:03'; blank uses `default`."""
    text = str(value or "").strip()
    if not text:
        return float(default)
    parts = text.split(":")
    if len(parts) > 3 or any(not part.strip() for part in parts):
        raise TrimError(f"{text!r} is not a time - use HH:MM:SS, MM:SS or seconds")
    try:
        numbers = [float(part) for part in parts]
    except ValueError:
        raise TrimError(f"{text!r} is not a time - use HH:MM:SS, MM:SS or seconds") from None
    if any(number < 0 for number in numbers):
        raise TrimError(f"{text!r} is negative")
    total = 0.0
    for number in numbers:
        total = total * 60 + number
    return total


def trim_clip(path: Path, start: str = "0", end: str = "") -> Path:
    """Trim `path` into `<stem>-trimmed.mp4` and copy/update its sidecar."""
    path = Path(path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"no such clip: {path}")
    duration = ffprobe_duration(path)
    if duration <= 0:
        raise TrimError(f"could not read the duration of {path.name}")

    begin = parse_time(start, 0.0)
    finish = parse_time(end, duration)
    if begin >= duration:
        raise TrimError(f"start ({begin:g}s) is past the end of the clip ({duration:.1f}s)")
    finish = min(finish, duration)
    if finish <= begin:
        raise TrimError("the end must be after the start")
    length = finish - begin
    if length < 0.2:
        raise TrimError("that trim is too short")

    out = path.with_name(f"{path.stem}-trimmed{path.suffix}")
    number = 2
    while out.exists() or out.with_suffix(".json").exists():
        out = path.with_name(f"{path.stem}-trimmed-{number}{path.suffix}")
        number += 1

    ffmpeg(
        [
            "-ss", f"{begin:.3f}",
            "-i", str(path),
            "-t", f"{length:.3f}",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "18",
            "-c:a", "aac",
            "-b:a", "192k",
            str(out),
        ]
    )
    if not out.exists() or out.stat().st_size == 0:
        raise TrimError(f"ffmpeg reported success but wrote no file: {out}")

    sidecar = path.with_suffix(".json")
    meta: dict = {}
    if sidecar.exists():
        try:
            data = json.loads(sidecar.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                meta = data
        except ValueError:
            meta = {}
    if meta.get("caption_words"):
        from .clip import slice_words
        meta["caption_words"] = slice_words(meta["caption_words"], begin, length)
    meta = state.without_upload(meta)
    meta["file"] = str(out)
    meta["duration"] = round(length, 3)
    if isinstance(meta.get("start"), (int, float)):
        meta["start"] = round(float(meta["start"]) + begin, 3)
        meta["end"] = round(float(meta["start"]) + length, 3)
    meta["trimmed_from"] = str(path)
    meta["trimmed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    out.with_suffix(".json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return out
