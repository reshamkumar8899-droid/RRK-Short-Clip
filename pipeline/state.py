"""Tiny JSON ledger so batch mode never repeats a topic or a video."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .config import ROOT

STATE_FILE = ROOT / "state.json"


def _path() -> Path:
    return STATE_FILE


def load() -> dict:
    path = _path()
    if not path.exists():
        return {"topics": [], "videos": [], "uploads": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError:
        return {"topics": [], "videos": [], "uploads": []}
    data.setdefault("topics", [])
    data.setdefault("videos", [])
    data.setdefault("uploads", [])
    return data


def save(data: dict) -> None:
    _path().write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def topics() -> list[str]:
    return load()["topics"]


def record_video(entry: dict) -> None:
    data = load()
    entry = {**entry, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    data["videos"].append(entry)
    if entry.get("topic") and entry["topic"] not in data["topics"]:
        data["topics"].append(entry["topic"])
    save(data)


def record_upload(platform: str, video_id: str, url: str, privacy: str, **extra) -> None:
    """One line per successful publish, so the daily quota can be counted."""
    data = load()
    data["uploads"].append(
        {
            "platform": platform,
            "video_id": video_id,
            "url": url,
            "privacy": privacy,
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            **extra,
        }
    )
    save(data)


# Where a clip was published. A trimmed or re-cut copy is a new, unpublished video,
# so these never carry over to it.
UPLOAD_FIELDS = ("video_id", "url", "privacy", "uploaded_at", "upload_error")


def without_upload(meta: dict) -> dict:
    return {key: value for key, value in meta.items() if key not in UPLOAD_FIELDS}


def uploads_today(platform: str) -> int:
    """Uploads already made to `platform` on the current UTC day."""
    today = datetime.now(timezone.utc).date().isoformat()
    count = 0
    for entry in load()["uploads"]:
        if str(entry.get("platform", "")).lower() != str(platform).lower():
            continue
        when = str(entry.get("at", ""))
        if when[:10] == today:
            count += 1
    return count
