"""Scan a video for its hottest moments, then make clips from the ones you pick.

    python -m pipeline.scan scan --url https://youtu.be/...      (or --file C:\\video.mp4)
    python -m pipeline.scan make --scan <id> --pick 1,3 --custom 750-790 --job <job>

`scan` writes work/scans/<id>.json (see heat.py) and prints `SCAN_RESULT <id>`.
`make` cuts exactly the picked windows and prints `STUDIO_RESULTS [files]`.
Lines starting with `PROGRESS <percent> <words>` tell the app how far it is.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from . import clip, fetch, heat, studio_batch
from .config import Cfg, load_config
from .util import log, warn

MAX_CUSTOM = 180.0


def progress(percent: int, text: str) -> None:
    print(f"PROGRESS {percent} {text}", flush=True)


def shared(cfg, job: str = "") -> Cfg:
    """Downloads and transcripts are shared; a `make` job renders in its own folder."""
    base = cfg.dir("paths.work", "work")
    paths = {**cfg("paths", {}), "cache": str(base / "cache"), "downloads": str(base / "downloads")}
    data = {**cfg.data, "paths": paths}
    if job:
        work = base / "studio-batches" / job
        work.mkdir(parents=True, exist_ok=True)
        data["paths"] = {**paths, "work": str(work)}
        data["studio"] = {"batch": job, "template": ""}
    return Cfg(data)


def read_comments(url: str, cookies: str = "") -> list[dict] | None:
    """The top comments, for the timestamps people write in them. None if not readable."""
    try:
        p = fetch._run(
            ["--skip-download", "--write-comments", "--no-warnings", "--no-playlist",
             "--extractor-args", "youtube:max_comments=300,all,0,0;comment_sort=top",
             "--dump-single-json", *fetch._cookie_args(cookies), url],
            timeout=180,
        )
    except Exception as exc:  # noqa: BLE001 - comments are a bonus
        warn(f"could not read the comments ({exc})")
        return None
    line = next((ln for ln in (p.stdout or "").splitlines() if ln.strip().startswith("{")), "")
    if p.returncode or not line:
        warn("could not read the comments")
        return None
    try:
        data = json.loads(line)
    except ValueError:
        return None
    return [{"text": c.get("text") or "", "like_count": c.get("like_count") or 0}
            for c in data.get("comments") or [] if isinstance(c, dict)]


def scan(cfg, url: str = "", file: str = "") -> dict:
    work_cfg = shared(cfg)
    progress(3, "Reading the video")
    cookies = fetch.cookies_setting(cfg, None)
    fetched: dict = {}
    if url:
        url = studio_batch.youtube_url(url.strip())
        meta = fetch._dump_metadata(url, cookies_from_browser=cookies)
        if meta.get("is_live") or meta.get("live_status") in ("is_live", "is_upcoming", "post_live"):
            raise ValueError("This stream is still live or still processing. Scan it once it has ended.")
        progress(8, "Downloading the video")
        info = fetch.fetch(work_cfg, "", url, metadata=meta, reuse=True)
        source = Path(info["file"])
        fetched = {**info, "id": meta.get("id") or info.get("id"), "title": meta.get("title") or info.get("title"),
                   "channel": meta.get("channel") or meta.get("uploader") or info.get("channel"),
                   "heatmap": meta.get("heatmap") or info.get("heatmap") or [], "view_count": meta.get("view_count")}
    else:
        source = Path(file).expanduser().resolve()
        if not source.is_file():
            raise ValueError(f"No such video: {file}")
        record = source.with_suffix(".fetch.json")
        if record.is_file():
            try:
                fetched = json.loads(record.read_text(encoding="utf-8"))
            except ValueError:
                fetched = {}
        url = url or str(fetched.get("url") or "")

    info = clip.probe(source)
    if info["duration"] <= 0:
        raise ValueError("Could not read how long this video is.")
    comments = None
    if url and "youtu" in url:
        progress(28, "Reading the comments")
        comments = read_comments(url, cookies)
    progress(32, "Measuring the loudness")
    series = clip.loudness_series(source) if info["has_audio"] else []
    words = None
    if info["has_audio"]:
        progress(38, "Listening to every word")
        try:
            words = clip.transcribe_full(source, work_cfg.dir("paths.cache", "work/cache"), info["duration"], work_cfg)
        except Exception as exc:  # noqa: BLE001 - the other signals still work
            warn(f"could not transcribe the video ({exc})")
    progress(94, "Finding the hottest moments")
    report = heat.from_source(cfg, source, duration=info["duration"], series=series, words=words or None,
                              fetched=fetched, comments=comments, url=url)
    log(f"scan saved: {report['id']} ({len(report['moments'])} moments)")
    print(f"SCAN_RESULT {report['id']}", flush=True)
    return report


def parse_custom(text: str) -> tuple[float, float]:
    """'750-790' or '12:30-13:10' -> seconds."""
    parts = [part.strip() for part in re.split(r"\s*-\s*|\s+to\s+", text.strip()) if part.strip()]
    if len(parts) != 2:
        raise ValueError(f"'{text}' is not a from-to time")
    start, end = (fetch.parse_timecode(part) for part in parts)
    if end <= start:
        raise ValueError("The end time must be after the start time.")
    if end - start < 3:
        raise ValueError("A clip must be at least 3 seconds long.")
    if end - start > MAX_CUSTOM:
        raise ValueError("A Short can be at most 3 minutes long.")
    return start, end


def make(cfg, ident: str, picks: list[int], custom: list[str], job: str) -> list[str]:
    report = heat.load(cfg, ident)
    if not report:
        raise ValueError("That scan is gone. Scan the video again.")
    source = Path(report["source"])
    if not source.is_file():
        raise ValueError("The scanned video was deleted. Scan the link again.")
    moments = {int(m["n"]): m for m in report.get("moments") or []}
    chosen, keys = [], []
    for number in picks:
        moment = moments.get(number)
        if not moment:
            raise ValueError(f"There is no moment {number} in this scan.")
        chosen.append({"start": moment["start"], "end": moment["end"], "score": moment["heat"] / 100,
                       "reason": "; ".join(moment.get("reasons") or [])})
        keys.append(str(number))
    for text in custom:
        start, end = parse_custom(text)
        if end > float(report["duration"]) + 0.5:
            raise ValueError("That time is past the end of the video.")
        chosen.append({"start": start, "end": end, "reason": "marked by you"})
        keys.append(f"{start:g}-{end:g}")
    if not chosen:
        raise ValueError("Pick at least one moment.")
    progress(5, f"Making {len(chosen)} clip{'s' if len(chosen) != 1 else ''}")
    longest = max(item["end"] - item["start"] for item in chosen)
    results = clip.clip_video(source, shared(cfg, job), channel=report.get("channel") or "",
                              source_url=report.get("url") or "", chosen=chosen,
                              min_len=3.0, max_len=max(60.0, longest + 1.0))
    files = [Path(item["file"]).name for item in results]
    report = heat.load(cfg, ident) or report
    made = report.get("made") or {}
    for key, name in zip(keys, files):
        made.setdefault(key, [])
        if isinstance(made[key], str):
            made[key] = [made[key]]
        made[key].append(name)
    report["made"] = made
    heat.save(cfg, report)
    print("STUDIO_RESULTS " + json.dumps(files), flush=True)
    log(f"made {len(files)} clip(s)")
    return files


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m pipeline.scan")
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("scan")
    one.add_argument("--url", default="")
    one.add_argument("--file", default="")
    two = sub.add_parser("make")
    two.add_argument("--scan", required=True)
    two.add_argument("--pick", default="")
    two.add_argument("--custom", action="append", default=[])
    two.add_argument("--job", required=True)
    args = parser.parse_args()
    try:
        cfg = load_config()
        if args.command == "scan":
            if not (args.url or args.file):
                raise ValueError("Paste a video link first.")
            scan(cfg, url=args.url, file=args.file)
        else:
            picks = [int(part) for part in args.pick.split(",") if part.strip()]
            make(cfg, args.scan, picks, args.custom, args.job)
    except (ValueError, RuntimeError, OSError, fetch.FetchError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
