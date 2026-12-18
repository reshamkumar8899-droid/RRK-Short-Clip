"""Rerender an existing clip with different framing, without touching the LLM.

`clip` picks moments with Gemini and writes a sidecar. `rerender` takes that
sidecar, rebuilds the same window from the same source with a new layout or
split ratio, and writes a NEW file next to the original (`...-v2.mp4`).

Rules:

- the original file is never overwritten, only a new version is added;
- nothing network-shaped runs: no moment picking, no new hook, no metadata call.
  The cached transcript is reused, and the hook/credit/description are copied
  from the original sidecar.
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from . import captions, sources, state
from .util import log, warn

# A sidecar without these cannot be rerendered: guessing any of them would either
# crop the wrong person or re-upload someone else's video unattributed.
REQUIRED_FIELDS = {
    "source": "the source video path",
    "start": "where the clip starts in the source",
    "duration": "how long the clip is",
    "channel": "the streamer name",
    "layout": "crop / pad / split",
    "facecam": "the webcam box (may be empty for crop/pad)",
    "split_ratio": "the creator/game pane split",
    "hook": "the hook text",
    "credit": "the credit line",
}


class RerenderError(RuntimeError):
    """Something about the request or the sidecar makes a safe rerender impossible."""


def _known_videos(cfg, out_dir: Path) -> list[Path]:
    """Every clip in `out/`."""
    return [p for p in out_dir.glob("*.mp4") if p.is_file()]


def find_clip(cfg, out_dir: Path, clip_id: str) -> tuple[Path, Path]:
    """Resolve a clip id to (sidecar, video).

    `clip_id` is a file name stem, a unique prefix, or any unambiguous fragment.
    Ambiguous and missing ids are errors that list the candidates, because silently
    picking one of several clips is how the wrong video gets published.
    """
    wanted = str(clip_id or "").strip()
    if not wanted:
        raise RerenderError("no clip id given - pass a clip file name stem, e.g. run.py rerender 20261118-234802-demo-6min-clip1")
    for suffix in (".mp4", ".json"):
        if wanted.lower().endswith(suffix):
            wanted = wanted[: -len(suffix)]
            break

    videos = sorted(_known_videos(cfg, out_dir))
    if not videos:
        raise RerenderError(f"no clips found in {out_dir} - run `run.py clip` first")

    stems = [p.stem for p in videos]
    if wanted in stems:
        matches = [wanted]
    else:
        matches = [stem for stem in stems if wanted in stem]

    if not matches:
        available = "\n".join(f"  {stem}" for stem in stems[-12:])
        raise RerenderError(f"no clip matches '{clip_id}'. Available:\n{available}")
    if len(matches) > 1:
        listed = "\n".join(f"  {stem}" for stem in matches)
        raise RerenderError(
            f"'{clip_id}' is ambiguous - it matches {len(matches)} clips. "
            f"Use a longer prefix or the full stem:\n{listed}"
        )

    stem = matches[0]
    video = next(p for p in videos if p.stem == stem)
    sidecar = video.with_suffix(".json")
    if not sidecar.exists():
        raise RerenderError(
            f"{video.name} has no sidecar ({sidecar.name}), so there is nothing to rerender from. "
            "It was probably made before sidecars carried the rerender fields; run `run.py clip` again."
        )
    return sidecar, video


def load_sidecar(path: Path) -> dict:
    """Read a sidecar and refuse it when a rerender field is missing."""
    try:
        meta = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise RerenderError(f"could not read {path.name}: {exc}") from None
    if not isinstance(meta, dict):
        raise RerenderError(f"{path.name} is not a JSON object")

    missing = [name for name in REQUIRED_FIELDS if name not in meta]
    if missing:
        lines = "\n".join(f"  {name:12s} - {REQUIRED_FIELDS[name]}" for name in missing)
        raise RerenderError(
            f"{path.name} is missing {len(missing)} field(s) needed to rerender it:\n{lines}\n"
            "It was made before these were recorded, so it cannot be rebuilt safely. "
            "Run `run.py clip` again to produce a sidecar that can be rerendered."
        )
    return meta


def versioned_path(video: Path, cfg=None) -> Path:
    """`X.mp4` -> `X-v2.mp4`, then `-v3`, ... Never returns an existing path."""
    for number in range(2, 200):
        candidate = video.with_name(f"{video.stem}-v{number}{video.suffix}")
        if not candidate.exists() and not candidate.with_suffix(".json").exists():
            return candidate
    raise RerenderError("could not find a free version number for this clip")


def _changes(before: dict, after: dict) -> dict:
    """Only the fields that actually differ, so the sidecar says what was redone."""
    out = {}
    for key in ("layout", "style", "lut", "facecam", "split_ratio", "hook", "captions"):
        if before.get(key) != after.get(key):
            out[key] = {"from": before.get(key), "to": after.get(key)}
    return out


def rerender(
    cfg,
    clip_id: str,
    facecam: str | None = None,
    split_ratio: float | None = None,
    no_hook: bool = False,
    captions_on: bool | None = None,
    style: str | None = None,
    lut: str | None = None,
    template: str = "",
    edit: dict | None = None,
) -> dict:
    """Rebuild one clip with new framing. Returns the new sidecar dict.

    `template` names a saved look from `templates/`. Its settings are layered over
    config for this rerender only; explicit flags still win over the template.

    `edit` comes from the app's clip editor (see editor.clean): a new trim, layout,
    caption style, hook text, frame, stickers and sounds. It wins over everything.
    """
    from . import clip as clipmod
    from . import editor as editormod
    from . import templates as templatesmod

    out_dir = cfg.dir("paths.out", "out")
    sidecar, video = find_clip(cfg, out_dir, clip_id)
    meta = load_sidecar(sidecar)
    log(f"rerendering {video.name}")

    # A saved look is layered over config for this run only. Later, explicit
    # flags are applied after the template, so the flags always win.
    look: dict = {}
    if not template and meta.get("look_template") in templatesmod.list_names():
        template = meta["look_template"]
    if template:
        look = templatesmod.load_look(template)
        cfg = templatesmod.apply_look(cfg, look)
        log(f"look template: {template}")
    if edit:
        # Checked here too, so the command line can never pass a bad edit.
        raw_source = Path(str(meta["source"])).expanduser()
        if not raw_source.is_file():
            raise FileNotFoundError(f"the source video is gone: {raw_source}")
        edit = editormod.clean(edit, editormod.MAX_LENGTH, clipmod.probe(raw_source)["duration"])
        # The editor's choices are explicit, exactly like command-line flags.
        cfg = templatesmod.apply_look(cfg, editormod.look(edit))
        _, style, needs_box = editormod.LAYOUTS[edit["layout"]]
        facecam = edit["facecam"] if needs_box else ""
        split_ratio = edit["split_ratio"]
        captions_on = edit["captions"]
        no_hook = not edit["hook"]

    source = Path(str(meta["source"])).expanduser().resolve()
    if not source.exists():
        raise FileNotFoundError(
            f"the source video is gone: {source}\n"
            "The sidecar points at it, so it must stay where it is to rerender."
        )

    # Same metadata lookup as `clip`; unlisted channels get a default credit.
    allowed = sources.resolve(cfg, str(meta["channel"]))
    log(f"channel: {allowed.name}" + (f" ({allowed.campaign})" if allowed.campaign else ""))

    info = clipmod.probe(source)
    if info["duration"] <= 0:
        raise RerenderError(f"could not read the duration of {source}")

    start = float(meta["start"])
    length = float(meta["duration"])
    trimmed = False
    if edit:
        trimmed = abs(edit["start"] - start) > 0.01 or abs(edit["end"] - edit["start"] - length) > 0.01
        start, length = float(edit["start"]), round(float(edit["end"]) - float(edit["start"]), 3)
    if length <= 0:
        raise RerenderError(f"{sidecar.name} has a non-positive duration ({length})")
    if start < 0 or start + length > info["duration"] + 0.5:
        raise RerenderError(
            f"{sidecar.name} claims {start:.1f}s +{length:.1f}s, which is outside "
            f"{source.name} ({info['duration']:.1f}s)"
        )

    # ---- layout: sidecar, then the template, then the explicit flags
    layout = str(meta["layout"]) if not edit else editormod.LAYOUTS[edit["layout"]][0]
    style_mode = str(meta.get("style") or "plain").strip().lower()
    if style_mode not in clipmod.STYLES:
        warn(f"unknown layout style {style_mode!r} in the sidecar - using plain")
        style_mode = "plain"
    template_layout = look.get("layout")
    if isinstance(template_layout, dict) and template_layout.get("style"):
        candidate = str(template_layout["style"]).strip().lower()
        if candidate in clipmod.STYLES:
            style_mode = candidate
    if style is not None:
        # The flag always beats the template.
        style_mode = clipmod.style_settings(cfg, style)
    if style_mode == "reel":
        layout = "crop"
    lut_value = lut if lut is not None else str(meta.get("lut") or "")
    lut_path = None
    if lut_value:
        try:
            lut_path = clipmod.resolve_lut(cfg, lut_value)
        except FileNotFoundError:
            if lut is not None:
                raise
            warn("the recorded LUT is missing; rerendering without it")
    box_text = str(meta["facecam"] or "")
    if facecam is not None:
        box_text = str(facecam).strip()

    ratio = float(meta["split_ratio"])
    if style_mode == "card" and isinstance(template_layout, dict):
        # card reads layout.split_ratio, exactly as clip_video does.
        if template_layout.get("split_ratio") is not None:
            ratio = float(template_layout["split_ratio"])
    elif look.get("split_ratio") is not None:
        ratio = float(look["split_ratio"])
    if split_ratio is not None:
        ratio = float(split_ratio)
    if not 0.25 <= ratio <= 0.75:
        raise RerenderError("split_ratio must be between 0.25 and 0.75 (0.4 = 40% creator pane)")

    box: tuple[int, int, int, int] | None = None
    if box_text:
        box = clipmod.parse_facecam(box_text, info["width"], info["height"])
        if box is None:
            raise RerenderError(
                f"facecam box '{box_text}' is not usable for a "
                f"{info['width']}x{info['height']} source - it must be x:y:w:h inside the frame"
            )
        # Saved and manually picked rectangles already use source-pixel coordinates.

    if facecam == "" and layout == "split":
        layout = "crop"
    if layout == "split" and box is None:
        raise RerenderError(
            f"{sidecar.name} says layout=split but records no facecam box. "
            "Pass --facecam x:y:w:h, or rerender with a layout that needs no box."
        )
    if layout != "split" and box is not None and style_mode != "reel" and (facecam is not None or style_mode == "card"):
        # A box only means something for a split, so honour it by switching. This
        # also covers a saved box: re-cutting a reel clip to card should split.
        log(f"layout: {layout} -> split (a facecam box is available)")
        layout = "split"

    # ---- captions and hook: sidecar, then the template, then the flags
    do_captions = bool(meta["captions"])
    template_captions = look.get("captions")
    if isinstance(template_captions, dict) and "enabled" in template_captions:
        do_captions = bool(template_captions["enabled"])
    if captions_on is not None:
        do_captions = bool(captions_on)

    hook_on = bool(meta.get("hook") or "")
    template_hook = look.get("hook")
    if isinstance(template_hook, dict) and "enabled" in template_hook:
        hook_on = bool(template_hook["enabled"])
    if no_hook:
        hook_on = False
    hook = str(meta["hook"] or "") if hook_on else ""
    if edit and edit["hook"] and edit.get("hook_text"):
        hook = edit["hook_text"]
    credit_text = str(meta["credit"] or allowed.credit or "").strip()
    bottom_text = str(meta.get("bottom") or "")
    bottom_path = Path(bottom_text).expanduser().resolve() if bottom_text else None
    if bottom_path and not bottom_path.exists():
        warn(f"the recorded --bottom video is gone ({bottom_path}); rendering without it")
        bottom_path = None
    if bottom_path and layout != "split":
        warn("the recorded --bottom pane needs layout=split; rendering without it")
        bottom_path = None

    # ---- transcript: cached only. No transcription, no moments, no Gemini.
    cache_dir = cfg.dir("paths.work", "work") / "cache"
    cache_path = clipmod.transcript_cache_path(source, cache_dir, cfg)
    keep_words = bool(meta.get("caption_words")) and not trimmed
    transcript = None if keep_words else clipmod.load_transcript(cache_path)
    if trimmed and transcript is None and meta.get("caption_words"):
        # No full transcript: move the old words along, losing any outside the old cut.
        shift = start - float(meta["start"])
        meta = {**meta, "caption_words": [
            {**word, "start": round(word["start"] - shift, 3), "end": round(word["end"] - shift, 3)}
            for word in meta["caption_words"] if 0 <= word["start"] - shift and word["end"] - shift <= length]}
        keep_words = True
    if transcript is None and not keep_words:
        warn(
            f"no cached transcript at {cache_path.name}, so captions cannot be rebuilt "
            "(run `run.py clip` once on this source to create the cache). "
            "The hook and credit are still burned in."
        )
        transcript = []

    words = (meta.get("caption_words") if keep_words else None) or (
        clipmod.slice_words(transcript, start, length) if transcript else [])

    w = int(cfg("video.width", 1080))
    h = int(cfg("video.height", 1920))
    fps = int(cfg("video.fps", 30))
    style = style_mode
    card = (
        clipmod.card_settings(cfg, w, h, ratio)
        if style == "card" and layout == "split"
        else None
    )
    chain = clipmod.layout_filter(
        layout, w, h, fps, box, ratio, 1 if bottom_path else None, style=style, card=card
    )
    seam = float(clipmod.split_heights(h, ratio)[0]) if layout == "split" else None

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    work = cfg.dir("paths.work", "work") / f"{stamp}-rerender-{video.stem[:40]}"
    work.mkdir(parents=True, exist_ok=True)

    # The watermark and effects are rebuilt from config, so a rerender matches a
    # fresh clip instead of quietly dropping them.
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
            w,
            h,
            seam=seam,
            hook_on=bool(hook),
            caption_on=do_captions,
            credit_on=bool(credit_text),
        )
        wm_image = wm.image
    effects = sfxmod.choose(
        cfg,
        sfxmod.files(cfg) if sfxmod.enabled(cfg) else [],
        [],
        hook=bool(hook),
    )
    frame_path = None
    sticker_boxes: list[dict] = []
    if edit:
        assets = cfg.dir("paths.editor", "work/editor")
        effects = effects + editormod.sound_effects(edit, assets / "sounds")
        frame_path = editormod.frame_file(edit["frame"], edit["frame_color"], assets / "frames",
                                          custom=assets / "custom-frame.png")
        sticker_boxes = editormod.sticker_overlays(edit)

    subs = None
    card_top = None
    if card is not None and layout == "split":
        # The sharp card is centred in the top pane; the hook uses the blurred
        # strip above it when it fits, and sits inside the card's top otherwise.
        card_top = float((card["cam_h"] - card["card_h"]) // 2)
    if words or hook or credit_text or wm_ass:
        subs = captions.build_ass(
            words if do_captions else [],
            work / "subs.ass",
            cfg,
            seam,
            hook=hook,
            credit=credit_text,
            duration=length,
            watermark=wm_ass,
            card_top=card_top,
        )

    out = versioned_path(video, cfg)
    clipmod.render_clip(
        source=source,
        out=out,
        start=start,
        length=length,
        chain=chain,
        cwd=work,
        subs=subs,
        bottom=bottom_path,
        has_audio=info["has_audio"],
        watermark_image=wm_image,
        watermark_placement=wm_placement,
        sfx_effects=effects,
        cfg=cfg,
        lut=lut_path,
        frame_image=frame_path,
        stickers=sticker_boxes,
    )

    after = {
        "layout": layout,
        "facecam": f"{box[0]}:{box[1]}:{box[2]}:{box[3]}" if box else "",
        "split_ratio": ratio,
        "hook": hook,
        "captions": do_captions,
        "style": style,
        "lut": str(lut_path) if lut_path else "",
    }
    new_meta = state.without_upload(meta)
    new_meta.update(after)
    new_meta.update(
        {
            "file": str(out),
            "version": int(meta.get("version") or 1) + 1,
            "rerendered_from": str(video),
            "look_template": template,
            "caption_words": words,
            "rerendered_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "changes": _changes(meta, after),
            # The description is copied, not regenerated: rerender never calls the LLM.
            "metadata_reused": True,
        }
    )
    if edit:
        new_meta.update({"start": round(start, 2), "duration": round(length, 2), "edit": edit})
    out.with_suffix(".json").write_text(
        json.dumps(new_meta, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    log(f"rerendered -> {out.name}")
    new_meta["file"] = str(out)

    shutil.rmtree(work, ignore_errors=True)
    return new_meta
