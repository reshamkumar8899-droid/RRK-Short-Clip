"""Cover maker: design the picture YouTube shows for a clip, save it, download it, or send it to YouTube."""
from __future__ import annotations

import hashlib
import json
import subprocess
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from routes.auth import create_clip_key, get_current_user, local_in_demo_mode, valid_clip_key
from routes.editor import _layout_name
from routes.platforms import invoke, list_platforms
from routes.studio import ROOT, _load_cfg, _safe_clip, _sidecar

from pipeline import clip as clipmod
from pipeline import cover, editor

router = APIRouter(
    prefix="/app", tags=["cover"],
    dependencies=[Depends(local_in_demo_mode), Depends(get_current_user)],
)
media = APIRouter(prefix="/app", tags=["cover"], dependencies=[Depends(local_in_demo_mode)])

STRIP = 8


def _cache(name: str) -> Path:
    folder = ROOT / "work" / name
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _covers() -> Path:
    folder = _load_cfg().dir("paths.work", "work") / "covers"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _source(meta: dict) -> Path | None:
    source = Path(str(meta.get("source") or "")).expanduser()
    return source if str(meta.get("source") or "") and source.is_file() else None


def _duration(path: Path, meta: dict) -> float:
    return float(meta.get("duration") or 0) or clipmod.probe(path)["duration"]


def _key(name: str) -> str:
    return create_clip_key("cover:" + name)


def _check_key(key: str, filename: str) -> None:
    if not valid_clip_key(key, "cover:" + Path(filename).name):
        raise HTTPException(401, "open this from the app")


def _frame(path: Path, meta: dict, picture: str, at: float):
    """The picture behind the headline, full size, from the clip or (without captions) from its source."""
    from PIL import Image

    source = _source(meta) if picture == "clean" else None
    target = source or path
    stamp = f"{target}|{target.stat().st_mtime}|{path.stat().st_mtime}|{picture}|{at:.2f}"
    out = _cache("cover-frames") / (hashlib.sha1(stamp.encode()).hexdigest()[:20] + ".jpg")
    if not out.is_file():
        if source:
            info = clipmod.probe(source)
            layout = _layout_name(meta)
            kind, style, needs_box = editor.LAYOUTS[layout]
            box = None
            if needs_box:
                try:
                    box = clipmod.parse_facecam(str(meta.get("facecam") or ""), info["width"], info["height"])
                except ValueError:
                    box = None
                if box is None:
                    kind, style = "crop", "plain"
            ratio = min(0.6, max(0.25, float(meta.get("split_ratio") or 0.4)))
            card = clipmod.card_settings(_load_cfg(), cover.W, cover.H, ratio) if style == "card" else None
            graph = clipmod.layout_filter(kind, cover.W, cover.H, 30, box, ratio=ratio, style=style, card=card)
            seek = min(float(meta.get("start") or 0) + at, info["duration"] - 0.1)
            argv = ["-ss", f"{seek:.2f}", "-i", str(source), "-filter_complex", graph, "-map", "[vout]"]
        else:
            argv = ["-ss", f"{at:.2f}", "-i", str(path)]
        try:
            subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *argv, "-frames:v", "1",
                            "-q:v", "2", str(out)], capture_output=True, timeout=60, check=True)
        except (subprocess.SubprocessError, OSError):
            out.unlink(missing_ok=True)
            raise HTTPException(404, "That moment of the clip could not be shown.") from None
    return Image.open(out)


def _draw(path: Path, meta: dict, spec: dict):
    sticker = editor.sticker_path(spec["emoji"]) if spec["emoji"] else None
    return cover.render(_frame(path, meta, spec["picture"], spec["at"]), spec, sticker)


def _clean(path: Path, meta: dict, raw) -> dict:
    try:
        return cover.clean(raw, _duration(path, meta), _source(meta) is not None)
    except cover.CoverError as exc:
        raise HTTPException(400, str(exc)) from None


def _saved(meta: dict) -> Path | None:
    file = Path(str(meta.get("cover_file") or ""))
    return file if meta.get("cover_file") and file.is_file() else None


def _write_meta(path: Path, meta: dict) -> None:
    path.with_suffix(".json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")


def _view(path: Path, meta: dict) -> dict:
    name = path.name
    saved = _saved(meta)
    key = _key(name)
    return {
        "saved": bool(saved),
        "file_url": f"/api/app/cover-file/{quote(name)}?key={key}&v={int(saved.stat().st_mtime)}" if saved else "",
    }


# ---------------------------------------------------------------------- the app


@router.get("/clips/{filename}/cover")
def open_cover(filename: str):
    path = _safe_clip(filename)
    meta = _sidecar(path)
    has_source = _source(meta) is not None
    start = meta.get("cover") if isinstance(meta.get("cover"), dict) else cover.default(meta, has_source)
    name = path.name
    return {
        "cover": _clean(path, meta, start),
        "duration": _duration(path, meta),
        "has_source": has_source,
        "suggestions": cover.suggestions(meta),
        "styles": [{"id": key, "label": value[0]} for key, value in cover.STYLES.items()],
        "stickers": editor.sticker_names(),
        "key": _key(name),
        "image": f"/api/app/cover-image/{quote(name)}",
        "strip": f"/api/app/cover-strip/{quote(name)}?key={_key(name)}",
        **_view(path, meta),
    }


