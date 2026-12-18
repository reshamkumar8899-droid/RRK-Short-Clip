"""Find downloaded source videos that no finished clip refers to.

A source is needed for as long as one of its clips may be re-cut, so a download is
only "unused" when no sidecar in `out/` names it. Files from the last day are left
alone: a job may still be working on them.
"""

from __future__ import annotations

import json
import re
import shutil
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


# ------------------------------------------------------------------ free up space (the app)

VIDEO_SUFFIXES = {".mp4", ".webm", ".mkv", ".mov", ".m4v"}
TEMP_FOLDERS = ("edit-frames", "cover-frames", "thumbs", "scan-frames", "studio-smoke")
RUN_FOLDER = re.compile(r"^\d{8}-\d{6}-clip-")
RECENT = 30 * 60  # a video touched in the last half hour may still be in use


def _size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def _users(cfg) -> dict[str, int]:
    """How many finished clips name each source video."""
    counts: dict[str, int] = {}
    for sidecar in cfg.dir("paths.out", "out").glob("*.json"):
        try:
            meta = json.loads(sidecar.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if isinstance(meta, dict):
            for name in ("source", "bottom"):
                if meta.get(name):
                    counts[_key(meta[name])] = counts.get(_key(meta[name]), 0) + 1
    return counts


def originals(cfg) -> list[dict]:
    """Every downloaded or uploaded original video, biggest first."""
    work = cfg.dir("paths.work", "work")
    found = [*work.glob("downloads/*"), *work.glob("studio-batches/*/downloads/*"),
             *work.glob("studio-batches/*/live-capture.mp4"), *work.glob("old/*"), *work.glob("uploads/*")]
    users = _users(cfg)
    now = time.time()
    out = []
    for path in found:
        if not path.is_file() or path.suffix.lower() not in VIDEO_SUFFIXES:
            continue
        stat = path.stat()
        out.append({
            "id": path.relative_to(work).as_posix(), "path": path,
            "title": re.sub(r"^[\w-]{11}-", "", path.stem) or path.stem,
            "bytes": stat.st_size, "modified": stat.st_mtime, "clips": users.get(_key(path), 0),
            "recent": now - stat.st_mtime < RECENT,
        })
    return sorted(out, key=lambda item: item["bytes"], reverse=True)


def temp_paths(cfg) -> list[Path]:
    """Files the app makes again when it needs them: preview pictures, and the leftovers of finished runs."""
    work = cfg.dir("paths.work", "work")
    paths = [work / name for name in TEMP_FOLDERS if (work / name).is_dir()]
    paths += [p for p in work.glob("*.png") if p.is_file()]
    old = time.time() - MIN_AGE
    paths += [p for p in work.iterdir() if p.is_dir() and RUN_FOLDER.match(p.name) and p.stat().st_mtime < old]
    return paths


def temp_bytes(cfg) -> int:
    return sum(_size(path) for path in temp_paths(cfg))


def clear_temp(cfg) -> int:
    """Delete the temporary files; returns the bytes freed. Files in use are skipped."""
    freed = 0
    for path in temp_paths(cfg):
        files = [path] if path.is_file() else [p for p in path.rglob("*") if p.is_file()]
        for file in files:
            try:
                size = file.stat().st_size
                file.unlink()
                freed += size
            except OSError:
                continue
        if path.is_dir() and RUN_FOLDER.match(path.name):
            shutil.rmtree(path, ignore_errors=True)
    return freed
