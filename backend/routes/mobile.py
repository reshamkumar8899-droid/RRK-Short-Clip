"""The API of the RRK Clips app (phone, PC window, home-screen app).

Unlike the desktop Studio, which only answers to this computer, these routes can
be reached over the internet. Every one needs the login token, except the two
media routes, which need a key that only the token holder is given.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from config import settings
from routes.auth import create_clip_key, get_current_user, local_in_demo_mode, valid_clip_key
from routes.platforms import invoke, list_platforms
from routes.studio import ROOT, _clips_dir, _load_cfg, _python, _safe_clip, _sidecar, clip_thumb

from pipeline import runlock

VIDEO_TYPES = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}

router = APIRouter(
    prefix="/app", tags=["app"],
    dependencies=[Depends(local_in_demo_mode), Depends(get_current_user)],
)
media = APIRouter(prefix="/app", tags=["app"], dependencies=[Depends(local_in_demo_mode)])


# ------------------------------------------------------------------ what a run wrote


def _work(name: str) -> Path:
    path = _load_cfg().dir("paths.work", "work") / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _read(path: Path, default):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, type(default)) else default
    except (OSError, ValueError):
        return default


def _write(path: Path, data) -> None:
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(partial, path)


def _running() -> bool:
    return runlock.is_running(_work("auto") / "lock")


# (text in the log, what the app shows, share of one video's work that is done)
STAGES = [
    (re.compile(r"=== live now"), "Watching the live chat", 10),
    (re.compile(r"=== .+ ==="), "Reading the video", 4),
    (re.compile(r"downloading "), "Downloading the video", 10),
    (re.compile(r"transcribing "), "Listening to every word", 28),
    (re.compile(r"asking the LLM"), "Finding the best moments", 45),
]


def _progress() -> dict:
    """What the current run is doing, read from its log."""
    try:
        with (_work("auto") / "auto.log").open("rb") as log:
            log.seek(0, os.SEEK_END)
            log.seek(max(0, log.tell() - 40_000))
            text = log.read().decode("utf-8", "replace")
    except OSError:
        return {}
    title, stage, percent, planned = "", "Starting", 2, 0
    for line in text.rsplit("########", 1)[-1].splitlines():
        found = re.search(r"=== (?!live now)(.+) ===$", line)
        if found:
            title = found.group(1)
        for pattern, name, share in STAGES:
            if pattern.search(line):
                stage, percent = name, share
                break
        found = re.search(r"planned (\d+) clip", line)
        if found:
            planned = int(found.group(1))
            stage, percent = f"Making clip 1 of {planned}", 50
        found = re.search(r"clip (\d+)/(\d+):", line)
        if found:
            done, planned = int(found.group(1)), int(found.group(2))
            percent = 50 + round(42 * done / max(1, planned))
            stage = f"Making clip {done + 1} of {planned}" if done < planned else "Uploading to YouTube"
    return {"title": title, "stage": stage, "percent": percent}


# ----------------------------------------------------------------------- running it


def _auto(*args: str, stdin: str | None = None, timeout: int = 120) -> str:
    """One quick `run.py auto` command. Its last line is the answer."""
    try:
        p = subprocess.run(
            [_python(), "-X", "utf8", "run.py", "auto", *args], cwd=ROOT, input=stdin,
            capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "That took too long. Try again.") from None
    if p.returncode:
        lines = [x for x in (p.stdout + p.stderr).splitlines() if x.strip()]
        message = re.sub(r"^.*?\[\s*[\d.]+s\]\s*!?\s*", "", lines[-1]) if lines else "It did not work."
        raise HTTPException(400, message[:300])
    return p.stdout


_worker_lock = threading.Lock()


def _work_queue(everything: bool = False) -> None:
    """Start a run unless one is going. It carries on until the inbox is empty."""

    def work():
        if not _worker_lock.acquire(blocking=False):
            return
        try:
            extra = [] if everything else ["--links"]
            for _ in range(20):
                while _running():
                    time.sleep(3)
                subprocess.run(
                    [_python(), "-X", "utf8", "run.py", "auto", "run", "--background", *extra],
                    cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                # A link can arrive just as the run ends.
                if not (_work("auto") / "links.txt").exists():
                    return
                extra = ["--links"]
        finally:
            _worker_lock.release()

    threading.Thread(target=work, daemon=True).start()


def _schedule() -> dict:
    plan = {"on": True, "hours": 12, "last": 0.0} | _read(_work("auto") / "schedule.json", {})
    if not settings.server_mode:
        plan["on"] = _pc_schedule_on()
    return plan


_pc_schedule = {"at": 0.0, "on": False}


def _pc_schedule_on() -> bool:
    """On a PC, Windows Task Scheduler starts the runs. Asking it is slow, so the answer is kept a minute."""
    if time.time() - _pc_schedule["at"] > 60:
        from pipeline import auto

        _pc_schedule.update(at=time.time(), on=bool(auto.next_run()))
    return _pc_schedule["on"]


def scheduler() -> None:
    """On a server there is no Windows Task Scheduler, so the app keeps the time."""
    while True:
        time.sleep(60)
        try:
            plan = _schedule()
            if plan["on"] and time.time() - plan["last"] >= plan["hours"] * 3600:
                _write(_work("auto") / "schedule.json", {**plan, "last": time.time()})
                _work_queue(everything=True)
        except Exception as exc:  # noqa: BLE001 - the clock must keep going
            print(f"schedule: {type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------- home


@router.get("/home")
def home():
    cfg = _load_cfg()
    memory = _read(_work("auto") / "state.json", {})
    running = _running()
    progress = _progress() if running else {}
    queue = []
    for key, entry in memory.get("videos", {}).items():
        if not entry.get("asked"):
            continue
        queue.append({
            "id": key,
            "title": entry.get("title") or entry.get("url") or key,
            "url": entry.get("url") or "",
            "status": {"new": "waiting", "hunted": "done"}.get(entry["status"], entry["status"]),
            "problem": entry.get("problem") if entry["status"] != "done" else None,
            "at": entry.get("found_at") or 0,
        })
    queue.sort(key=lambda item: item["at"], reverse=True)
    for item in queue:
        if running and item["status"] == "waiting" and item["title"] == progress.get("title"):
            item["status"] = "working"
            break
    inbox = _work("auto") / "links.txt"
    incoming = inbox.read_text(encoding="utf-8").splitlines() if inbox.exists() else []
    for line in reversed(incoming):
        name = line.removeprefix("upload:").partition("-")[2] if line.startswith("upload:") else line
        queue.insert(0, {"id": line, "title": name, "url": "", "status": "waiting", "problem": None, "at": time.time()})
    clips = memory.get("clips", [])
    plan = _schedule()
    return {
        "running": running,
        "progress": progress,
        "queue": queue[:12],
        "counts": {
            "waiting": sum(c.get("status") == "waiting" for c in clips),
            "uploaded": sum(c.get("status") == "uploaded" for c in clips),
            "clips": sum(1 for _ in _clips_dir().glob("*.mp4")) if _clips_dir().is_dir() else 0,
        },
        "daily_limit": int(cfg("publish.youtube.daily_limit", 6)),
        "uploads_today": _uploads_today(),
        "last_run": memory.get("last_run") or None,
        "youtube": list_platforms()["youtube"],
        "vidiq": _has_key("VIDIQ_API_KEY"),
        "ai": _has_key("GEMINI_API_KEY") or _has_key("OPENAI_API_KEY"),
        "schedule": {"on": plan["on"], "hours": plan["hours"], "managed": settings.server_mode},
        "pc": not settings.server_mode,
        "google_file": _google_file().is_file(),
    }


def _uploads_today() -> int:
    from pipeline import state

    return state.uploads_today("youtube")


def _has_key(name: str) -> bool:
    if os.environ.get(name):
        return True
    try:
        lines = (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return False
    return any(line.strip().startswith(f"{name}=") and line.split("=", 1)[1].strip() for line in lines)


class Link(BaseModel):
    url: str = Field(min_length=3, max_length=2000)


@router.post("/links")
def add_link(body: Link):
    # Text shared from another app can hold more than the link.
    found = re.search(r"https?://\S+", body.url)
    _auto("queue", "--", found.group(0) if found else body.url.strip())
    _work_queue()
    return {"queued": True}


@router.post("/retry")
def retry():
    _work_queue()
    return {"started": True}


@router.post("/run")
def run_now():
    _work_queue(everything=True)
    return {"started": True}


@router.post("/upload")
async def upload(request: Request, name: str):
    """A video from the phone or PC, sent as the raw request body."""
    suffix = Path(name).suffix.lower()
    if suffix not in VIDEO_TYPES:
        raise HTTPException(415, "Choose a video file (MP4, MOV, MKV or WebM).")
    stem = re.sub(r"[^\w .-]", "", Path(name).stem).strip(" .-")[:80] or "video"
    folder = _work("uploads")
    size = int(request.headers.get("content-length") or 0)
    if size > settings.max_video_bytes:
        raise HTTPException(413, f"The video is larger than {settings.max_video_bytes // 10**9} GB.")
    if shutil.disk_usage(folder).free < size * 2 + 2 * 10**9:
        raise HTTPException(507, "There is not enough free space for this video.")
    final = folder / f"{uuid.uuid4().hex[:8]}-{stem}{suffix}"
    partial = final.with_suffix(".part")
    written = 0
    try:
        with partial.open("wb") as out:
            async for chunk in request.stream():
                written += len(chunk)
                if written > settings.max_video_bytes:
                    raise HTTPException(413, "The video is too large.")
                out.write(chunk)
        if not written or (size and written != size):
            raise HTTPException(400, "The upload was interrupted. Try again.")
        partial.replace(final)
    finally:
        partial.unlink(missing_ok=True)
    from starlette.concurrency import run_in_threadpool

    await run_in_threadpool(_auto, "queue", "--uploaded", "--", final.name)
    _work_queue()
    return {"queued": True}


# --------------------------------------------------------------------------- clips


def _privacy() -> dict:
    return _read(_work("auto") / "privacy.json", {})


def _summary(mp4: Path, states: dict, privacy: dict) -> dict:
    meta, known = _sidecar(mp4), states.get(mp4.name, {})
    uploaded = known.get("status") == "uploaded" or mp4.name in privacy or bool(meta.get("video_id"))
    key = create_clip_key(mp4.name)
    return {
        "filename": mp4.name,
        "video": f"/api/clips/{quote(mp4.name)}?key={key}",
        "thumb": f"/api/app/thumb/{quote(mp4.name)}?key={key}",
        "title": str(meta.get("title") or mp4.stem),
        "description": str(meta.get("description") or ""),
        "tags": [str(tag) for tag in meta.get("tags") or []],
        "duration": meta.get("duration"),
        "modified": mp4.stat().st_mtime,
        "source": str(meta.get("credit") or meta.get("channel") or ""),
        "score": (meta.get("seo") or {}).get("title_score"),
        "state": (privacy.get(mp4.name) or meta.get("privacy") or "private") if uploaded
        else {"check": "check", "failed": "failed"}.get(known.get("status"), "ready"),
        "youtube_url": known.get("url") or meta.get("url") or "",
        "problem": known.get("problem") if not uploaded else None,
    }


@router.get("/clips")
def clips():
    folder = _clips_dir()
    if not folder.is_dir():
        return []
    memory = _read(_work("auto") / "state.json", {})
    states = {Path(item["file"]).name: item for item in memory.get("clips", [])}
    privacy = _privacy()
    files = sorted(folder.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    return [_summary(mp4, states, privacy) for mp4 in files[:200]]


class Text(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    description: str = Field(max_length=5000)


class Publish(Text):
    privacy: Literal["public", "unlisted", "private"]


def _save_text(path: Path, body: Text) -> dict:
    meta = _sidecar(path)
    if not meta:
        raise HTTPException(400, "The details of this clip are missing.")
    meta.update(title=body.title.strip(), description=body.description.strip())
    _write(path.with_suffix(".json"), meta)
    return meta


@router.post("/clips/{filename}/text")
def save_text(filename: str, body: Text):
    _save_text(_safe_clip(filename), body)
    return {"saved": True}


@router.post("/clips/{filename}/publish")
def publish(filename: str, body: Publish):
    path = _safe_clip(filename)
    account = list_platforms()["youtube"]
    if not account:
        raise HTTPException(400, "Connect YouTube first.")
    if body.privacy == "public":
        from routes.precheck import refuse_if_blocked

        refuse_if_blocked(path, body.title, body.description)
    meta = _save_text(path, body)
    tags, total = [], 0
    for tag in meta.get("tags") or []:
        total += len(str(tag)) + 3
        if total <= 450 and len(tags) < 15:
            tags.append(str(tag))
    request = {
        "account_id": account["id"], "file": str(path), "privacy": body.privacy,
        "title": meta["title"], "description": meta["description"], "tags": tags,
        "cover_seconds": round(float(meta.get("duration") or 0) * 0.45, 2),
    }
    receipt = invoke("status", "youtube", request)["receipt"]
    result = invoke("visibility" if receipt else "publish", "youtube", request)
    _write(_work("auto") / "privacy.json", _privacy() | {filename: result.get("privacy") or body.privacy})
    return {"privacy": result.get("privacy") or body.privacy, "url": result.get("url") or ""}


@router.delete("/clips/{filename}")
def delete(filename: str):
    path = _safe_clip(filename)
    cover_file = str(_sidecar(path).get("cover_file") or "")
    try:
        path.unlink()
    except OSError:
        raise HTTPException(409, "The clip is in use right now. Try again in a moment.") from None
    path.with_suffix(".json").unlink(missing_ok=True)
    if cover_file:
        Path(cover_file).unlink(missing_ok=True)
    return {"deleted": True}


@media.get("/thumb/{filename}")
def thumb(filename: str, key: str = ""):
    if not valid_clip_key(key, filename):
        raise HTTPException(401, "open this from the app")
    return clip_thumb(filename, at=1.0)


# ------------------------------------------------------------------------ settings


def _channels() -> list[str]:
    path = _load_cfg().file("auto.channels_file", "channels.txt")
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return []
    return [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]


class Channel(BaseModel):
    channel: str = Field(min_length=2, max_length=300)


@router.get("/channels")
def channels():
    return _channels()


@router.post("/channels")
def add_channel(body: Channel):
    _auto("add", "--", body.channel.strip())
    return _channels()


@router.post("/channels/remove")
def remove_channel(body: Channel):
    _auto("remove", "--", body.channel.strip())
    return _channels()


class Schedule(BaseModel):
    on: bool
    hours: int = Field(default=12, ge=1, le=24)


@router.post("/schedule")
def set_schedule(body: Schedule):
    plan = _schedule() | body.model_dump()
    if not settings.server_mode:
        # Windows Task Scheduler runs it, so it also works while the dashboard is closed.
        if body.on:
            _auto("on", "--every", str(body.hours))
        else:
            _auto("off")
        _pc_schedule.update(at=time.time(), on=body.on)
    _write(_work("auto") / "schedule.json", plan)
    return {"on": plan["on"], "hours": plan["hours"], "managed": settings.server_mode}


def _google_file() -> Path:
    return _load_cfg().file("upload.client_secrets", "secrets/client_secret.json")


class YouTubeSetup(BaseModel):
    client: dict | None = None


@router.post("/youtube")
def connect_youtube(body: YouTubeSetup | None = None):
    """Opens Google's sign-in in this PC's browser and waits for it."""
    if settings.server_mode:
        raise HTTPException(400, "Connect YouTube on the PC that runs Shorts Studio.")
    if body and body.client:
        app = body.client.get("installed") or {}
        if not isinstance(app, dict) or not app.get("client_id") or not app.get("client_secret"):
            raise HTTPException(400, "That is not the right file. Download the JSON of a 'Desktop app' client from Google.")
        path = _google_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"installed": app}), encoding="utf-8")
    if not _google_file().is_file():
        raise HTTPException(400, "Choose your Google file first.")
    answer = _auto("youtube", timeout=660)
    found = re.search(r"YouTube is connected: (.+)", answer)
    return {"connected": True, "name": found.group(1).strip() if found else ""}


class Key(BaseModel):
    key: str = Field(min_length=10, max_length=500)


@router.post("/ai")
def connect_ai(body: Key):
    """A free Google AI Studio key writes better titles, hooks and descriptions."""
    import requests

    key = body.key.strip().strip("\"'")
    if not re.fullmatch(r"[\x21-\x7e]{20,}", key):
        raise HTTPException(400, "That does not look like a Google AI key.")
    try:
        answer = requests.get("https://generativelanguage.googleapis.com/v1beta/models",
                              headers={"x-goog-api-key": key}, timeout=20)
    except requests.RequestException:
        raise HTTPException(400, "Google could not be reached. Check your internet connection.") from None
    if answer.status_code in (400, 401, 403):
        raise HTTPException(400, "Google did not accept this key. Copy it again from aistudio.google.com/apikey.")
    path = ROOT / ".env"
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.exists() else []
    lines = [line for line in lines if not line.strip().startswith("GEMINI_API_KEY=")]
    path.write_text("\n".join([*lines, f"GEMINI_API_KEY={key}"]) + "\n", encoding="utf-8")
    os.environ["GEMINI_API_KEY"] = key
    return {"connected": True}


@router.post("/vidiq")
def connect_vidiq(body: Key):
    answer = _auto("vidiq", stdin=body.key.strip() + "\n")
    found = re.search(r"([\d.]+) credits left", answer)
    return {"connected": True, "credits": found.group(1) if found else None}