class CoverBody(BaseModel):
    cover: dict


@router.post("/clips/{filename}/cover")
def save_cover(filename: str, body: CoverBody):
    path = _safe_clip(filename)
    meta = _sidecar(path)
    if not meta:
        raise HTTPException(400, "The details of this clip are missing.")
    spec = _clean(path, meta, body.cover)
    image = _draw(path, meta, spec)
    old = _saved(meta)
    digest = hashlib.sha1(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:8]
    out = _covers() / f"{path.stem[:80]}-{digest}.jpg"
    image.save(out, "JPEG", quality=90, optimize=True)
    if out.stat().st_size > 2_000_000:  # YouTube refuses covers over 2 MB
        image.save(out, "JPEG", quality=78, optimize=True)
    if old and old != out:
        old.unlink(missing_ok=True)
    meta.update(cover=spec, cover_file=str(out))
    _write_meta(path, meta)
    return _view(path, meta)


@router.delete("/clips/{filename}/cover")
def remove_cover(filename: str):
    path = _safe_clip(filename)
    meta = _sidecar(path)
    old = _saved(meta)
    if old:
        old.unlink(missing_ok=True)
    meta.pop("cover", None)
    meta.pop("cover_file", None)
    _write_meta(path, meta)
    return {"saved": False}


@router.post("/clips/{filename}/cover/youtube")
def send_to_youtube(filename: str):
    """Put the saved cover on a clip that is already on YouTube."""
    path = _safe_clip(filename)
    meta = _sidecar(path)
    if not _saved(meta):
        raise HTTPException(400, "Save the cover first.")
    account = list_platforms()["youtube"]
    if not account:
        raise HTTPException(400, "Connect YouTube first.")
    request = {"account_id": account["id"], "file": str(path), "cover_seconds": 0}
    if not invoke("status", "youtube", request).get("receipt"):
        raise HTTPException(400, "This clip is not on YouTube yet. The cover goes up with it when it uploads.")
    return {"message": invoke("cover", "youtube", request).get("message") or "Cover sent."}


# ---------------------------------------------------------------------- pictures


@media.get("/cover-image/{filename}")
def cover_image(filename: str, key: str = "", spec: str = "{}", w: int = 540):
    """A live preview of the cover while it is being designed."""
    _check_key(key, filename)
    path = _safe_clip(filename)
    meta = _sidecar(path)
    try:
        raw = json.loads(spec)
    except ValueError:
        raise HTTPException(400, "unreadable cover") from None
    image = _draw(path, meta, _clean(path, meta, raw))
    width = min(cover.W, max(180, int(w)))
    image = image.resize((width, width * cover.H // cover.W), 3)
    buffer = BytesIO()
    image.save(buffer, "JPEG", quality=84)
    return Response(buffer.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=300"})


@media.get("/cover-strip/{filename}")
def cover_strip(filename: str, key: str = ""):
    """Eight small frames of the finished clip side by side, to pick the moment from."""
    _check_key(key, filename)
    path = _safe_clip(filename)
    duration = _duration(path, _sidecar(path))
    stamp = f"{path}|{path.stat().st_mtime}|cover-strip"
    out = _cache("cover-frames") / (hashlib.sha1(stamp.encode()).hexdigest()[:20] + ".jpg")
    if not out.is_file():
        from concurrent.futures import ThreadPoolExecutor

        from PIL import Image

        times = [duration * (i + 0.5) / STRIP for i in range(STRIP)]

        def grab(at: float) -> bytes:
            return subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{at:.2f}", "-i", str(path), "-frames:v", "1",
                 "-vf", "scale=108:192", "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
                capture_output=True, timeout=40).stdout

        with ThreadPoolExecutor(max_workers=4) as pool:
            pictures = list(pool.map(grab, times))
        sheet = Image.new("RGB", (108 * STRIP, 192), (19, 13, 11))
        for i, data in enumerate(pictures):
            try:
                sheet.paste(Image.open(BytesIO(data)).convert("RGB").resize((108, 192)), (108 * i, 0))
            except Exception:  # noqa: BLE001 - a missing frame leaves a dark gap
                continue
        sheet.save(out, quality=78)
    return FileResponse(out, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})


@media.get("/cover-file/{filename}")
def cover_file(filename: str, key: str = ""):
    _check_key(key, filename)
    path = _safe_clip(filename)
    saved = _saved(_sidecar(path))
    if not saved:
        raise HTTPException(404, "This clip has no saved cover.")
    return FileResponse(saved, media_type="image/jpeg", filename=f"{path.stem[:60]}-cover.jpg")
