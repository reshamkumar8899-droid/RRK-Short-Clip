#!/usr/bin/env python3
"""Shorts Studio - topic in, finished 9:16 Short out (optionally uploaded)."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

# Windows pipes default to the locale code page (cp1252). Video titles can contain
# emoji, and a failed print must never kill a download or a render.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except Exception:  # noqa: BLE001 - old/redirected streams may not support it
        pass

from pipeline import ideas as ideasmod  # noqa: E402
from pipeline import llm, state, tts  # noqa: E402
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

    # Watermark and sound effects are optional; report the mode and the pool size.
    from pipeline import sfx as sfxmod
    from pipeline import watermark as watermarkmod

    wm = watermarkmod.settings(cfg)
    if bool(cfg("watermark.enabled", False)) and not wm.enabled:
        note("watermark", False, "enabled, but it has no usable text or image in assets/watermark")
    else:
        note(f"watermark ({wm.mode})", True)

    effects = sfxmod.count(cfg)
    if sfxmod.enabled(cfg):
        note(f"sound effects ({effects} files)", effects > 0,
             "sfx.enabled is true but assets/sfx is empty - drop royalty-free .mp3/.wav files there")
    else:
        note(f"sound effects (disabled, {effects} files)", True)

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
    from pipeline import templates as templatesmod
    from publishers import get_publisher

    path = Path(args.file)
    if not path.exists():
        warn(f"no such file: {path}")
        return 1
    sidecar = path.with_suffix(".json")
    if sidecar.exists():
        try:
            meta = json.loads(sidecar.read_text(encoding="utf-8-sig"))
        except ValueError as exc:
            warn(f"could not read {sidecar.name}: {exc}")
            return 1
    else:
        meta = {"title": path.stem, "description": "#Shorts", "tags": []}

    template = (
        templatesmod.find(cfg, args.template)
        if args.template
        else templatesmod.load(cfg)[0]
    )
    if template is None:
        warn(
            f"unknown upload template {args.template!r}. Available: "
            + ", ".join(templatesmod.names(cfg))
        )
        return 1
    meta = templatesmod.apply(meta, template)
    meta["file"] = str(path)
    if meta.get("video_id") and not args.dry_run and not getattr(args, "again", False):
        warn(
            f"{path.name} was already uploaded: {meta.get('url') or meta['video_id']} "
            "(pass --again to upload a second copy)"
        )
        return 1
    privacy = (
        args.privacy
        or str(template.get("privacy") or "").strip()
        or cfg("upload.privacy", "private")
    )
    platform = str(template.get("platform") or "youtube")

    try:
        publisher = get_publisher(cfg, platform)
        result = publisher.publish(meta, dry_run=args.dry_run, privacy=privacy)
    except (ValueError, RuntimeError) as exc:
        warn(str(exc))
        return 1

    if result.dry_run:
        print(f"DRY RUN - nothing was uploaded: {result.detail}")
        print(json.dumps(result.as_dict(), indent=2, ensure_ascii=False))
        return 0

    meta["video_id"] = result.video_id
    meta["url"] = result.url
    meta["privacy"] = result.privacy
    meta["uploaded_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    sidecar.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    print(result.url or result.detail)
    print(f"studio: https://studio.youtube.com/video/{result.video_id}/edit")
    return 0


def cmd_voices(cfg, args) -> int:
    for name, gender in tts.list_voices(args.filter):
        print(f"{name:45s} {gender}")
    return 0


def cmd_monetize(cfg, args) -> int:
    from pipeline.monetize import all_platforms, search

    platforms = search(args.filter) if args.filter else all_platforms()
    if not platforms:
        print("no platforms match that filter")
        return 0
    for p in platforms:
        print(f"[{p.category}] {p.name}")
        print(f"  {p.summary}")
        print(f"  How to earn: {p.how_to_earn}")
        print(f"  {p.url}")
        print()
    return 0


def cmd_selftest(cfg, args) -> int:
    from pipeline import selftest

    return 1 if selftest.run(verbose=True) else 0


def cmd_template(cfg, args) -> int:
    from pipeline import templates as templatesmod

    action = args.action
    try:
        if action == "save":
            path = templatesmod.save(cfg, args.name)
            log(f"saved look template: {path}")
            return 0
        if action == "list":
            names = templatesmod.list_names()
            if not names:
                log(f"no saved templates in {templatesmod.look_dir()}")
                return 0
            for name in names:
                print(name)
            return 0
        if action == "show":
            look = templatesmod.load_look(args.name)
            print(json.dumps(look, indent=2, ensure_ascii=False))
            return 0
    except templatesmod.LookError as exc:
        warn(str(exc))
        return 1
    warn(f"unknown template action {action!r}")
    return 1


def cmd_clip(cfg, args) -> int:
    from pipeline import clip as clipmod
    from pipeline import templates as templatesmod

    try:
        if args.template:
            cfg = templatesmod.apply_look(
                cfg, templatesmod.load_look(args.template)
            )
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
            keep_work=args.keep_work,
            source_url=getattr(args, "source_url", ""),
            forced_hook=args.hook,
            style=args.style,
            require_game=False if args.no_game_check else None,
            lut=args.lut,
        )
    except (templatesmod.LookError, FileNotFoundError, ValueError, RuntimeError) as exc:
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
    from pipeline import templates as templatesmod

    edit = None
    if args.edit:
        try:
            edit = json.loads(Path(args.edit).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            warn(f"could not read the edit file: {exc}")
            return 1
    try:
        meta = rerendermod.rerender(
            cfg,
            args.clip_id,
            facecam=args.facecam,
            split_ratio=args.split_ratio,
            no_hook=args.no_hook,
            captions_on=args.captions_on,
            style=args.style,
            lut=args.lut,
            template=args.template,
            edit=edit,
        )
    except (templatesmod.LookError, FileNotFoundError, ValueError, RuntimeError) as exc:
        warn(str(exc))
        return 1
    if edit is not None:
        print("STUDIO_RESULTS " + json.dumps([str(meta.get("file") or "")], ensure_ascii=False))
    print(
        json.dumps(
            {k: v for k, v in meta.items() if k != "transcript"},
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


def cmd_trim(cfg, args) -> int:
    from pipeline import trim as trimmod

    try:
        out = trimmod.trim_clip(Path(args.file), args.start, args.end)
    except (trimmod.TrimError, FileNotFoundError, ValueError, RuntimeError) as exc:
        warn(str(exc))
        return 1
    sidecar = out.with_suffix(".json")
    duration = None
    if sidecar.exists():
        try:
            duration = json.loads(sidecar.read_text(encoding="utf-8-sig")).get("duration")
        except ValueError:
            duration = None
    print(json.dumps({"file": str(out), "duration": duration}, indent=2, ensure_ascii=False))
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
            start=args.start,
            end=args.end,
            cookies_from_browser=args.cookies_from_browser,
            download_chat=False if args.no_live_chat else None,
        )
    except (fetchmod.FetchError, FileNotFoundError, ValueError, RuntimeError) as exc:
        warn(str(exc))
        return 1
    print(json.dumps(info, indent=2, ensure_ascii=False))
    return 0


def cmd_auto(cfg, args) -> int:
    from pipeline import auto, fetch, vidiq

    try:
        if args.action == "run":
            if args.background:
                return auto.run_in_background(cfg, args.links)
            auto.run(cfg, args.links)
        elif args.action == "queue":
            print("queued", auto.add_file(cfg, args.item) if args.uploaded else auto.add_link(cfg, args.item))
        elif args.action == "vidiq":
            auto.connect_vidiq()
        elif args.action == "youtube":
            auto.connect_youtube(cfg)
        elif args.action == "link":
            auto.clip_now(cfg, args.url)
        elif args.action == "add":
            print("added", auto.add_channel(cfg, args.channel))
        elif args.action == "remove":
            if not auto.remove_channel(cfg, args.channel):
                warn("that channel is not in the list")
                return 1
            print("removed")
        elif args.action == "on":
            auto.turn_on(args.every, args.at)
            auto.show_status(cfg)
        elif args.action == "off":
            print("schedule is off" if auto.turn_off() else "it was not on")
        elif args.action == "menu":
            auto.menu(cfg)
        else:
            auto.show_status(cfg)
    except (auto.AutoError, fetch.FetchError, vidiq.VidiqError) as exc:
        warn(str(exc))
        return 1
    except KeyboardInterrupt:
        print("\nstopped")
        return 1
    return 0


def cmd_cleanup(cfg, args) -> int:
    from pipeline import cleanup

    try:
        unused = cleanup.unused_downloads(cfg)
    except cleanup.CleanupError as exc:
        warn(str(exc))
        return 1
    total = 0
    for path in unused:
        size = path.stat().st_size
        total += size
        print(f"{size / 1e6:8.0f} MB  {path}")
    if not unused:
        print("nothing to clean up: every download is used by a clip in out/")
        return 0
    if not args.delete:
        print(f"\n{len(unused)} unused download(s), {total / 1e9:.2f} GB. Add --delete to remove them.")
        return 0
    failed = cleanup.delete(unused)
    for path in failed:
        warn(f"could not delete {path} (is it open?)")
    print(f"\ndeleted {len(unused) - len(failed)} of {len(unused)} download(s)")
    return 1 if failed else 0


def cmd_livehunt(cfg, args) -> int:
    from pipeline import livehunt

    try:
        livehunt.hunt(
            cfg,
            args.url,
            channel=args.channel,
            threshold=args.threshold,
            auto_clip=args.auto_clip,
            cookies_from_browser=args.cookies_from_browser,
            stop_after=args.stop_after,
            top=args.top,
        )
    except (livehunt.HuntError, KeyboardInterrupt) as exc:
        if isinstance(exc, KeyboardInterrupt):
            print()  # clean line after ^C
        else:
            warn(str(exc))
            return 1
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
    p.add_argument("--template", default="", help="name from upload.templates in config.json")
    p.add_argument("--privacy", choices=["public", "unlisted", "private"], default=None)
    p.add_argument("--dry-run", action="store_true",
                   help="show what would be uploaded without sending anything")
    p.add_argument("--again", action="store_true",
                   help="upload a second copy of a clip that was already uploaded")

    p = sub.add_parser("auto", help="clip new videos from channels.txt and upload them as private")
    asub = p.add_subparsers(dest="action", required=True)
    asub.add_parser("status", help="schedule, channels and the last run")
    asub.add_parser("menu", help="the same, as a simple menu")
    ap = asub.add_parser("run", help="do one complete run now")
    ap.add_argument("--background", action="store_true", help="no window, write to work/auto/auto.log")
    ap.add_argument("--links", action="store_true", help="only the pasted links, not the channels")
    ap = asub.add_parser("queue", help="add a video link to the queue without starting a run")
    ap.add_argument("item")
    ap.add_argument("--uploaded", action="store_true", help="the name of a video in work/uploads")
    ap = asub.add_parser("link", help="clip one or more video links now and upload them as private")
    ap.add_argument("url", nargs="+", help="video link, in quotes")
    for name in ("add", "remove"):
        ap = asub.add_parser(name, help=f"{name} a channel")
        ap.add_argument("channel", help="channel link or @name")
    ap = asub.add_parser("on", help="run automatically with Windows Task Scheduler")
    ap.add_argument("--every", type=int, default=12, metavar="HOURS")
    ap.add_argument("--at", default="09:00", metavar="HH:MM", help="time of the first run of the day")
    asub.add_parser("off", help="stop running automatically")
    asub.add_parser("vidiq", help="connect vidIQ with an API key (titles, tags, hashtags)")
    asub.add_parser("youtube", help="sign in to YouTube for the private uploads")

    p = sub.add_parser("cleanup", help="list downloaded videos that no clip uses any more")
    p.add_argument("--delete", action="store_true", help="delete them (default: only list)")

    p = sub.add_parser("voices", help="list edge-tts voices")
    p.add_argument("--filter", default="en-US")

    sub.add_parser("selftest", help="run the offline self-checks (no keys, no network)")

    p = sub.add_parser("clip", help="cut vertical shorts out of one long video")
    p.add_argument("--file", required=True, help="source video you own or may use")
    p.add_argument("--channel", default="", help="streamer name (optional metadata/credit)")
    p.add_argument("--source-url", default="", help="source page URL written into the description")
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
    p.add_argument("--hook", default="", help="force this hook text on every clip in this run")
    p.add_argument("--style", choices=["card", "reel", "plain"], default=None,
                   help="visual template: card (facecam card), reel (full-screen game), or plain")
    p.add_argument("--no-game-check", action="store_true",
                   help="skip the game-footage check for this run (same as moments.require_game=false)")
    p.add_argument("--lut", default="", help=".cube LUT path, or a name under assets/openshot/luts")
    p.add_argument("--template", default="", metavar="NAME",
                   help="saved look template from templates/ for this run only")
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
    p.add_argument("--style", choices=["card", "reel", "plain"], default=None,
                   help="change the visual template (reel = full-screen game)")
    p.add_argument("--lut", default=None, help="change or add a .cube LUT (name or path)")
    p.add_argument("--template", default="", metavar="NAME",
                   help="saved look template from templates/ for this rerender only "
                        "(explicit flags still win)")
    p.add_argument("--edit", default="", metavar="FILE",
                   help="a JSON edit from the app's clip editor: trim, layout, captions, "
                        "hook, frame, stickers and sounds")

    p = sub.add_parser("trim", help="trim a finished clip into a new file")
    p.add_argument("--file", required=True, help="clip in out/ (or any rendered mp4)")
    p.add_argument("--start", default="0", help="start time (HH:MM:SS, MM:SS or seconds; default 0)")
    p.add_argument("--end", default="", help="end time (default: end of the clip)")

    p = sub.add_parser("fetch", help="download one video, then optionally clip it")
    p.add_argument("--channel", default="",
                   help="optional; verifies the uploader. Omit it to take the channel from the video")
    p.add_argument("--url", required=True, help="the video link")
    p.add_argument("--clip", action="store_true", help="run the clip pipeline on the download; results go to out/")
    p.add_argument("--max-hours", type=float, default=None,
                   help="refuse anything longer than this (default: fetch.max_hours, 4)")
    p.add_argument("--start", default=None,
                   help="download only from this timecode (HH:MM:SS); needs --end")
    p.add_argument("--end", default=None,
                   help="download only up to this timecode (HH:MM:SS); needs --start")
    p.add_argument("--cookies-from-browser", default=None, metavar="NAME",
                   help="use a signed-in browser's cookies for this run "
                        "(firefox, chrome, edge or brave); overrides fetch.cookies_from_browser")
    p.add_argument("--no-live-chat", action="store_true",
                   help="don't download the chat replay of a finished live stream")

    p = sub.add_parser("template", help="save, list or show look templates")
    tsub = p.add_subparsers(dest="action", required=True)
    tsub.add_parser("list", help="print the saved template names")
    tp = tsub.add_parser("save", help="save the current look settings as a template")
    tp.add_argument("name", help="template name (letters, numbers, dash, underscore)")
    tp = tsub.add_parser("show", help="print one template's look settings")
    tp.add_argument("name", help="template name")

    p = sub.add_parser("monetize", help="list platforms that pay for short-form clips")
    p.add_argument("--filter", default="", help="filter by name, category or tag")

    p = sub.add_parser("livehunt", help="watch a live stream and clip its chat spikes")
    p.add_argument("--url", required=True, help="the live stream link")
    p.add_argument("--channel", default=None, help="channel name for metadata/credit")
    p.add_argument("--threshold", type=float, default=3.0,
                   help="spike = this many times the rolling average (default 3.0)")
    p.add_argument("--auto-clip", action="store_true",
                   help="skip the Y/N prompt and clip when the hunt ends")
    p.add_argument("--stop-after", type=int, default=0, metavar="N",
                   help="stop watching once N moments are found (default 0 = off)")
    p.add_argument("--top", type=int, default=0, metavar="N",
                   help="clip only the N strongest moments (default 0 = all)")
    p.add_argument("--cookies-from-browser", default=None, metavar="NAME",
                   help="use a signed-in browser's cookies for this run "
                        "(firefox, chrome, edge or brave); overrides fetch.cookies_from_browser")

    args = parser.parse_args(argv)

    # Resolve path flags immediately. ffmpeg later runs inside work/ (another
    # folder), so a relative --file/--bottom would point at the wrong place.
    for attr in ("file", "bottom", "config"):
        value = getattr(args, attr, None)
        if value:
            setattr(args, attr, str(Path(value).expanduser().resolve()))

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
        "trim": cmd_trim,
        "fetch": cmd_fetch,
        "cleanup": cmd_cleanup,
        "auto": cmd_auto,
        "livehunt": cmd_livehunt,
        "template": cmd_template,
        "monetize": cmd_monetize,
    }
    return handlers[args.command](cfg, args)


if __name__ == "__main__":
    raise SystemExit(main())
