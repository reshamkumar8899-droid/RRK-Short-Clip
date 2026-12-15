"""Find downloaded source videos that no finished clip refers to.

A source is needed for as long as one of its clips may be re-cut, so a download is
only "unused" when no sidecar in `out/` names it. Files from the last day are left
alone: a job may still be working on them.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

MIN_AGE = 24 * 3600


class CleanupError(RuntimeError):
    """It is not safe to say which downloads are unused."""


def _key(path) -> str:
    return str(Path(str(path)).expanduser().resolve()).lower()


def unused_downloads(cfg) -> list[Path]:
    used: set[str] = set()
    for sidecar in cfg.dir("paths.out", "out").glob("*.json"):
        try:
            meta = json.loads(sidecar.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            # Its source would look unused, so do not guess.
            raise CleanupError(f"could not read {sidecar.name} ({exc}); nothing was checked") from None
        if isinstance(meta, dict):
            used.update(_key(meta[name]) for name in ("source", "bottom") if meta.get(name))

    work = cfg.dir("paths.work", "work")
    videos = [
        *work.glob("downloads/*.mp4"),
        *work.glob("studio-batches/*/downloads/*.mp4"),
        *work.glob("studio-batches/*/live-capture.mp4"),
    ]
    newest = time.time() - MIN_AGE
    return sorted(p for p in videos if _key(p) not in used and p.stat().st_mtime < newest)


def delete(videos: list[Path]) -> list[Path]:
    """Delete each video and its side files. Returns the ones that would not go."""
    failed = []
    for video in videos:
        try:
            video.unlink()
        except OSError:
            failed.append(video)
            continue
        for suffix in (".fetch.json", ".live_chat.json", ".chat_offset.json"):
            video.with_name(video.stem + suffix).unlink(missing_ok=True)
    return failed
