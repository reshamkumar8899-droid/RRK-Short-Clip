"""Scan a video for its hottest moments and make clips from the ones picked.

The heat graph, the "moments, hottest first" list and the jobs behind them. A
scan and a make each run `python -m pipeline.scan` as a background job; the app
polls `/jobs/{id}` for its progress, read from the lines the job prints.
"""

from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from routes.auth import create_clip_key, get_current_user, local_in_demo_mode, valid_clip_key
from routes.studio import _JOBS, _LOCK, ROOT, _load_cfg, _new_job, _start_job

from pipeline import heat

router = APIRouter(
    prefix="/app", tags=["moments"],
    dependencies=[Depends(local_in_demo_mode), Depends(get_current_user)],
)
media = APIRouter(prefix="/app", tags=["moments"], dependencies=[Depends(local_in_demo_mode)])

LINE = re.compile(r"^\[\s*[\d.]+s\]\s*!?\s*")


def _report(ident: str) -> dict:
    report = heat.load(_load_cfg(), ident)
    if not report:
        raise HTTPException(404, "That scan is gone. Scan the video again.")
    return report


def _frame_url(ident: str, at: float) -> str:
    return f"/api/app/scan-frame/{quote(ident)}?at={at:.1f}&key={create_clip_key('scan:' + ident)}"


def _job_view(job: dict) -> dict:
    """Status, a percentage and words for the app, read from what the job printed."""
    percent, stage = 2, "Starting"
    result = ""
    for line in job.get("log") or []:
        text = LINE.sub("", line).strip()
        found = re.match(r"PROGRESS (\d+) (.+)", text)
        if found:
            percent, stage = int(found.group(1)), found.group(2)
            continue
        found = re.search(r"chunk (\d+)/(\d+):", text)
        if found:
            done, total = int(found.group(1)), int(found.group(2))
            percent, stage = 38 + round(54 * done / total), f"Listening to every word ({done} of {total})"
            continue
        if text.startswith("downloading the live-chat"):
            percent, stage = max(percent, 24), "Downloading the chat replay"
        found = re.search(r"planned (\d+) clip", text)
        if found:
            percent, stage = 10, f"Making clip 1 of {found.group(1)}"
        found = re.search(r"clip (\d+)/(\d+):", text)
        if found:
            done, total = int(found.group(1)), int(found.group(2))
            percent = 10 + round(88 * done / total)
            stage = f"Making clip {done + 1} of {total}" if done < total else "Finishing"
        found = re.match(r"SCAN_RESULT (\S+)", text)
        if found:
            result = found.group(1)
    problem = ""
    if job["status"] == "failed":
        lines = [LINE.sub("", line).strip() for line in job.get("log") or [] if line.strip()]
        lines = [line for line in lines if not line.startswith(("PROGRESS", "Traceback", "File "))]
        problem = (lines[-1] if lines else "It did not work.")[:300]
    if job["kind"] == "edit" and job["status"] in ("queued", "running"):
        elapsed = max(0.0, time.time() - float(job.get("started") or time.time()))
        percent, stage = min(94, 4 + int(elapsed * 1.1)), "Exporting your clip"
    if job["status"] == "done":
        percent, stage = 100, "Done"
    return {
        "id": job["id"], "kind": job["kind"], "status": job["status"], "percent": percent, "stage": stage,
        "scan": result or job.get("scan", ""), "files": job.get("files") or [], "problem": problem,
        "label": job.get("label", ""),
    }


def _busy(kind: str, target: str) -> dict | None:
    with _LOCK:
        for job in _JOBS.values():
            if job["kind"] == kind and job.get("target") == target and job["status"] in ("queued", "running"):
                return dict(job)
    return None


class ScanBody(BaseModel):
    url: str = Field(min_length=5, max_length=2000)


class MakeBody(BaseModel):
    picks: list[int] = Field(default_factory=list, max_length=10)
    custom: list[str] = Field(default_factory=list, max_length=5)


@router.post("/scans")
def start_scan(body: ScanBody):
    url = body.url.strip()
    if not re.match(r"https://(www\.|m\.)?(youtube\.com|youtu\.be)/", url):
        raise HTTPException(400, "Paste a YouTube link (it starts with https://youtube.com or https://youtu.be).")
    running = _busy("scan", url)
    if running:
        return _job_view(running)
    job = _new_job("scan", "Scanning the video", url)
    _start_job(job["id"], ["-m", "pipeline.scan", "scan", "--url", url])
    return _job_view(job)


