"""The clip editor: trim, layout, captions, hook, frames, stickers and sounds.

The app keeps an edit as a draft in the clip's sidecar ("edit_draft") while you
work, and "Export" runs `run.py rerender <clip> --edit <file>` as a background
job, which writes a new version of the clip next to the old one.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from routes.auth import create_clip_key, get_current_user, local_in_demo_mode, valid_clip_key
from routes.moments import _job_view
from routes.studio import (
    _JOBS, _LOCK, ROOT, _load_cfg, _new_job, _safe_clip, _sidecar, _start_job, detect_facecam_box,
)

from pipeline import clip as clipmod
from pipeline import editor

router = APIRouter(
    prefix="/app", tags=["editor"],
    dependencies=[Depends(local_in_demo_mode), Depends(get_current_user)],
)
media = APIRouter(prefix="/app", tags=["editor"], dependencies=[Depends(local_in_demo_mode)])

PREVIEW_W, PREVIEW_H = 540, 960
CONTEXT = 30.0  # seconds of the source shown around the clip on the timeline


def _folder() -> Path:
    return _load_cfg().dir("paths.editor", "work/editor")


def _source(meta: dict) -> Path:
    source = Path(str(meta.get("source") or "")).expanduser()
    if not source.is_file():
        raise HTTPException(400, "The video this clip came from is gone, so it can't be edited.")
    return source


def _layout_name(meta: dict) -> str:
    style, layout = str(meta.get("style") or "plain"), str(meta.get("layout") or "crop")
    if layout == "split":
        return "card" if style == "card" else "split"
    if layout == "pad":
        return "fit"
    return "bubble" if style == "reel" and meta.get("facecam") else "full"


def _starting_edit(meta: dict) -> dict:
    """What the editor opens with: the saved draft, else the clip as it is."""
    if isinstance(meta.get("edit_draft"), dict):
        return meta["edit_draft"]
    if isinstance(meta.get("edit"), dict):
        return meta["edit"]
    start = float(meta.get("start") or 0)
    return {
        "start": start, "end": round(start + float(meta.get("duration") or 0), 3),
        "layout": _layout_name(meta), "facecam": str(meta.get("facecam") or ""),
        "split_ratio": float(meta.get("split_ratio") or 0.4), "captions": bool(meta.get("captions", True)),
        "caption_style": "yellow", "caption_place": "low", "hook": bool(meta.get("hook")),
        "hook_text": str(meta.get("hook") or ""), "hook_seconds": 2.5,
        "frame": "none", "frame_color": "#2f8bff", "stickers": [], "sounds": [],
    }


def _clean(meta: dict, raw: dict) -> dict:
    try:
        return editor.clean(raw, editor.MAX_LENGTH, clipmod.probe(_source(meta))["duration"])
    except editor.EditError as exc:
        raise HTTPException(400, str(exc)) from None
    except (TypeError, ValueError):
        raise HTTPException(400, "Some of the edit is not readable. Reload the editor.") from None


def _write_meta(path: Path, meta: dict) -> None:
    path.with_suffix(".json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")


# ------------------------------------------------------------------ the editor


@router.get("/editor/options")
def options():
    return {
        "layouts": [
            {"id": "full", "label": "Full screen", "facecam": False},
            {"id": "split", "label": "Facecam on top", "facecam": True},
            {"id": "card", "label": "Facecam card", "facecam": True},
            {"id": "bubble", "label": "Facecam bubble", "facecam": True},
            {"id": "fit", "label": "Whole video", "facecam": False},
        ],
        "frames": [{"id": key, "label": label, "image": f"/api/app/editor-frame/{key}"}
                   for key, label in editor.FRAMES.items()],
        "custom_frame": (_folder() / "custom-frame.png").is_file(),
        "caption_styles": [{"id": key, **value} for key, value in editor.CAPTION_STYLES.items()],
        "caption_places": [{"id": "low", "label": "Low"}, {"id": "middle", "label": "Middle"},
                           {"id": "high", "label": "High"}],
        "sounds": [{"id": key, "label": label, "audio": f"/api/app/editor-sound/{key}"}
                   for key, (label, _, _) in editor.SOUNDS.items()],
        "stickers": [{"id": code, "image": f"/api/app/editor-sticker/{code}"} for code in editor.sticker_names()],
    }


@router.get("/clips/{filename}/editor")
def open_editor(filename: str):
    path = _safe_clip(filename)
    meta = _sidecar(path)
    source = _source(meta)
    info = clipmod.probe(source)
    edit = _starting_edit(meta)
    start, end = float(edit["start"]), float(edit["end"])
    begin = max(0.0, min(start, float(meta.get("start") or start)) - CONTEXT)
    finish = min(info["duration"], max(end, float(meta.get("start") or 0) + float(meta.get("duration") or 0)) + CONTEXT)
    key = create_clip_key("edit:" + path.name)
    return {
        "filename": path.name,
        "title": str(meta.get("title") or path.stem),
        "edit": edit,
        "saved": "edit_draft" in meta,
        "source": {"duration": info["duration"], "width": info["width"], "height": info["height"]},
        "window": {"from": round(begin, 2), "to": round(finish, 2)},
        "preview": f"/api/app/edit-frame/{quote(path.name)}?key={key}",
        "strip": f"/api/app/edit-strip/{quote(path.name)}?key={key}",
        "words": [{"word": str(w.get("word", "")), "start": float(w.get("start", 0)), "end": float(w.get("end", 0))}
                  for w in (meta.get("caption_words") or [])[:600] if isinstance(w, dict)],
        "words_from": float(meta.get("start") or 0),
    }


class EditBody(BaseModel):
    edit: dict


@router.post("/clips/{filename}/edit")
def save_draft(filename: str, body: EditBody):
    path = _safe_clip(filename)
    meta = _sidecar(path)
    meta["edit_draft"] = _clean(meta, body.edit)
    _write_meta(path, meta)
    return {"saved": True, "edit": meta["edit_draft"]}


@router.delete("/clips/{filename}/edit")
def reset_draft(filename: str):
    path = _safe_clip(filename)
    meta = _sidecar(path)
    meta.pop("edit_draft", None)
    _write_meta(path, meta)
    return {"edit": _starting_edit(meta)}


@router.post("/clips/{filename}/export")
def export(filename: str, body: EditBody):
    path = _safe_clip(filename)
    meta = _sidecar(path)
    edit = _clean(meta, body.edit)
    with _LOCK:
        for job in _JOBS.values():
            if job["kind"] == "edit" and job["target"] == path.name and job["status"] in ("queued", "running"):
                return _job_view(job)
    if edit["frame"] == "custom" and not (_folder() / "custom-frame.png").is_file():
        raise HTTPException(400, "Choose your frame image first.")
    meta["edit_draft"] = edit
    _write_meta(path, meta)
    pending = _folder() / "pending"
    pending.mkdir(parents=True, exist_ok=True)
    job = _new_job("edit", f"Export {path.stem}", target=path.name)
    edit_file = pending / f"{job['id']}.json"
    edit_file.write_text(json.dumps(edit), encoding="utf-8")
    _start_job(job["id"], ["rerender", path.stem, "--edit", str(edit_file)])
    return _job_view(job)


@router.post("/clips/{filename}/find-facecam")
def find_facecam(filename: str):
    found = detect_facecam_box(filename)
    box = str(found.get("box") or "")
    if not box:
        raise HTTPException(400, "No facecam found. Drag a box over your face on the video instead.")
    return {"facecam": box, "sure": bool(found.get("accepted"))}


@router.post("/editor/frame-image")
async def upload_frame(request: Request):
    """Your own frame: a PNG with a see-through middle works best."""
    data = await request.body()
    if not data or len(data) > 15 * 1024 * 1024:
        raise HTTPException(400, "Choose a picture smaller than 15 MB.")
    try:
        from PIL import Image

        image = Image.open(BytesIO(data))
        image.load()
    except Exception:  # noqa: BLE001 - any unreadable picture gets the same plain answer
        raise HTTPException(400, "That file is not a picture. Use a PNG or JPG.") from None
    folder = _folder()
    folder.mkdir(parents=True, exist_ok=True)
    image.convert("RGBA").resize((editor.W, editor.H)).save(folder / "custom-frame.png")
    return {"saved": True, "image": "/api/app/editor-frame/custom"}


# ----------------------------------------------------------------- media files


@media.get("/editor-frame/{name}")
def frame_png(name: str, color: str = "#2f8bff"):
    if name not in editor.FRAMES or name == "none":
        raise HTTPException(404, "no such frame")
    folder = _folder()
    try:
        path = editor.frame_file(name, color, folder / "frames", custom=folder / "custom-frame.png")
    except editor.EditError as exc:
        raise HTTPException(404, str(exc)) from None
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "no-cache"})


@media.get("/editor-sticker/{code}")
def sticker_png(code: str):
    try:
        path = editor.sticker_path(code)
    except editor.EditError:
        raise HTTPException(404, "no such sticker") from None
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "public, max-age=604800"})


@media.get("/editor-sound/{name}")
def sound_wav(name: str):
    try:
        path = editor.sound_file(name, _folder() / "sounds")
    except editor.EditError:
        raise HTTPException(404, "no such sound") from None
    return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "public, max-age=604800"})


@media.get("/edit-frame/{filename}")
def edit_frame(filename: str, key: str = "", at: float = 0.0, layout: str = "raw",
               facecam: str = "", ratio: float = 0.4):
    """One still of the source at `at` seconds, laid out like the clip will be."""
    if not valid_clip_key(key, "edit:" + Path(filename).name):
        raise HTTPException(401, "open this from the app")
    path = _safe_clip(filename)
    source = _source(_sidecar(path))
    if layout not in (*editor.LAYOUTS, "raw"):
        raise HTTPException(400, "unknown layout")
    info = clipmod.probe(source)
    at = max(0.0, min(float(at), info["duration"] - 0.1))
    box = None
    if layout != "raw" and editor.LAYOUTS[layout][2]:
        try:
            box = clipmod.parse_facecam(facecam, info["width"], info["height"])
        except ValueError:
            box = None
        if box is None:
            layout = "full"
    stamp = f"{source}|{source.stat().st_mtime}|{at:.1f}|{layout}|{facecam}|{ratio:.2f}"
    cache = ROOT / "work" / "edit-frames"
    cache.mkdir(parents=True, exist_ok=True)
    out = cache / (hashlib.sha1(stamp.encode()).hexdigest()[:20] + ".jpg")
    if not out.is_file():
        if layout == "raw":
            graph, label = "[0:v]scale=240:-2[vout]", "[vout]"
        else:
            kind, style, _ = editor.LAYOUTS[layout]
            ratio = min(0.6, max(0.25, ratio))
            card = clipmod.card_settings(_load_cfg(), PREVIEW_W, PREVIEW_H, ratio) if style == "card" else None
            graph = clipmod.layout_filter(kind, PREVIEW_W, PREVIEW_H, 30, box, ratio=ratio, style=style, card=card)
            label = "[vout]"
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{at:.2f}", "-i", str(source),
                 "-filter_complex", graph, "-map", label, "-frames:v", "1", "-q:v", "4", str(out)],
                capture_output=True, timeout=40, check=True,
            )
        except (subprocess.SubprocessError, OSError):
            out.unlink(missing_ok=True)
            raise HTTPException(404, "That part of the video could not be shown.") from None
    return FileResponse(out, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})


@media.get("/edit-strip/{filename}")
def edit_strip(filename: str, key: str = "", start: float = 0.0, end: float = 60.0):
    """Ten small frames from start..end side by side, for the trim timeline (one request, not ten)."""
    if not valid_clip_key(key, "edit:" + Path(filename).name):
        raise HTTPException(401, "open this from the app")
    path = _safe_clip(filename)
    source = _source(_sidecar(path))
    duration = clipmod.probe(source)["duration"]
    start, end = max(0.0, float(start)), min(duration - 0.1, float(end))
    if end <= start:
        raise HTTPException(400, "nothing to show")
    stamp = f"{source}|{source.stat().st_mtime}|{start:.1f}|{end:.1f}|strip"
    cache = ROOT / "work" / "edit-frames"
    cache.mkdir(parents=True, exist_ok=True)
    out = cache / (hashlib.sha1(stamp.encode()).hexdigest()[:20] + ".jpg")
    if not out.is_file():
        from concurrent.futures import ThreadPoolExecutor

        from PIL import Image

        count = 10
        times = [start + (end - start) * (i + 0.5) / count for i in range(count)]

        def grab(at: float) -> bytes:
            proc = subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{at:.2f}", "-i", str(source), "-frames:v", "1",
                 "-vf", "scale=160:90:force_original_aspect_ratio=increase,crop=160:90", "-f", "image2pipe",
                 "-vcodec", "mjpeg", "-"],
                capture_output=True, timeout=40)
            return proc.stdout

        with ThreadPoolExecutor(max_workers=5) as pool:
            pictures = list(pool.map(grab, times))
        sheet = Image.new("RGB", (160 * count, 90), (11, 15, 28))
        for i, data in enumerate(pictures):
            try:
                sheet.paste(Image.open(BytesIO(data)).convert("RGB").resize((160, 90)), (160 * i, 0))
            except Exception:  # noqa: BLE001 - one missing picture leaves a dark gap, not an error
                continue
        sheet.save(out, quality=72)
    return FileResponse(out, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})
