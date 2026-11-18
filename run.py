#!/usr/bin/env python3
"""Shorts Studio - topic in, finished 9:16 Short out (optionally uploaded)."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from pipeline import ideas as ideasmod  # noqa: E402
from pipeline import llm, state, tts, upload as uploadmod  # noqa: E402
from pipeline.config import load_config  # noqa: E402
from pipeline.make import make  # noqa: E402
from pipeline.util import has_encoder, has_filter, log, run, warn  # noqa: E402

MIN_PYTHON = (3, 10)


def _module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def cmd_doctor(cfg, args) -> int:
    ok = True
    warnings = 0

    def check(label: str, passed: bool, hint: str = "") -> None:
        nonlocal ok
        ok = ok and passed
        print(f"  {'OK  ' if passed else 'FAIL'}  {label}{('  -> ' + hint) if hint and not passed else ''}")

    def note(label: str, passed: bool, hint: str = "") -> None:
        nonlocal warnings
        if not passed:
            warnings += 1
        print(f"  {'OK  ' if passed else 'warn'}  {label}{('  -> ' + hint) if hint and not passed else ''}")

    print("environment")
    check(
        f"python {sys.version.split()[0]} (need {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+)",
        sys.version_info >= MIN_PYTHON,
        f"install Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer",
    )

    ffmpeg_ok = True
    for tool in ("ffmpeg", "ffprobe"):
        try:
            run([tool, "-version"])
            check(tool, True)
        except Exception:
            ffmpeg_ok = False
            check(tool, False, "install ffmpeg and add it to PATH")

    check("libx264 encoder", ffmpeg_ok and has_encoder("libx264"), "use an ffmpeg build with libx264 (gyan.dev builds have it)")
    check("libass captions (ass filter)", ffmpeg_ok and has_filter("ass"), "use an ffmpeg build with libass")

    print("python packages")
    check("edge-tts", _module("edge_tts"), "pip install -r requirements.txt")
    check("requests", _module("requests"), "pip install -r requirements.txt")
    note("google-api-python-client", _module("googleapiclient"), "needed for --upload: pip install -r requirements.txt")
    note("google-auth-oauthlib", _module("google_auth_oauthlib"), "needed for --upload: pip install -r requirements.txt")

    print("clipping (only needed for run.py clip)")
    if not _module("faster_whisper"):
        note(
            "faster-whisper captions",
            False,
            "pip install faster-whisper (about 200 MB + a model on first run) - clips render without it, just without captions",
        )
    else:
        # Importing the package proves nothing: every real transcription failed
        # once inside PyAV while this line said OK. Transcribe a real wav instead,
        # and print the exception when it breaks.
        from pipeline import clip as clipmod

        cached = clipmod.model_cached()
        if not cached:
            print("        (downloading the base whisper model once, about 75 MB)")
        transcribed, detail = clipmod.transcription_probe(local_files_only=cached)
        check("faster-whisper transcribes a test wav", transcribed, detail)

    print("downloading (only needed for run.py fetch)")
    from pipeline import fetch as fetchmod

    downloaded, version = fetchmod.have_ytdlp()
    note(
        f"yt-dlp {version}" if downloaded else "yt-dlp",
        downloaded,
        "pip install yt-dlp (or winget install yt-dlp) - only `run.py fetch` needs it",
    )

    print("keys")
    check("LLM configured", llm.available(cfg), "set GEMINI_API_KEY in .env (or switch llm.provider)")
    # B-roll is optional: without a key the renderer falls back to gradients, so this
    # line is always a warning and never a hard failure.
    pexels_key = bool(os.getenv("PEXELS_API_KEY", "").strip())
    pixabay_key = bool(os.getenv("PIXABAY_API_KEY", "").strip())
    if pexels_key or pixabay_key:
        sources = " + ".join(n for n, has in (("Pexels", pexels_key), ("Pixabay", pixabay_key)) if has)
        note(f"b-roll keys: {sources}", True)
    else:
        note(
            "b-roll keys",
            False,
            "free keys at pexels.com/api or pixabay.com/api/docs (gradients are used without one)",
        )

    if getattr(args, "live", False):
        print("llm models (live)")
        results = llm.probe(cfg)
        if not results:
            note("live model check", False, "needs llm.provider=gemini and GEMINI_API_KEY")
        else:
            for name, answered, detail in results:
                note(name, answered, detail)
            check(
                "at least one model answers",
                any(answered for _, answered, _ in results),
                "every model failed - wait a few minutes, then rerun; or change llm.model in config.json",
            )

    print("assets")
    music = cfg.dir("paths.assets", "assets") / "music"
    tracks = [p for p in music.glob("*") if p.suffix.lower() in (".mp3", ".m4a", ".wav", ".ogg")] if music.exists() else []
    note("background music", bool(tracks), f"drop .mp3 files in {music}")

    print("youtube (only needed for --upload)")
    secrets = cfg.file("upload.client_secrets", "secrets/client_secret.json")
    token = cfg.file("upload.token", "secrets/token.json")
    note("OAuth client secret", secrets.exists(), f"save the desktop-app client JSON to {secrets}")
    if secrets.exists():
        # Catch the two mistakes people actually make: the wrong client type, and a
        # half-copied file. Both would otherwise fail deep inside the OAuth flow.
        try:
            blob = json.loads(secrets.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            note("client secret format", False, f"not valid JSON ({exc}) - download it again")
        else:
            desktop = isinstance(blob, dict) and "installed" in blob
            note(
                "client secret format",
                desktop,
                "the JSON has no 'installed' section - create the OAuth client as type 'Desktop app', not 'Web application'",
            )
    note("OAuth token", token.exists(), "created automatically on the first upload")

    if not ok:
        print("\nfix the FAIL lines above")
        return 1
    print(f"\nall good - run: python run.py make --topic \"your topic\" ({warnings} warning(s))")
    return 0


def cmd_ideas(cfg, args) -> int:
    found = ideasmod.generate(args.n, cfg, state.topics())
    for i, topic in enumerate(found, start=1):
        print(f"{i:2d}. {topic}")
    return 0


def cmd_make(cfg, args) -> int:
    meta = make(
        args.topic,
        cfg,
        do_upload=args.upload,
        privacy=args.privacy,
        keep_work=args.keep_work,
        force_upload=args.force_upload,
    )
    print(json.dumps({k: v for k, v in meta.items() if k != "scenes"}, indent=2, ensure_ascii=False))
    return 1 if meta.get("upload_error") else 0


def cmd_batch(cfg, args) -> int:
    used = state.topics()
    topics = ideasmod.generate(args.n, cfg, used)
    if not topics:
        warn("no topics left")
        return 1

    rendered = 0
    failed = 0
    not_uploaded = 0
    for i, topic in enumerate(topics, start=1):
        log(f"=== batch {i}/{len(topics)} ===")
        try:
            meta = make(
                topic,
                cfg,
                do_upload=args.upload,
                privacy=args.privacy,
                keep_work=args.keep_work,
                force_upload=args.force_upload,
            )
        except Exception as exc:  # noqa: BLE001
            failed += 1
            warn(f"skipped '{topic}': {exc}")
            continue

        rendered += 1
        if meta.get("upload_error"):
            not_uploaded += 1
            warn(f"upload failed for '{topic}'; the video is still at {meta.get('file')}")

    if failed:
        warn(f"{failed} of {len(topics)} video(s) failed")
    if not_uploaded:
        warn(f"{not_uploaded} video(s) rendered but not uploaded")
    if rendered == 0:
        warn("nothing was rendered")
        return 1
    return 1 if (failed or not_uploaded) else 0


def cmd_upload(cfg, args) -> int:
    path = Path(args.file)
    if not path.exists():
        warn(f"no such file: {path}")
        return 1
    sidecar = path.with_suffix(".json")
    if sidecar.exists():
        meta = json.loads(sidecar.read_text(encoding="utf-8-sig"))
    else:
        meta = {"title": path.stem, "description": "#Shorts", "tags": []}
    try:
        video_id = uploadmod.upload(path, meta, cfg, args.privacy)
    except Exception as exc:  # noqa: BLE001 - a missing token is a message, not a traceback
        warn(f"upload failed: {exc}")
        return 1

    # Record what went out: without this the only trace of an upload is the log line.
    meta["video_id"] = video_id
    meta["url"] = f"https://youtube.com/shorts/{video_id}"
    meta["privacy"] = args.privacy or cfg("upload.privacy", "public")
    meta["uploaded_at"] = datetime.now().isoformat(timespec="seconds")
    sidecar.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")

    print(meta["url"])
    print(f"studio: https://studio.youtube.com/video/{video_id}/edit")
    return 0


def cmd_voices(cfg, args) -> int:
    for name, gender in tts.list_voices(args.filter):
        print(f"{name:45s} {gender}")
    return 0


def cmd_selftest(cfg, args) -> int:
    from pipeline import selftest

    return 1 if selftest.run(verbose=True) else 0


def cmd_clip(cfg, args) -> int:
    from pipeline import clip as clipmod

    try:
        results = clipmod.clip_video(
            Path(args.file),
            cfg,
            channel=args.channel,
            count=args.count,
            min_len=args.min_len,
            max_len=args.max_len,
            layout=args.layout,
            facecam=args.facecam,
            split_ratio=args.split_ratio,
            bottom=args.bottom,
            do_captions=False if args.captions == "off" else None,
            do_upload=args.upload,
            privacy=args.privacy,
            keep_work=args.keep_work,
        )
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        warn(str(exc))
        return 1
    if not results:
        warn("no clips were produced")
        return 1
    print(
        json.dumps(
            [{k: v for k, v in r.items() if k != "transcript"} for r in results],
            indent=2,
            ensure_ascii=False,
        )
    )
    return 1 if any(r.get("upload_error") for r in results) else 0


def cmd_rerender(cfg, args) -> int:
    from pipeline import rerender as rerendermod

    try:
        meta = rerendermod.rerender(
            cfg,
            args.clip_id,
            facecam=args.facecam,
            split_ratio=args.split_ratio,
            no_hook=args.no_hook,
            captions_on=args.captions_on,
        )
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        warn(str(exc))
        return 1
    print(
        json.dumps(
            {k: v for k, v in meta.items() if k != "transcript"},
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


def cmd_queue(cfg, args) -> int:
    from pipeline import queue as queuemod

    action = args.queue_action

    if action == "list":
        rows = queuemod.entries(cfg)
        if not rows:
            print("the queue is empty - run `run.py clip` to add a clip")
            return 0
        print(f"{'id':52s} {'status':11s} {'len':>6s}  channel / hook")
        for row in rows:
            length = f"{row['duration']:.1f}s" if isinstance(row["duration"], (int, float)) else "-"
            tail = row["channel"] or "-"
            if row["hook"]:
                tail += f'  | {row["hook"]}'
            if row["version"] and int(row["version"]) > 1:
                tail += f"  (v{row['version']})"
            print(f"{row['id']:52s} {row['status']:11s} {length:>6s}  {tail}")
        return 0

    if action == "publish":
        return _publish_one(cfg, args)

    try:
        if action == "approve":
            queuemod.approve(cfg, args.clip_id, permission_type=args.permission_type, proof=args.proof)
        elif action == "reject":
            queuemod.reject(cfg, args.clip_id, reason=args.reason)
        else:
            print(f"unknown queue action {action!r}")
            return 2
    except (queuemod.QueueError, ValueError) as exc:
        warn(str(exc))
        return 1
    return 0


def _publish_one(cfg, args) -> int:
    from pipeline import queue as queuemod, safety
    from publishers import get_publisher

    try:
        entry = queuemod.find(cfg, args.clip_id)
        if entry["status"] != "approved":
            raise queuemod.QueueError(
                f"{entry['id']} is {entry['status']}, not approved - nothing is uploaded until a "
                f"clip is approved (`run.py queue approve {entry['id']}`)"
            )

        # Re-check everything at publish time: config.json may have changed since approval.
        safety.check_publishable(cfg, entry["meta"], stage="publish")
        channel = entry["meta"].get("channel", "")
        if not safety.permission_ok(cfg, channel):
            raise queuemod.QueueError(
                f"{channel} no longer carries permission_type + proof in allowed_sources - "
                "publishing refused"
            )

        publisher = get_publisher(cfg, args.platform)
        result = publisher.publish(entry["meta"], dry_run=args.dry_run, privacy=args.privacy)
    except (ValueError, RuntimeError) as exc:
        warn(str(exc))
        return 1

    if result.dry_run:
        print(f"DRY RUN - nothing was uploaded: {result.detail}")
        print(json.dumps(result.as_dict(), indent=2, ensure_ascii=False))
        return 0

    queuemod.mark_uploaded(
        cfg, entry["id"], result.platform, result.video_id, result.url, result.privacy
    )
    print(result.url or result.detail)
    return 0


def cmd_fetch(cfg, args) -> int:
    from pipeline import fetch as fetchmod

    try:
        info = fetchmod.fetch(
            cfg,
            args.channel,
            args.url,
            do_clip=args.clip,
            max_hours=args.max_hours,
        )
    except (fetchmod.FetchError, FileNotFoundError, ValueError, RuntimeError) as exc:
        warn(str(exc))
        return 1
    print(json.dumps(info, indent=2, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="run.py", description="Shorts Studio")
    parser.add_argument("--config", default=None, help="path to config.json")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="check tools, keys and assets").add_argument(
        "--live",
        action="store_true",
        help="also ping every model in the LLM chain (slower, needs the key)",
    )

    p = sub.add_parser("ideas", help="print topic ideas")
    p.add_argument("-n", type=int, default=10)

    p = sub.add_parser("make", help="render one video")
    p.add_argument("--topic", required=True)
    p.add_argument("--upload", action="store_true")
    p.add_argument("--force-upload", action="store_true", help="upload even with a placeholder script or silent voice")
    p.add_argument("--privacy", choices=["public", "unlisted", "private"], default=None)
    p.add_argument("--keep-work", action="store_true")

    p = sub.add_parser("batch", help="render several videos from generated ideas")
    p.add_argument("-n", type=int, default=3)
    p.add_argument("--upload", action="store_true")
    p.add_argument("--force-upload", action="store_true", help="upload even with a placeholder script or silent voice")
    p.add_argument("--privacy", choices=["public", "unlisted", "private"], default=None)
    p.add_argument("--keep-work", action="store_true")

    p = sub.add_parser("upload", help="upload an existing mp4 (+ .json sidecar)")
    p.add_argument("--file", required=True)
    p.add_argument("--privacy", choices=["public", "unlisted", "private"], default=None)

    p = sub.add_parser("voices", help="list edge-tts voices")
    p.add_argument("--filter", default="en-US")

    sub.add_parser("selftest", help="run the offline self-checks (no keys, no network)")

    p = sub.add_parser("clip", help="cut vertical shorts out of one long video")
    p.add_argument("--file", required=True, help="source video you own or may use")
    p.add_argument("--channel", default="", help="streamer name; must be listed in allowed_sources")
    p.add_argument("--count", type=int, default=0, help="how many clips (default: clips_per_video in config.json)")
    p.add_argument("--min-len", type=float, default=20.0, help="shortest clip in seconds")
    p.add_argument("--max-len", type=float, default=60.0, help="longest clip in seconds")
    p.add_argument("--layout", choices=["auto", "crop", "pad", "split"], default="auto",
                   help="auto = split when a facecam is known, else crop")
    p.add_argument("--facecam", default="", help="webcam box x:y:w:h in source pixels")
    p.add_argument("--split-ratio", type=float, default=None,
                   help="creator pane share of the frame (default: split_ratio in config.json)")
    p.add_argument("--bottom", default="", help="loop this video (muted) as the game pane")
    p.add_argument("--captions", choices=["auto", "off"], default="auto", help="auto = use faster-whisper if installed")
    p.add_argument("--upload", action="store_true")
    p.add_argument("--privacy", choices=["public", "unlisted", "private"], default=None)
    p.add_argument("--keep-work", action="store_true")

    p = sub.add_parser("rerender", help="rebuild one clip with new framing (no LLM, no new moment search)")
    p.add_argument("clip_id", help="the clip's file name stem, or a unique prefix of it")
    p.add_argument("--facecam", default=None, help="x:y:w:h in source pixels (overrides the sidecar)")
    p.add_argument("--split-ratio", type=float, default=None,
                   help="creator pane share of the frame, e.g. 0.4 (overrides the sidecar)")
    p.add_argument("--no-hook", action="store_true", help="drop the hook text for this version")
    p.add_argument("--no-captions", dest="captions_on", action="store_false", default=None,
                   help="burn the credit but not the karaoke captions")
    p.add_argument("--captions", dest="captions_on", action="store_true", default=None,
                   help="force karaoke captions on")

    p = sub.add_parser("queue", help="approve clips and publish approved ones")
    p.add_argument("queue_action", nargs="?", choices=["list", "approve", "reject", "publish"],
                   help="list / approve <id> / reject <id> / publish <id>")
    p.add_argument("clip_id", nargs="?", default="", help="the clip id shown by `queue list`")
    p.add_argument("--reason", default="", help="why it was rejected (kept with the clip)")
    p.add_argument("--permission-type", default="", choices=["", "campaign", "written", "public_policy"],
                   help="record the permission at approval time, when config.json has none yet")
    p.add_argument("--proof", default="", help="where the permission lives (URL or note)")
    p.add_argument("--platform", default="youtube", help="where to publish (default youtube)")
    p.add_argument("--privacy", choices=["public", "unlisted", "private"], default=None)
    p.add_argument("--dry-run", action="store_true",
                   help="run every check and report what would happen, without uploading")

    p = sub.add_parser("fetch", help="download one video from an allowed channel, then optionally clip it")
    p.add_argument("--channel", required=True, help="must be in allowed_sources with permission_type + proof")
    p.add_argument("--url", required=True, help="the video link; must belong to --channel")
    p.add_argument("--clip", action="store_true", help="run the clip pipeline on the download and queue the results")
    p.add_argument("--max-hours", type=float, default=None,
                   help="refuse anything longer than this (default: fetch.max_hours, 4)")

    args = parser.parse_args(argv)

    # `queue` has sub-actions of its own (list/approve/reject/publish). They are
    # parsed here rather than with nested subparsers so the ids stay positional.
    if args.command == "queue":
        if not args.queue_action:
            parser.error("queue needs an action: list, approve, reject or publish")
    cfg = load_config(Path(args.config) if args.config else None)

    handlers = {
        "doctor": cmd_doctor,
        "ideas": cmd_ideas,
        "make": cmd_make,
        "batch": cmd_batch,
        "upload": cmd_upload,
        "voices": cmd_voices,
        "selftest": cmd_selftest,
        "clip": cmd_clip,
        "rerender": cmd_rerender,
        "queue": cmd_queue,
        "fetch": cmd_fetch,
    }
    return handlers[args.command](cfg, args)


if __name__ == "__main__":
    raise SystemExit(main())
