"""Account connections and selected-clip publishing for the local web studio."""
import json
import re
import subprocess
import threading
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, SecretStr

from routes.local_access import local_studio
from routes.studio import ROOT, _load_cfg, _python, _safe_clip, _sidecar

router = APIRouter(prefix="/studio", dependencies=[Depends(local_studio)])
Platform = Literal["youtube", "instagram"]
locks = {name: threading.Lock() for name in ("youtube", "instagram")}


class Connection(BaseModel):
    token: SecretStr | None = None
    client: dict | None = None


class Publication(BaseModel):
    account_id: str
    title: str = Field(min_length=1, max_length=100)
    description: str = Field(max_length=5000)
    tags: list[str] = Field(max_length=15)
    privacy: Literal["public", "unlisted", "private"] = "private"
    cover_seconds: float = Field(default=0, ge=0, allow_inf_nan=False)


def invoke(action, platform, body):
    exclusive = action != "status"
    if exclusive and not locks[platform].acquire(blocking=False):
        raise HTTPException(409, "Another action for this platform is in progress.")
    try:
        proc = subprocess.run([_python(), "-X", "utf8", "-m", "pipeline.studio_publish", action, platform],
                              cwd=ROOT, input=json.dumps(body, ensure_ascii=True), encoding="utf-8",
                              capture_output=True, timeout=1200)
        for line in reversed(proc.stdout.splitlines()):
            if line.startswith("STUDIO_REPLY ") and proc.returncode == 0:
                return json.loads(line[len("STUDIO_REPLY "):])
            if line.startswith("STUDIO_ERROR "):
                raise HTTPException(400, line[len("STUDIO_ERROR "):])
        raise HTTPException(500, "The publishing worker exited unexpectedly. Check the destination account.")
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "The operation timed out. Check the destination account before trying again.") from None
    finally:
        if exclusive:
            locks[platform].release()


@router.get("/platforms")
def list_platforms():
    cfg = _load_cfg()
    result = {}
    for platform in locks:
        path = cfg.file(f"studio.{platform}_account", f"secrets/studio-{platform}.json")
        try:
            account = json.loads(path.read_text(encoding="utf-8"))
            result[platform] = {"id": account["id"], "name": account["name"]}
        except (OSError, ValueError, KeyError):
            result[platform] = None
    return result


@router.post("/platforms/{platform}/connect")
def connect(platform: Platform, body: Connection):
    if platform == "instagram" and not body.token:
        raise HTTPException(400, "Enter the linked Facebook Page access token.")
    return invoke("connect", platform, {"token": body.token.get_secret_value() if body.token else "", "client": body.client})


@router.delete("/platforms/{platform}")
def disconnect(platform: Platform):
    if not locks[platform].acquire(blocking=False):
        raise HTTPException(409, "Wait for the current platform action to finish.")
    try:
        cfg = _load_cfg()
        cfg.file(f"studio.{platform}_account", f"secrets/studio-{platform}.json").unlink(missing_ok=True)
        return {"disconnected": True}
    finally:
        locks[platform].release()


@router.post("/clips/{filename}/publish/{platform}")
def publish(filename: str, platform: Platform, body: Publication):
    path = _safe_clip(filename)
    if not _sidecar(path):
        raise HTTPException(400, "Clip metadata is missing. Recreate this clip first.")
    if platform == "instagram":
        if body.privacy != "public":
            raise HTTPException(422, "Instagram Reels require public visibility.")
        caption_parts = [body.title, body.description, " ".join("#" + re.sub(r"[^\w]", "", tag) for tag in body.tags)]
        if len("\n\n".join(filter(None, caption_parts))) > 2200:
            raise HTTPException(422, "Instagram captions allow 2,200 characters. Shorten the description or tags.")
    if not body.title.strip() or sum(len(t) + 3 for t in body.tags) > 500:
        raise HTTPException(422, "Supply a title and at most 500 characters of tags.")
    return invoke("publish", platform, {**body.model_dump(), "file": str(path)})


class ClipAction(BaseModel):
    account_id: str
    privacy: Literal["public", "unlisted", "private"] = "private"
    cover_seconds: float = Field(default=0, ge=0, allow_inf_nan=False)


@router.post("/clips/{filename}/platforms/{platform}/{action}")
def clip_platform_action(filename: str, platform: Platform, action: Literal["status", "cover", "metadata", "visibility", "reset"], body: ClipAction):
    path = _safe_clip(filename)
    if action not in ("status", "reset") and platform != "youtube":
        raise HTTPException(400, "This action requires YouTube.")
    return invoke(action, platform, {**body.model_dump(), "file": str(path)})
