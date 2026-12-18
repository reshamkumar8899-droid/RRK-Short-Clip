"""Free up space: see what Shorts Studio keeps on this PC and delete old videos, clips and temporary files."""
from __future__ import annotations

import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from routes.auth import get_current_user, local_in_demo_mode
from routes.mobile import _running
from routes.mobile import clips as clip_summaries
from routes.mobile import delete as delete_clip
from routes.studio import _JOBS, _LOCK, ROOT, _clips_dir, _load_cfg

from pipeline import cleanup

router = APIRouter(
    prefix="/app", tags=["storage"],
    dependencies=[Depends(local_in_demo_mode), Depends(get_current_user)],
)


def _busy() -> bool:
    with _LOCK:
        working = any(job["status"] in ("queued", "running") for job in _JOBS.values())
    return working or _running()


@router.get("/storage")
def storage():
    cfg = _load_cfg()
    videos = cleanup.originals(cfg)
    folder = _clips_dir()
    clips = []
    for item in clip_summaries():
        path = folder / item["filename"]
        try:
            size = path.stat().st_size
        except OSError:
            continue
        clips.append({
            "filename": item["filename"], "title": item["title"], "thumb": item["thumb"], "bytes": size,
            "modified": item["modified"], "uploaded": item["state"] in ("private", "unlisted", "public"),
        })
    return {
        "free": shutil.disk_usage(ROOT).free,
        "temp": cleanup.temp_bytes(cfg),
        "busy": _busy(),
        "originals": [{key: value for key, value in video.items() if key != "path"} for video in videos],
        "clips": clips,
    }


class Clean(BaseModel):
    temp: bool = False
    originals: list[str] = Field(default_factory=list, max_length=500)
    clips: list[str] = Field(default_factory=list, max_length=500)


@router.post("/storage/clean")
def clean(body: Clean):
    cfg = _load_cfg()
    if (body.originals or body.clips) and _busy():
        raise HTTPException(409, "Shorts Studio is making clips right now. Try again when it has finished.")
    freed, failed = 0, []
    if body.temp:
        freed += cleanup.clear_temp(cfg)
    known = {video["id"]: video for video in cleanup.originals(cfg)}
    for video_id in dict.fromkeys(body.originals):
        video = known.get(video_id)
        if video is None:  # only videos the list showed, never a path the request made up
            failed.append(Path(video_id).name)
            continue
        if video["recent"]:
            failed.append(video["title"])
            continue
        if cleanup.delete([video["path"]]):
            failed.append(video["title"])
        else:
            freed += video["bytes"]
    folder = _clips_dir()
    for name in dict.fromkeys(body.clips):
        path = folder / Path(name).name
        try:
            size = path.stat().st_size
            delete_clip(Path(name).name)
            freed += size
        except (OSError, HTTPException):
            failed.append(Path(name).name)
    return {"freed": freed, "failed": failed, "free": shutil.disk_usage(ROOT).free}
