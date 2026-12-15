import json
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from config import settings
from routes.auth import (
    TokenUser,
    create_clip_key,
    get_current_user,
    local_in_demo_mode,
    valid_clip_key,
)

router = APIRouter(prefix="/clips", tags=["clips"], dependencies=[Depends(local_in_demo_mode)])


class ClipOut(BaseModel):
    filename: str
    url: str
    size: int
    modified: float
    title: str
    duration: float | None = None
    layout: str | None = None
    style: str | None = None
    source: str | None = None


def _clips_dir() -> Path:
    return Path(settings.clips_dir).expanduser().resolve()


def _sidecar_meta(mp4: Path) -> dict:
    sidecar = mp4.with_suffix(".json")
    if not sidecar.exists():
        return {}
    try:
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


@router.get("", response_model=list[ClipOut])
def list_clips(_user: TokenUser = Depends(get_current_user)):
    directory = _clips_dir()
    if not directory.is_dir():
        return []

    clips: list[ClipOut] = []
    for mp4 in sorted(directory.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True):
        meta = _sidecar_meta(mp4)
        stat = mp4.stat()
        clips.append(
            ClipOut(
                filename=mp4.name,
                url=f"/api/clips/{quote(mp4.name)}?key={create_clip_key(mp4.name)}",
                size=stat.st_size,
                modified=stat.st_mtime,
                title=str(meta.get("title") or mp4.stem),
                duration=meta.get("duration"),
                layout=meta.get("layout"),
                style=meta.get("style"),
                source=meta.get("source"),
            )
        )
    return clips


@router.get("/{filename}")
def get_clip(filename: str, key: str = ""):
    if not valid_clip_key(key, filename):
        raise HTTPException(401, "open this clip from the gallery")
    directory = _clips_dir()
    candidate = (directory / filename).resolve()
    if directory not in candidate.parents:
        raise HTTPException(404, "clip not found")
    if candidate.suffix.lower() != ".mp4" or not candidate.is_file():
        raise HTTPException(404, "clip not found")
    return FileResponse(candidate, media_type="video/mp4")
