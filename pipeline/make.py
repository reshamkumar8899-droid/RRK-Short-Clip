"""End-to-end orchestration for a single video."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from . import captions, render, script as scriptmod, state, tts, upload_guards, visuals
from .util import ffprobe_duration, log, slugify, warn

# Silence added to every scene so the picture does not cut on the last syllable.
# It is added to the voice clip as well, so video time == voice time exactly.
SCENE_TAIL = 0.08


def make(
    topic: str,
    cfg,
    do_upload: bool = False,
    privacy: str | None = None,
    keep_work: bool = False,
    force_upload: bool = False,
) -> dict:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    slug = f"{stamp}-{slugify(topic, 40)}"
    work = cfg.dir("paths.work", "work") / slug
    out_dir = cfg.dir("paths.out", "out")
    work.mkdir(parents=True, exist_ok=True)
    cache = cfg.dir("paths.assets", "assets") / "cache"

    log(f"topic: {topic}")
    data = scriptmod.build(topic, cfg)
    (work / "script.json").write_text(scriptmod.dumps(data), encoding="utf-8")
    source = data["source"] + (f": {data['model']}" if data.get("model") else "")
    log(f"script: {len(data['scenes'])} scenes, {data['words']} words ({source})")

    clips: list[Path] = []
    audios: list[Path] = []
    offsets: list[float] = []
    all_words: list[dict] = []
    offset = 0.0
    silent_scenes: list[int] = []

    for i, scene in enumerate(data["scenes"], start=1):
        audio = work / f"voice_{i:02d}.mp3"
        words, voice_duration, used_silence = tts.synth(scene["text"], cfg, audio)
        if used_silence:
            silent_scenes.append(i)

        # Pad the voice by the same tail the clip gets: the two timelines stay
        # identical, so captions cannot drift later with each scene.
        target = tts.pad_tail(audio, SCENE_TAIL)

        media = visuals.fetch(scene.get("visual") or topic, cfg, cache)
        if media is None:
            log(f"scene {i}: no b-roll for '{scene.get('visual')}' -> gradient")
            kind = "none"
            media_path = None
        else:
            kind = media["kind"]
            media_path = media["path"]

        clip = work / f"clip_{i:02d}.mp4"
        render.scene_clip(media_path, kind, target, clip, cfg)

        # The encoded clip is frame-quantised, so measure it and use that as the
        # scene slot for captions and for the voice placement as well.
        slot = ffprobe_duration(clip) or target

        for word in words:
            all_words.append(
                {
                    "word": word["word"],
                    "start": word["start"] + offset,
                    "end": word["end"] + offset,
                }
            )
        offsets.append(offset)
        offset += slot
        clips.append(clip)
        audios.append(audio)
        log(
            f"scene {i}/{len(data['scenes'])}: {voice_duration:.1f}s"
            f"+{SCENE_TAIL:.2f}s [{kind}] {scene['text'][:48]}..."
        )

    video = work / "video.mp4"
    voice = work / "voice.mp3"
    render.concat(clips, video, work, "clips.txt")
    render.assemble_voice(audios, offsets, offset, voice, work)
    log(f"assembled {offset:.1f}s of video + voice")

    # Watermark and effects are optional and off by default; both fail soft.
    from . import sfx as sfxmod
    from . import watermark as watermarkmod

    wm = watermarkmod.settings(cfg)
    wm_ass = (
        {"text": wm.text, "size": wm.size, "opacity": wm.opacity, "position": wm.position}
        if wm.enabled and wm.text
        else None
    )
    wm_image = None
    wm_placement = None
    if wm.enabled and wm.image:
        wm_placement = watermarkmod.spot_for(
            cfg,
            int(cfg("video.width", 1080)),
            int(cfg("video.height", 1920)),
            seam=None,
            hook_on=False,
            caption_on=True,
            credit_on=False,
        )
        wm_image = wm.image
    effects = sfxmod.choose(
        cfg,
        sfxmod.files(cfg) if sfxmod.enabled(cfg) else [],
        [(when, 1.0) for when in offsets[1:]],
        hook=False,
    )

    subs = captions.build_ass(all_words, work / "subs.ass", cfg, watermark=wm_ass, duration=offset)
    music = render.pick_music(cfg)
    log(f"music: {music.name if music else 'none'}")

    final = out_dir / f"{slug}.mp4"
    render.mux(
        video,
        voice,
        music,
        subs,
        final,
        work,
        cfg,
        offset,
        watermark_image=wm_image,
        watermark_placement=wm_placement,
        sfx_effects=effects,
    )
    log(f"rendered: {final}")

    meta = {
        "topic": topic,
        "title": data["title"],
        "description": data["description"],
        "tags": data["tags"],
        "file": str(final),
        "duration": round(offset, 2),
        "llm_model": data.get("model"),
        "scenes": data["scenes"],
        # Recorded so the shared publish guard can read them back from the sidecar.
        "script_source": data["source"],
        "silent_scenes": silent_scenes,
    }
    sidecar = out_dir / f"{slug}.json"
    sidecar.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")

    # Never publish a placeholder: offline scripts and silent voice tracks stay local.
    blockers = upload_guards.blockers_for(meta)

    video_id = None
    if do_upload and blockers and not force_upload:
        warn("upload skipped: " + "; ".join(blockers))
        warn(f"the video was kept locally: {final}")
        warn("rerun with --force-upload if you really want to publish it")
    elif do_upload:
        from publishers import get_publisher

        from . import upload as uploadmod

        try:
            # --force-upload overrides the placeholder guard, never the daily limit.
            ok, reason = get_publisher(cfg, "youtube").quota_ok()
            if not ok:
                raise RuntimeError(reason)
            chosen = privacy or cfg("upload.privacy", "private")
            video_id = uploadmod.upload(final, meta, cfg, chosen)
            meta["video_id"] = video_id
            meta["url"] = f"https://youtube.com/shorts/{video_id}"
            meta["privacy"] = chosen
            meta["uploaded_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            state.record_upload("youtube", video_id, meta["url"], chosen)
            sidecar.write_text(
                json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        except Exception as exc:  # noqa: BLE001 - never lose a finished render to an API error
            warn(f"upload failed: {exc}")
            warn(f"the video was kept locally: {final}")
            meta["upload_error"] = str(exc)

    state.record_video(
        {
            "topic": topic,
            "title": data["title"],
            "file": str(final),
            "duration": round(offset, 2),
            "video_id": video_id,
            "source": data["source"],
            "model": data.get("model"),
            "silent_scenes": silent_scenes,
        }
    )

    if not keep_work:
        shutil.rmtree(work, ignore_errors=True)
        log("work files cleaned up")

    return meta
