"""Before you post: check a clip before it goes public."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from routes.auth import get_current_user, local_in_demo_mode
from routes.platforms import list_platforms
from routes.studio import ROOT, _load_cfg, _safe_clip, _sidecar

from pipeline import clip as clipmod
from pipeline import precheck

router = APIRouter(
    prefix="/app", tags=["precheck"],
    dependencies=[Depends(local_in_demo_mode), Depends(get_current_user)],
)


def _permissions_file() -> Path:
    return _load_cfg().dir("paths.work", "work") / "permissions.json"


def _on_youtube(path: Path, meta: dict) -> bool:
    from routes.mobile import _privacy, _read, _work

    memory = _read(_work("auto") / "state.json", {})
    states = {Path(item["file"]).name: item for item in memory.get("clips", [])}
    return (states.get(path.name, {}).get("status") == "uploaded" or path.name in _privacy()
            or bool(meta.get("video_id")))


def _uploaded_by_you(meta: dict) -> bool:
    """The clip's original is a video sent from the app, not a download."""
    from pipeline import auto

    try:
        folder = auto.uploads_dir(_load_cfg()).resolve()
        return Path(str(meta.get("source") or "")).resolve().is_relative_to(folder) and bool(meta.get("source"))
    except (OSError, ValueError):
        return False


def check(path: Path, title: str | None = None, description: str | None = None) -> dict:
    meta = _sidecar(path)
    try:
        info = clipmod.probe(path)
        duration, size = float(info["duration"]), (int(info["width"]), int(info["height"]))
    except Exception:  # noqa: BLE001 - a clip that can't be read still gets the text checks
        duration, size = float(meta.get("duration") or 0), None
    account = list_platforms().get("youtube") or {}
    items = precheck.run(
        meta,
        title=meta.get("title", "") if title is None else title,
        description=meta.get("description", "") if description is None else description,
        duration=duration, size=size,
        levels=precheck.sound_levels(path, ROOT / "work" / "precheck-sound.json"),
        permissions=precheck.load_permissions(_permissions_file()),
        my_channel=str(account.get("name") or ""), on_youtube=_on_youtube(path, meta),
        clip_name=path.name, uploaded_by_you=_uploaded_by_you(meta),
    )
    return {"items": items, "summary": precheck.summary(items), "channel": str(meta.get("channel") or "")}


class CheckBody(BaseModel):
    title: str = Field(default="", max_length=100)
    description: str = Field(default="", max_length=5000)


@router.post("/clips/{filename}/check")
def check_clip(filename: str, body: CheckBody):
    return check(_safe_clip(filename), body.title, body.description)


@router.post("/clips/{filename}/check/credit")
def credit_text(filename: str, body: CheckBody):
    """The description with a credit line added (the app shows it; Save or Make public keeps it)."""
    return {"description": precheck.add_credit(body.description, _sidecar(_safe_clip(filename)))}


class Permission(BaseModel):
    channel: str = Field(default="", max_length=200)
    clip: str = Field(default="", max_length=300)
    answer: str = Field(pattern="^(yes|own|)$")


@router.post("/permissions")
def set_permission(body: Permission):
    try:
        precheck.save_permission(_permissions_file(), body.channel, body.answer, body.clip)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"saved": True}


@router.get("/permissions")
def permissions():
    return {"channels": list(precheck.load_permissions(_permissions_file()).values())}


def refuse_if_blocked(path: Path, title: str, description: str) -> None:
    """Called before a clip is made public: anything marked "fix first" stops it."""
    result = check(path, title, description)
    stops = [item for item in result["items"] if item["level"] == "stop"]
    if stops:
        raise HTTPException(400, f"Fix this before posting: {stops[0]['title']}. {stops[0]['detail']}".strip())

