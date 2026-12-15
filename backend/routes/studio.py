"""Clip Studio API.

Exposes the local shorts pipeline to the web UI: the clips already in `out/`
(with their sidecar metadata), the 22-tool catalog, trim/rerender/upload
actions, and background clip jobs driven by `run.py`.

The heavy pipeline modules are imported lazily inside handlers so this router
still loads when the optional packages (faster-whisper, yt-dlp, ...) are not
installed.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from routes.local_access import local_studio
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from config import settings

BACKEND_DIR = Path(__file__).resolve().parent.parent
ROOT = BACKEND_DIR.parent

# `pipeline/`, `publishers/` and `run.py` live at the repo root.
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

router = APIRouter(prefix="/studio", tags=["studio"], dependencies=[Depends(local_studio)])


# --------------------------------------------------------------------------- paths


def _clips_dir() -> Path:
    if "clips_dir" not in settings.model_fields_set:
        return _load_cfg().file("paths.out", "out").resolve()
    raw = Path(settings.clips_dir).expanduser()
    if raw.is_absolute():
        return raw
    for base in (Path.cwd(), BACKEND_DIR, ROOT):
        candidate = (base / raw).resolve()
        if candidate.is_dir():
            return candidate
    return (ROOT / "out").resolve()


def _safe_clip(filename: str) -> Path:
    directory = _clips_dir()
    candidate = (directory / Path(filename).name).resolve()
    if candidate.parent != directory or candidate.suffix.lower() != ".mp4" or not candidate.is_file():
        raise HTTPException(404, "clip not found")
    return candidate


def _sidecar(mp4: Path) -> dict:
    sidecar = mp4.with_suffix(".json")
    if not sidecar.is_file():
        return {}
    try:
        data = json.loads(sidecar.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _url(filename: str) -> str:
    return f"/api/studio/clips/{filename}/file"


# ----------------------------------------------------------------------------- tools


def _site_dirs() -> list[Path]:
    """The pipeline runs in the repo-root venv, not the backend's."""
    dirs = [ROOT / ".venv" / "Lib" / "site-packages"]
    dirs.extend((ROOT / ".venv" / "lib").glob("python*/site-packages"))
    return [d for d in dirs if d.is_dir()]


def _has_module(name: str) -> bool:
    try:
        if importlib.util.find_spec(name) is not None:
            return True
    except (ImportError, ValueError):
        pass
    for directory in _site_dirs():
        if (directory / name).is_dir() or (directory / f"{name}.py").is_file():
            return True
        if any(directory.glob(f"{name.replace('-', '_')}-*.dist-info")):
            return True
    return False


def _has_exe(name: str) -> bool:
    return shutil.which(name) is not None


_ffmpeg_filters: list[str] | None = None


