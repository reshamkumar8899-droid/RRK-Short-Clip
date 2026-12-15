"""Create a review batch from a YouTube video, a live capture, or a local file."""
import argparse
import json
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from . import clip, fetch, livestream, templates
from .config import Cfg, load_config
from .util import log


def youtube_url(url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in {
        "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"
    } or parsed.username or parsed.password or parsed.port not in (443, None):
        raise ValueError("Paste a YouTube HTTPS video or live-stream link.")
    return url


def record_live(meta, folder, seconds):
    inputs = livestream.pick_formats(meta, max_height=720)
    dest = folder / "live-capture.mp4"
    log(f"Recording {seconds} seconds from the live stream")
    args = ["ffmpeg", "-nostdin", "-loglevel", "error"]
    for item in inputs:
        args.extend(["-rw_timeout", "30000000"])
        headers = livestream.headers_for(meta, item)
        for key, option in (("User-Agent", "-user_agent"), ("Referer", "-referer")):
            if headers.get(key):
                args.extend([option, headers[key]])
        args.extend(["-i", item["url"]])
    args.extend(["-t", str(seconds), "-map", "0:v:0", "-map", f"{len(inputs)-1}:a:0",
                 "-c:v", "copy", "-c:a", "aac", "-movflags", "+faststart", str(dest)])
    try:
        result = subprocess.run(args, capture_output=True, timeout=seconds + 120)
    except subprocess.TimeoutExpired:
        raise RuntimeError("The live stream stopped responding during capture.") from None
    if result.returncode or not dest.is_file():
        raise RuntimeError("Live capture failed. Check the stream and try again.")
    return dest


def prepare(cfg, args):
    work = cfg.dir("paths.work", "work") / "studio-batches" / args.job
    work.mkdir(parents=True, exist_ok=True)
    # Each job renders in its own folder, but downloads and transcripts are shared
    # so the same video is fetched and transcribed only once.
    shared = cfg.dir("paths.work", "work")
    cfg = Cfg({**cfg.data, "studio": {"batch": args.job, "template": args.template},
               "paths": {**cfg("paths", {}), "work": str(work), "cache": str(shared / "cache"),
                         "downloads": str(shared / "downloads")}})
    channel = args.channel
    if args.url:
        url = youtube_url(args.url)
        log("Checking the YouTube link")
        metadata = fetch._dump_metadata(url, cookies_from_browser=fetch.cookies_setting(cfg, None))
        if metadata.get("is_live") or metadata.get("live_status") == "is_live":
            source = record_live(metadata, work, args.count * 60)
            channel = channel or metadata.get("channel") or metadata.get("uploader") or ""
        else:
            info = fetch.fetch(cfg, channel, url, metadata=metadata, reuse=True)
            source, channel = Path(info["file"]), info["channel"]
    else:
        source = Path(args.file).expanduser().resolve()
    if args.template:
        cfg = templates.apply_look(cfg, templates.load_look(args.template))
    duration = clip.probe(source)["duration"]
    slot = duration / args.count
    if slot < 3:
        raise ValueError(f"This source is too short for {args.count} distinct clips of at least 3 seconds.")
    # On a short source leave some slack, or no picked moment could ever fit.
    min_len = 20.0 if slot >= 20 else max(3.0, slot * 0.6)
    max_len = max(min_len + 0.01, min(60.0, slot))
    results = clip.clip_video(source, cfg, channel=channel, count=args.count, source_url=args.url,
                              min_len=min_len, max_len=max_len,
                              style=args.style, facecam=args.facecam, require_game=args.gameplay)
    files = [Path(item["file"]).name for item in results]
    if not files:
        raise RuntimeError("No usable clips were found in this source.")
    print("STUDIO_RESULTS " + json.dumps(files), flush=True)
    log(f"Prepared {len(files)} of {args.count} requested clips")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--job", required=True)
    parser.add_argument("--url", default="")
    parser.add_argument("--file", default="")
    parser.add_argument("--channel", default="")
    parser.add_argument("--count", type=int, choices=range(3, 11), required=True)
    parser.add_argument("--style", default=None)
    parser.add_argument("--template", default="")
    parser.add_argument("--facecam", default="")
    parser.add_argument("--gameplay", action="store_true")
    try:
        prepare(load_config(), parser.parse_args())
    except (ValueError, RuntimeError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