@router.post("/scans/{ident}/rescan")
def rescan(ident: str):
    report = _report(ident)
    running = _busy("scan", report["source"])
    if running:
        return _job_view(running)
    if not Path(report["source"]).is_file():
        if not report.get("url"):
            raise HTTPException(400, "The video was deleted, so it cannot be scanned again.")
        return start_scan(ScanBody(url=report["url"]))
    job = _new_job("scan", "Scanning the video", report["source"])
    _start_job(job["id"], ["-m", "pipeline.scan", "scan", "--file", report["source"]])
    return _job_view(job)


@router.get("/scans")
def list_scans():
    with _LOCK:
        running = [dict(job) for job in _JOBS.values() if job["kind"] == "scan" and job["status"] in ("queued", "running")]
    return {"scans": heat.listing(_load_cfg()), "running": [_job_view(job) for job in running]}


@router.get("/scans/{ident}")
def get_scan(ident: str):
    report = _report(ident)
    report.pop("source", None)
    for moment in report.get("moments") or []:
        moment["frame"] = _frame_url(ident, moment["peak"])
    report["poster"] = _frame_url(ident, (report["moments"][0]["peak"] if report.get("moments") else 5.0))
    with _LOCK:
        jobs = [dict(job) for job in _JOBS.values() if job["kind"] == "make" and job.get("target") == ident]
    report["jobs"] = [_job_view(job) for job in sorted(jobs, key=lambda j: j["created"], reverse=True)[:3]]
    return report


@router.post("/scans/{ident}/make")
def make_clips(ident: str, body: MakeBody):
    report = _report(ident)
    if not Path(report["source"]).is_file():
        raise HTTPException(400, "The scanned video was deleted. Scan the link again.")
    known = {int(m["n"]) for m in report.get("moments") or []}
    picks = sorted(set(body.picks))
    if any(number not in known for number in picks):
        raise HTTPException(400, "One of the picked moments is not in this scan.")
    custom = [text.strip() for text in body.custom if text.strip()]
    if not picks and not custom:
        raise HTTPException(400, "Tick at least one moment, or mark your own.")
    if _busy("make", ident):
        raise HTTPException(409, "Clips from this video are already being made. Wait for them to finish.")
    total = len(picks) + len(custom)
    job = _new_job("make", f"Making {total} clip{'s' if total != 1 else ''}", ident)
    argv = ["-m", "pipeline.scan", "make", f"--scan={ident}", "--job", job["id"]]
    if picks:
        argv += ["--pick", ",".join(str(n) for n in picks)]
    for text in custom:
        argv += ["--custom", text]
    _start_job(job["id"], argv)
    return _job_view(job)


@router.get("/jobs/{job_id}")
def get_job(job_id: str):
    with _LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            raise HTTPException(404, "That job is gone. The app may have restarted.")
        return _job_view(dict(job))


@router.delete("/scans/{ident}")
def delete_scan(ident: str):
    _report(ident)
    (heat.folder(_load_cfg()) / f"{ident}.json").unlink(missing_ok=True)
    return {"deleted": True}


@media.get("/scan-frame/{ident}")
def scan_frame(ident: str, at: float = 0.0, key: str = ""):
    """One frame of the scanned video, for the moment cards and the graph."""
    if not heat.valid_id(ident) or not valid_clip_key(key, "scan:" + ident):
        raise HTTPException(401, "open this from the app")
    report = _report(ident)
    source = Path(report["source"])
    if not source.is_file():
        raise HTTPException(404, "the video was deleted")
    at = round(max(0.0, min(float(at), float(report["duration"]) - 0.5)), 1)
    cache = ROOT / "work" / "scan-frames"
    cache.mkdir(parents=True, exist_ok=True)
    frame = cache / f"{ident}-{at:.1f}.jpg"
    if not frame.is_file():
        subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{at:.1f}", "-i", str(source),
             "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "4", str(frame)],
            capture_output=True, timeout=30,
        )
    if not frame.is_file():
        raise HTTPException(404, "could not read that frame")
    return FileResponse(frame, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})
