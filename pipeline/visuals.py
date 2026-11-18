"""Stock b-roll: Pexels first, Pixabay as a fallback, cached on disk."""

from __future__ import annotations

import os
import random
from pathlib import Path

import requests

from .util import log, short_hash, warn

PEXELS_VIDEO_SEARCH = "https://api.pexels.com/videos/search"
PEXELS_PHOTO_SEARCH = "https://api.pexels.com/v1/search"
PIXABAY_VIDEO_SEARCH = "https://pixabay.com/api/videos/"


def _pexels_key() -> str:
    return os.getenv("PEXELS_API_KEY", "").strip()


def _pixabay_key() -> str:
    return os.getenv("PIXABAY_API_KEY", "").strip()


def _download(url: str, dest: Path) -> None:
    with requests.get(url, stream=True, timeout=180) as r:
        r.raise_for_status()
        tmp = dest.with_suffix(dest.suffix + ".part")
        with open(tmp, "wb") as fh:
            for chunk in r.iter_content(chunk_size=1 << 16):
                if chunk:
                    fh.write(chunk)
        tmp.replace(dest)


def _score(f: dict) -> float:
    """Lower is better: portrait clips near 1920px tall win."""
    h, w = f.get("height") or 0, f.get("width") or 0
    aspect_penalty = 0 if h >= w else 900  # prefer portrait
    return abs(h - 1920) + aspect_penalty + (200 if w > 1400 else 0)


def _best_video_file(files: list[dict]) -> dict | None:
    usable = [
        f
        for f in files
        if (f.get("file_type") == "video/mp4")
        and (f.get("height") or 0) >= 720
        and (f.get("width") or 0) > 0
    ]
    if not usable:
        return None
    return sorted(usable, key=_score)[0]


def _best_pixabay_file(videos: dict) -> dict | None:
    """Pixabay nests renditions as {large|medium|small|tiny: {url, width, height}}."""
    usable = [
        v
        for v in (videos or {}).values()
        if isinstance(v, dict) and v.get("url") and (v.get("height") or 0) >= 720
    ]
    if not usable:
        return None
    return sorted(usable, key=_score)[0]


def _cache_hit(cache_dir: Path, stem: str) -> dict | None:
    if not (cache_dir / f"{stem}.json").exists():
        return None
    for suffix, kind in ((".mp4", "video"), (".jpg", "image")):
        candidate = cache_dir / f"{stem}{suffix}"
        if candidate.exists() and candidate.stat().st_size > 20_000:
            return {"path": candidate, "kind": kind}
    return None


def _save(dest: Path, url: str, cache_dir: Path, stem: str) -> bool:
    try:
        _download(url, dest)
    except Exception as exc:  # noqa: BLE001
        warn(f"b-roll download failed ({exc})")
        return False
    (cache_dir / f"{stem}.json").write_text("{}", encoding="utf-8")
    return True


def _pexels_video(query: str, key: str, cache_dir: Path, stem: str) -> dict | None:
    try:
        r = requests.get(
            PEXELS_VIDEO_SEARCH,
            params={"query": query, "orientation": "portrait", "per_page": 15, "size": "medium"},
            headers={"Authorization": key},
            timeout=45,
        )
        if r.status_code in (401, 403):
            warn("Pexels rejected the API key")
            return None
        if r.status_code != 200:
            return None
        videos = r.json().get("videos") or []
        random.shuffle(videos)
        for video in videos[:8]:
            chosen = _best_video_file(video.get("video_files") or [])
            if not chosen:
                continue
            dest = cache_dir / f"{stem}.mp4"
            if _save(dest, chosen["link"], cache_dir, stem):
                log(f"b-roll video: {query} ({chosen.get('width')}x{chosen.get('height')})")
                return {"path": dest, "kind": "video"}
    except requests.RequestException as exc:
        warn(f"Pexels video search failed ({exc})")
    return None


def _pexels_photo(query: str, key: str, cache_dir: Path, stem: str) -> dict | None:
    try:
        r = requests.get(
            PEXELS_PHOTO_SEARCH,
            params={"query": query, "orientation": "portrait", "per_page": 15},
            headers={"Authorization": key},
            timeout=45,
        )
        if r.status_code != 200:
            return None
        photos = r.json().get("photos") or []
        random.shuffle(photos)
        for photo in photos[:6]:
            src = photo.get("src") or {}
            url = src.get("portrait") or src.get("large2x") or src.get("original")
            if not url:
                continue
            dest = cache_dir / f"{stem}.jpg"
            if _save(dest, url, cache_dir, stem):
                log(f"b-roll photo: {query}")
                return {"path": dest, "kind": "image"}
    except requests.RequestException as exc:
        warn(f"Pexels photo search failed ({exc})")
    return None


def _pixabay_video(query: str, key: str, cache_dir: Path, stem: str) -> dict | None:
    """Pixabay has no orientation filter for video, so portrait is picked in code."""
    try:
        r = requests.get(
            PIXABAY_VIDEO_SEARCH,
            params={
                "key": key,
                "q": query,
                "per_page": 20,
                "safesearch": "true",
                "min_height": 720,
            },
            timeout=45,
        )
        if r.status_code in (400, 401, 403):
            warn("Pixabay rejected the API key")
            return None
        if r.status_code != 200:
            return None
        hits = r.json().get("hits") or []
        random.shuffle(hits)
        for hit in hits[:10]:
            chosen = _best_pixabay_file(hit.get("videos") or {})
            if not chosen:
                continue
            dest = cache_dir / f"{stem}.mp4"
            if _save(dest, chosen["url"], cache_dir, stem):
                log(f"b-roll video (pixabay): {query} ({chosen.get('width')}x{chosen.get('height')})")
                return {"path": dest, "kind": "video"}
    except requests.RequestException as exc:
        warn(f"Pixabay video search failed ({exc})")
    return None


def fetch(query: str, cfg, cache_dir: Path) -> dict | None:
    """Return {"path": Path, "kind": "video"|"image"} or None when unavailable.

    Order: Pexels video -> Pexels photo -> Pixabay video. Pixabay is the fallback
    source, so it is used when PEXELS_API_KEY is missing or Pexels finds nothing.
    """
    query = (query or "").strip()
    if not query:
        return None

    pexels = _pexels_key()
    pixabay = _pixabay_key()
    if not pexels and not pixabay:
        return None

    cache_dir.mkdir(parents=True, exist_ok=True)
    stem = short_hash(query.lower())
    hit = _cache_hit(cache_dir, stem)
    if hit:
        return hit

    if pexels:
        found = _pexels_video(query, pexels, cache_dir, stem) or _pexels_photo(
            query, pexels, cache_dir, stem
        )
        if found:
            return found

    if pixabay:
        found = _pixabay_video(query, pixabay, cache_dir, stem)
        if found:
            return found

    return None