def _ffmpeg_caps() -> list[str]:
    global _ffmpeg_filters
    if _ffmpeg_filters is not None:
        return _ffmpeg_filters
    caps: list[str] = []
    try:
        out = subprocess.run(
            ["ffmpeg", "-hide_banner", "-filters"],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
        caps = out.split()
    except Exception:  # noqa: BLE001 - ffmpeg missing is a valid state
        caps = []
    _ffmpeg_filters = caps
    return caps


def _tool(
    idx: int,
    slug: str,
    name: str,
    repo: str,
    category: str,
    what: str,
    ready: bool,
    kind: str = "package",
) -> dict:
    if kind == "external":
        state = "external"
    else:
        state = "ready" if ready else "missing"
    return {
        "id": idx,
        "slug": slug,
        "name": name,
        "repo": f"https://github.com/{repo}" if repo else "",
        "repo_label": repo,
        "category": category,
        "what": what,
        "state": state,
        "installed": bool(ready),
        "kind": kind,
    }


def tool_catalog() -> list[dict]:
    ffmpeg = _has_exe("ffmpeg")
    ffprobe = _has_exe("ffprobe")
    ass = "ass" in _ffmpeg_caps()
    return [
        _tool(1, "yt-dlp", "yt-dlp", "yt-dlp/yt-dlp", "grab", "pulls any VOD or stream", _has_exe("yt-dlp") or _has_module("yt_dlp")),
        _tool(2, "obs", "OBS Studio", "obsproject/obs-studio", "grab", "gameplay + facecam capture", False, "external"),
        _tool(3, "ai-shorts", "AI Shorts Generator", "Anil-matcha/AI-Shorts-Generator", "find", "finds the highlight, crops 9:16", False, "external"),
        _tool(4, "whisper", "Whisper", "openai/whisper", "find", "transcribes every word", _has_module("whisper")),
        _tool(5, "whisper-cpp", "whisper.cpp", "ggml-org/whisper.cpp", "find", "same, offline on a laptop", _has_module("whispercpp")),
        _tool(6, "stable-ts", "stable-ts", "jianfch/stable-ts", "find", "word-level timing for captions", _has_module("stable_whisper")),
        _tool(7, "pyannote", "pyannote-audio", "pyannote/pyannote-audio", "find", "who is talking when", _has_module("pyannote")),
        _tool(8, "opencv", "OpenCV", "opencv/opencv", "track", "crop and tracking logic", _has_module("cv2")),
        _tool(9, "supervision", "Supervision", "roboflow/supervision", "track", "detection overlays", _has_module("supervision")),
        _tool(10, "norfair", "Norfair", "tryolabs/norfair", "track", "keeps the face locked in frame", _has_module("norfair")),
        _tool(11, "deepfilter", "DeepFilterNet", "Rikorose/DeepFilterNet", "audio", "kills mic noise", _has_module("df")),
        _tool(12, "demucs", "Demucs", "facebookresearch/demucs", "audio", "splits voice from game music", _has_module("demucs")),
        _tool(13, "pysubs2", "pysubs2", "tkarabela/pysubs2", "captions", "batch-fixes timing and style", _has_module("pysubs2")),
        _tool(14, "libass", "libass", "libass/libass", "captions", "renders styled captions", ffmpeg and ass),
        _tool(15, "opencut", "OpenCut", "OpenCut-app/OpenCut", "edit", "timeline editor in the browser", False, "external"),
        _tool(16, "editly", "Editly", "mifi/editly", "edit", "edits built from code", False, "external"),
        _tool(17, "kdenlive", "Kdenlive", "KDE/kdenlive", "edit", "final cut and keyframes", False, "external"),
        _tool(18, "shotcut", "Shotcut", "mltframework/shotcut", "edit", "track mixing and filters", False, "external"),
        _tool(19, "realesrgan", "Real-ESRGAN", "xinntao/Real-ESRGAN", "polish", "upscales blurry frames", _has_module("realesrgan")),
        _tool(20, "rife", "RIFE", "hzwer/ECCV2022-RIFE", "polish", "smooth slow-mo", _has_module("rife")),
        _tool(21, "pyav", "PyAV", "PyAV-Org/PyAV", "export", "video processing in Python", _has_module("av")),
        _tool(22, "mediabunny", "Mediabunny", "Vanilagy/mediabunny", "export", "convert and export in the browser", False, "external"),
    ] + [
        {
            "id": 0,
            "slug": "ffmpeg",
            "name": "ffmpeg + ffprobe",
            "repo": "https://ffmpeg.org",
            "repo_label": "ffmpeg.org",
            "category": "core",
            "what": "the render engine for every clip",
            "state": "ready" if (ffmpeg and ffprobe) else "missing",
            "installed": bool(ffmpeg and ffprobe),
            "kind": "system",
        },
        {
            "id": 0,
            "slug": "faster-whisper",
            "name": "faster-whisper",
            "repo": "https://github.com/SYSTRAN/faster-whisper",
            "repo_label": "SYSTRAN/faster-whisper",
            "category": "core",
            "what": "captions inside the clip pipeline",
            "state": "ready" if _has_module("faster_whisper") else "missing",
            "installed": _has_module("faster_whisper"),
            "kind": "package",
        },
    ]


# ----------------------------------------------------------------------------- clips


def _clip_summary(mp4: Path) -> dict:
    meta = _sidecar(mp4)
    stat = mp4.stat()
    filename = mp4.name
    return {
        "filename": filename,
        "url": _url(filename),
        "thumb": f"/api/studio/clips/{filename}/thumb",
        "download": f"/api/studio/clips/{filename}/download",
        "size": stat.st_size,
        "modified": stat.st_mtime,
        "title": str(meta.get("title") or mp4.stem),
        "tags": meta.get("tags") or [],
        "hook": str(meta.get("hook") or ""),
        "description": str(meta.get("description") or ""),
        "credit": str(meta.get("credit") or ""),
        "source": str(meta.get("source") or ""),
        "source_url": str(meta.get("source_url") or ""),
        "channel": str(meta.get("channel") or ""),
        "facecam": str(meta.get("facecam") or ""),
        "duration": meta.get("duration"),
        "start": meta.get("start"),
        "layout": meta.get("layout"),
        "style": meta.get("style"),
        "split_ratio": meta.get("split_ratio"),
        "score": meta.get("score"),
        "reason": meta.get("reason"),
        "captions": meta.get("captions"),
        "lut": meta.get("lut"),
        "version": meta.get("version", 1),
        "rerendered_from": meta.get("rerendered_from"),
        "uploaded_at": meta.get("uploaded_at"),
        "video_id": meta.get("video_id"),
        "url_youtube": meta.get("url"),
    }


@router.get("/overview")
def overview() -> dict:
    directory = _clips_dir()
    clips = []
    if directory.is_dir():
        paths = sorted(
            (p for p in directory.glob("*.mp4") if p.is_file()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        clips = [_clip_summary(p) for p in paths]

    channels: set[str] = set()
    for clip in clips:
        if clip.get("channel"):
            channels.add(str(clip["channel"]))

    config: dict = {}
    try:
        config = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        config = {}

    tools = tool_catalog()
    ready = sum(1 for t in tools if t["state"] == "ready")
    external = sum(1 for t in tools if t["state"] == "external")

    return {
        "clips": clips,
        "count": len(clips),
        "channels": sorted(channels),
        "out_dir": str(directory),
        "tools": tools,
        "templates": sorted(p.stem for p in (ROOT / "templates").glob("*.json")),
        "tools_ready": ready,
        "tools_external": external,
        "settings": {
            "style": (config.get("layout") or {}).get("style") or "reel",
            "split_ratio": config.get("split_ratio", 0.45),
            "clips_per_video": config.get("clips_per_video", 3),
            "captions": config.get("captions", True) if isinstance(config.get("captions"), bool) else (config.get("captions") or {}).get("enabled", True),
            "niche": config.get("niche", ""),
            "voice": config.get("voice", ""),
            "llm_model": (config.get("llm") or {}).get("model", ""),
        },
    }


@router.get("/clips")
def list_clips() -> list[dict]:
    directory = _clips_dir()
    if not directory.is_dir():
        return []
    paths = sorted(
        (p for p in directory.glob("*.mp4") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return [_clip_summary(p) for p in paths]


@router.get("/clips/{filename}/meta")
def clip_meta(filename: str) -> dict:
    return _sidecar(_safe_clip(filename))


@router.get("/clips/{filename}/file")
def clip_file(filename: str) -> FileResponse:
    return FileResponse(_safe_clip(filename), media_type="video/mp4")


@router.get("/clips/{filename}/download")
def clip_download(filename: str) -> FileResponse:
    clip = _safe_clip(filename)
    return FileResponse(clip, media_type="video/mp4", filename=clip.name)


def _probe_size(path: Path) -> tuple[int, int]:
    proc = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height", "-of", "csv=p=0", str(path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    text = (proc.stdout or "").strip().splitlines()[0] if proc.stdout else ""
    parts = [p for p in text.replace(",", " ").split() if p]
    if len(parts) < 2:
        raise HTTPException(400, "could not read the source dimensions")
    return int(parts[0]), int(parts[1])


def _source_frame(clip: Path, meta: dict) -> tuple[Path, int, int]:
    source = Path(str(meta.get("source") or "")).expanduser()
    if not source.is_file():
        raise HTTPException(400, "the source video is gone, so its frame cannot be shown")
    width, height = _probe_size(source)
    start = float(meta.get("start") or 0.0)
    duration = float(meta.get("duration") or 0.0)
    at = start + max(0.0, min(1.0, duration / 2.0))
    cache = ROOT / "work" / "source-frames"
    cache.mkdir(parents=True, exist_ok=True)
    frame = cache / f"{clip.stem}-{int(source.stat().st_mtime)}.jpg"
    if not frame.is_file():
        try:
            subprocess.run(
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-ss", f"{at:.3f}", "-i", str(source),
                    "-frames:v", "1", "-vf", "scale=960:-2", str(frame),
                ],
                capture_output=True,
                timeout=30,
            )
        except Exception as exc:  # noqa: BLE001 - a missing frame is a 404
            raise HTTPException(404, f"could not extract a source frame: {exc}") from exc
    if not frame.is_file():
        raise HTTPException(404, "could not extract a source frame")
    return frame, width, height


@router.get("/clips/{filename}/source-frame")
def source_frame_info(filename: str) -> dict:
    clip = _safe_clip(filename)
    frame, width, height = _source_frame(clip, _sidecar(clip))
    frame_w = 960
    frame_h = max(2, int(round(height * frame_w / max(1, width))))
    frame_h -= frame_h % 2
    return {
        "frame_url": f"/api/studio/clips/{filename}/source-frame.jpg",
        "frame_width": frame_w,
        "frame_height": frame_h,
        "source_width": width,
        "source_height": height,
        "file": str(frame),
    }


@router.get("/clips/{filename}/source-frame.jpg")
def source_frame_file(filename: str) -> FileResponse:
    clip = _safe_clip(filename)
    frame, _, _ = _source_frame(clip, _sidecar(clip))
    return FileResponse(
        frame, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=3600"}
    )


@router.get("/clips/{filename}/thumb")
def clip_thumb(filename: str, at: float = 0.5) -> FileResponse:
    """A cached frame so the gallery has a poster before playback."""
    clip = _safe_clip(filename)
    if not _has_exe("ffmpeg"):
        raise HTTPException(404, "ffmpeg is not installed")
    cache = ROOT / "work" / "thumbs"
    cache.mkdir(parents=True, exist_ok=True)
    duration = float(_sidecar(clip).get("duration") or 60)
    at = round(max(0.0, min(at, duration - 0.1)), 2)
    frame = cache / f"{clip.stem}-{clip.stat().st_mtime_ns}-{at:.2f}.jpg"
    if not frame.is_file():
        try:
            subprocess.run(
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-ss", str(at), "-i", str(clip),
                    "-frames:v", "1", "-vf", "scale=540:-2", str(frame),
                ],
                capture_output=True,
                timeout=30,
            )
        except Exception as exc:  # noqa: BLE001 - a failed frame is a 404
            raise HTTPException(404, f"could not render a thumbnail: {exc}") from exc
    if not frame.is_file():
        raise HTTPException(404, "could not render a thumbnail")
    return FileResponse(
        frame,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=3600"},
    )


# ------------------------------------------------------------------------- actions


class TrimRequest(BaseModel):
    start: float = 0.0
    end: float | None = None


class RerenderRequest(BaseModel):
    style: Literal["card", "reel", "plain"] | None = None
    split_ratio: float | None = None
    facecam: str | None = None
    lut: str | None = None
    no_hook: bool = False
    captions: bool | None = None
    template: str = ""


class HookRequest(BaseModel):
    hook: str = ""


class UploadRequest(BaseModel):
    template: str = ""
    privacy: Literal["public", "unlisted", "private"] | None = None
    dry_run: bool = True


@router.post("/clips/{filename}/trim")
def trim_clip(filename: str, body: TrimRequest) -> dict:
    clip = _safe_clip(filename)
    try:
        trimmod = importlib.import_module("pipeline.trim")
        out = trimmod.trim_clip(clip, str(body.start), str(body.end) if body.end is not None else "")
    except Exception as exc:  # noqa: BLE001 - report the pipeline error as a 400
        raise HTTPException(400, str(exc)) from exc
    result = _clip_summary(Path(out)) if Path(out).is_file() else {}
    result["created"] = str(out)
    return result


_DETECT_SCRIPT = (
    "import json, sys\n"
    "from pathlib import Path\n"
    f"sys.path.insert(0, {str(ROOT)!r})\n"
    "from pipeline import clip\n"
    "src = Path(sys.argv[1])\n"
    "info = clip.probe(src)\n"
    "found = clip.detect_facecam(src, info['width'], info['height'], Path(sys.argv[2]), 0.10)\n"
    "cand = found.get('box') or found.get('candidate')\n"
    "box = ':'.join(str(v) for v in cand) if cand else ''\n"
    "candidates = [{'corner': c['corner'], 'score': float(c['score']), "
    "'peak': float(c['peak']), 'box': ':'.join(str(v) for v in c['box'])} "
    "for c in found.get('candidates', [])]\n"
    "print(json.dumps({\n"
    "  'source': str(src), 'width': info['width'], 'height': info['height'],\n"
    "  'box': box, 'candidate': box, 'accepted': bool(found.get('accepted')),\n"
    "  'score': float(found.get('score') or 0), 'peak': float(found.get('peak') or 0),\n"
    "  'corner': str(found.get('corner') or ''), 'candidates': candidates}))\n"
)


@router.post("/clips/{filename}/detect-facecam")
def detect_facecam_box(filename: str) -> dict:
    """Run the pipeline's auto-detector in the repo venv (it needs numpy)."""
    clip = _safe_clip(filename)
    meta = _sidecar(clip)
    source = Path(str(meta.get("source") or "")).expanduser()
    if not source.is_file():
        raise HTTPException(400, "the source video is gone, so its facecam cannot be detected")

    preview = ROOT / "work" / "preview-detect.png"
    try:
        proc = subprocess.run(
            [_python(), "-c", _DETECT_SCRIPT, str(source), str(preview)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(400, "facecam detection timed out") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise HTTPException(400, detail[-1] if detail else "facecam detection failed")
    try:
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError) as exc:
        raise HTTPException(400, "facecam detection returned no JSON") from exc


@router.post("/clips/{filename}/hook")
def set_hook(filename: str, body: HookRequest) -> dict:
    """Persist the on-screen hook into the sidecar so `rerender` burns it."""
    clip = _safe_clip(filename)
    meta = _sidecar(clip)
    meta["hook"] = body.hook.strip()
    clip.with_suffix(".json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return _clip_summary(clip)


@router.post("/clips/{filename}/rerender")
def rerender_clip(filename: str, body: RerenderRequest) -> dict:
    clip = _safe_clip(filename)
    job = _new_job("rerender", f"rerender {clip.stem}")
    argv = ["rerender", clip.stem]
    if body.style:
        argv += ["--style", body.style]
    if body.split_ratio is not None:
        argv += ["--split-ratio", str(body.split_ratio)]
    if body.facecam is not None:
        argv += ["--facecam", body.facecam]
    if body.lut:
        argv += ["--lut", body.lut]
    if body.no_hook:
        argv += ["--no-hook"]
    if body.captions is True:
        argv += ["--captions"]
    elif body.captions is False:
        argv += ["--no-captions"]
    if body.template:
        argv += ["--template", body.template]
    _start_job(job["id"], argv)
    return job


@router.post("/clips/{filename}/upload")
def upload_clip(filename: str, body: UploadRequest) -> dict:
    clip = _safe_clip(filename)
    try:
        cfg = _load_cfg()
        meta = _sidecar(clip)
        meta.setdefault("title", clip.stem)
        meta.setdefault("description", "#Shorts")
        meta.setdefault("tags", [])
        meta["file"] = str(clip)

        from pipeline import templates as templatesmod
        from publishers import get_publisher

        templates = templatesmod.load(cfg)
        template = (
            templatesmod.find(cfg, body.template) if body.template else (templates[0] if templates else None)
        )
        if template is None:
            raise ValueError("no upload template configured")
        meta = templatesmod.apply(meta, template)
        platform = str(template.get("platform") or "youtube")
        privacy = body.privacy or template.get("privacy") or cfg("upload.privacy", "private")

        publisher = get_publisher(cfg, platform)
        result = publisher.publish(meta, dry_run=True, privacy=privacy)
        return result.as_dict()
    except Exception as exc:  # noqa: BLE001 - surface the real reason
        raise HTTPException(400, str(exc)) from exc


def _load_cfg():
    from pipeline.config import load_config

    return load_config(ROOT / "config.json")


# ----------------------------------------------------------------------------- jobs


_JOBS: dict[str, dict] = {}
_LOCK = threading.Lock()


def _python() -> str:
    for candidate in (
        ROOT / ".venv" / "Scripts" / "python.exe",
        ROOT / ".venv" / "bin" / "python",
    ):
        if candidate.exists():
            return str(candidate)
    return sys.executable


def _new_job(kind: str, label: str, target: str = "") -> dict:
    job = {
        "id": uuid.uuid4().hex[:10],
        "kind": kind,
        "label": label,
        "target": target,
        "status": "queued",
        "created": time.time(),
        "started": None,
        "finished": None,
        "returncode": None,
        "log": [],
    }
    with _LOCK:
        _JOBS[job["id"]] = job
    return dict(job)


def _append(job_id: str, line: str) -> None:
    with _LOCK:
        job = _JOBS.get(job_id)
        if job is not None:
            job["log"].append(line.rstrip())
            if len(job["log"]) > 400:
                del job["log"][: len(job["log"]) - 400]


def _mark(job_id: str, **fields) -> None:
    with _LOCK:
        if job_id in _JOBS:
            _JOBS[job_id].update(fields)


def _run_argv(job_id: str, argv: list[str]) -> int:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    process = subprocess.Popen(
        [_python(), "-u", *argv] if argv[:1] == ["-m"] else [_python(), "-u", str(ROOT / "run.py"), *argv],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        env=env,
    )
    if process.stdout is not None:
        for line in process.stdout:
            if line.startswith("STUDIO_RESULTS "):
                _mark(job_id, files=json.loads(line.split(" ", 1)[1]))
            else:
                _append(job_id, line)
    return process.wait()


def _run_job(job_id: str, argv: list[str]) -> None:
    _mark(job_id, status="running", started=time.time())
    try:
        code = _run_argv(job_id, argv)
        _mark(
            job_id,
            status="done" if code == 0 else "failed",
            returncode=code,
            finished=time.time(),
        )
    except Exception as exc:  # noqa: BLE001 - keep the job record usable
        _append(job_id, f"error: {exc}")
        _mark(job_id, status="failed", finished=time.time(), returncode=-1)


def _start_job(job_id: str, argv: list[str]) -> None:
    threading.Thread(target=_run_job, args=(job_id, argv), daemon=True).start()


class JobRequest(BaseModel):
    source: Literal["url", "file"] = "file"
    url: str = ""
    file: str = ""
    style: Literal["card", "reel", "plain"] | None = None
    template: str = ""
    count: int = Field(default=3, ge=3, le=10)
    gameplay: bool = False
    channel: str = ""
    facecam: str = ""


@router.post("/jobs")
def create_job(body: JobRequest) -> dict:
    if body.source == "url" and not body.url.strip():
        raise HTTPException(400, "paste a video link first")
    if body.source == "file":
        source = Path(body.file).expanduser()
        if not source.is_file():
            raise HTTPException(400, f"no such file: {body.file}")

    target = body.url.strip() if body.source == "url" else str(source.resolve())
    with _LOCK:
        if any(j.get("target") == target and j["status"] in ("queued", "running") for j in _JOBS.values()):
            raise HTTPException(409, "This video is already being clipped. Wait for that job to finish.")

    label = body.url if body.source == "url" else Path(body.file).name
    job = _new_job("clip", f"clip {label}", target)
    argv = ["-m", "pipeline.studio_batch", "--job", job["id"], "--count", str(body.count)]
    if body.source == "url":
        argv.extend(["--url", body.url.strip()])
    else:
        argv.extend(["--file", str(source.resolve())])
    for flag in ("channel", "template", "style", "facecam"):
        value = getattr(body, flag)
        if value:
            argv.extend(["--" + flag, value])
    if body.gameplay:
        argv.append("--gameplay")
    _start_job(job["id"], argv)
    return job


@router.get("/jobs")
def list_jobs() -> list[dict]:
    with _LOCK:
        jobs = sorted(_JOBS.values(), key=lambda j: j["created"], reverse=True)
        return [dict(j) for j in jobs]


@router.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    with _LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            raise HTTPException(404, "job not found")
        return dict(job)


@router.delete("/jobs/{job_id}")
def forget_job(job_id: str) -> dict:
    with _LOCK:
        _JOBS.pop(job_id, None)
    return {"ok": True}
