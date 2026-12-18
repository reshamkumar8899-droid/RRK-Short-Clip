"""Clip mode: long video in, vertical Shorts out.

Finds loud/active moments in a source file, cuts them to 20-60s, reframes to
1080x1920 (crop, blurred pad, or split-screen with a webcam box), adds captions
from the actual speech when faster-whisper is installed, and writes the same
.json sidecar the rest of the pipeline already understands.

Only local files. Downloading and reposting someone else's stream is your
responsibility; this module no longer checks an allow-list.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from . import captions, llm, sources
from . import vidiq
from .translit import apply_script
from .util import ffmpeg, ffprobe_duration, log, slugify, warn

DEFAULT_TARGET = 30.0
LAYOUTS = ("crop", "pad", "split")
STYLES = ("card", "reel", "plain")


# --------------------------------------------------------------------- clip window


def fit_window(start: float, target: float, duration: float, min_len: float, max_len: float) -> tuple[float, float]:
    """A (start, length) pair that always obeys 20-60s and stays inside the file."""
    if duration < min_len:
        raise ValueError(
            f"the source is {duration:.1f}s long but the minimum clip is {min_len:.0f}s - "
            "there is nothing long enough to cut; use a longer video or lower --min-len"
        )
    length = min(max(min_len, min(target, max_len)), duration)
    latest = max(0.0, duration - length)
    start = max(0.0, min(float(start), latest))
    return round(start, 3), round(length, 3)


# --------------------------------------------------------------------------- probe


def probe(path: Path) -> dict:
    """Width, height, duration and whether the file has audio."""
    p = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if p.returncode != 0:
        raise RuntimeError(f"ffprobe failed on {path}: {(p.stderr or '')[-400:]}")
    data = json.loads(p.stdout or "{}")
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    has_audio = any(s.get("codec_type") == "audio" for s in data.get("streams", []))
    duration = float(data.get("format", {}).get("duration") or 0.0)
    return {
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "duration": duration or ffprobe_duration(path),
        "has_audio": has_audio,
    }


# ------------------------------------------------------------------- loudness scan


def loudness_series(path: Path, step: float = 0.5) -> list[tuple[float, float]]:
    """(time, RMS dBFS) every `step` seconds. Empty list when there is no audio."""
    samples = max(400, int(8000 * step))
    p = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostats",
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-af",
            f"aresample=8000,asetnsamples=n={samples},"
            "astats=metadata=1:reset=1,"
            "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if p.returncode != 0:
        return []

    series: list[tuple[float, float]] = []
    when = 0.0
    for line in (p.stdout or "").splitlines():
        line = line.strip()
        if "pts_time:" in line:
            try:
                when = float(line.rsplit("pts_time:", 1)[1].split()[0])
            except (ValueError, IndexError):
                pass
        elif "RMS_level=" in line:
            raw = line.rsplit("RMS_level=", 1)[1].strip()
            try:
                value = float(raw)
            except ValueError:
                continue
            if value != value or value < -90:  # NaN or pure silence
                value = -90.0
            series.append((when, value))
    return series


def _window_scores(series: list[tuple[float, float]], window: float) -> list[float]:
    values = [v for _, v in series]
    n = len(values)
    if not n:
        return []
    step = series[1][0] - series[0][0] if n > 1 else 0.5
    step = step if step > 0 else 0.5
    span = max(1, int(round(window / step)))
    cum = [0.0]
    for v in values:
        cum.append(cum[-1] + v)
    scores: list[float] = []
    for i in range(n):
        lo = max(0, i - span // 2)
        hi = min(n, lo + span)
        lo = max(0, hi - span)
        scores.append((cum[hi] - cum[lo]) / max(1, hi - lo))
    return scores


def pick_starts(
    series: list[tuple[float, float]],
    duration: float,
    count: int,
    min_len: float,
    max_len: float,
) -> list[float]:
    """Start times for `count` clips, loudest first, never overlapping."""
    target = min(max(DEFAULT_TARGET, min_len), max_len)
    target = min(target, max(1.0, duration))
    if duration <= 0 or count <= 0:
        return []

    starts: list[float] = []
    if series:
        window = max(6.0, target / 2)
        scores = _window_scores(series, window)
        step = series[1][0] - series[0][0] if len(series) > 1 else 0.5
        step = step if step > 0 else 0.5
        order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
        for index in order:
            start = index * step - target / 2
            start = max(0.0, min(start, max(0.0, duration - target)))
            if any(abs(start - other) < target * 0.9 for other in starts):
                continue
            starts.append(start)
            if len(starts) >= count:
                break

    # Not enough distinct peaks (quiet video, no audio): spread the rest evenly.
    while len(starts) < count:
        slot = len(starts)
        start = max(0.0, min(slot * target + target * 0.5, duration - target))
        if any(abs(start - other) < 1.0 for other in starts):
            start = max(0.0, min(duration - target, start + target))
        if any(abs(start - other) < 1.0 for other in starts):
            break
        starts.append(start)

    return sorted(round(s, 2) for s in starts)


# ------------------------------------------------------------------------ layouts


def parse_facecam(box: str, width: int, height: int) -> tuple[int, int, int, int] | None:
    """'x:y:w:h' in source pixels, clamped to the frame."""
    if not box:
        return None
    parts = [p.strip() for p in str(box).replace(",", ":").split(":")]
    if len(parts) != 4:
        raise ValueError("--facecam must look like x:y:w:h, e.g. 40:900:400:400")
    try:
        x, y, w, h = (int(float(p)) for p in parts)
    except ValueError:
        raise ValueError("--facecam values must be numbers: x:y:w:h") from None
    if w <= 0 or h <= 0:
        raise ValueError("--facecam width and height must be positive")
    # Clamp the box *size* first, then its position, so a slightly wrong box
    # becomes a smaller usable one instead of a 1-pixel strip.
    w = min(w, width)
    h = min(h, height)
    x = max(0, min(x, width - w))
    y = max(0, min(y, height - h))
    return x, y, w, h


def expand_box(
    box: tuple[int, int, int, int], width: int, height: int, margin: float = 0.10
) -> tuple[int, int, int, int]:
    """Grow the webcam box a little so the top of a head is never clipped."""
    x, y, w, h = box
    dx, dy = int(round(w * margin)), int(round(h * margin))
    x0, y0 = max(0, x - dx), max(0, y - dy)
    x1, y1 = min(width, x + w + dx), min(height, y + h + dy)
    return x0, y0, max(1, x1 - x0), max(1, y1 - y0)


def split_heights(h: int, ratio: float) -> tuple[int, int]:
    """Top (creator) and bottom (game) pane heights, both even for libx264."""
    ratio = min(0.75, max(0.25, float(ratio)))
    cam_h = int(round(h * ratio))
    cam_h -= cam_h % 2
    main_h = h - cam_h
    main_h -= main_h % 2
    return cam_h, main_h


def style_settings(cfg, override: str | None = None) -> str:
    """'card' (the reference-reel look) or 'plain' (the previous split)."""
    style = str(
        override if override is not None else cfg("layout.style", "card")
    ).strip().lower()
    if style not in STYLES:
        raise ValueError(f"layout.style must be one of: {', '.join(STYLES)}")
    return style


def resolve_lut(cfg, value: str = "") -> Path | None:
    """A .cube path, or a name looked up under assets/openshot/luts."""
    text = str(value or cfg("video.lut", "") or "").strip()
    if not text:
        return None
    requested = Path(text).expanduser()
    luts_dir = cfg.file("paths.assets", "assets") / "openshot" / "luts"
    candidates: list[Path] = []
    if requested.is_absolute():
        candidates.append(requested)
    else:
        candidates.append(Path.cwd() / requested)
        candidates.append(cfg.file("paths.assets", "assets") / requested)
        candidates.append(luts_dir / requested)
        if requested.suffix == "":
            candidates.append(luts_dir / f"{requested.name}.cube")
    name = requested.name if requested.suffix else f"{requested.name}.cube"
    if luts_dir.exists():
        candidates.extend(sorted(luts_dir.rglob(name)))
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise FileNotFoundError(
        f"no such LUT: {text} - pass a .cube path or a name under assets/openshot/luts"
    )


def card_settings(cfg, w: int, h: int, ratio: float) -> dict:
    """Sizes for the card layout: panes, card height/width cap, radius and blur."""
    cam_h, main_h = split_heights(h, ratio)
    height_ratio = min(1.0, max(0.10, float(cfg("layout.card_height", 0.82))))
    width_ratio = min(1.0, max(0.10, float(cfg("layout.card_max_width", 0.75))))
    card_h = int(round(cam_h * height_ratio))
    card_h = max(2, card_h - card_h % 2)
    max_w = int(round(w * width_ratio))
    max_w = max(2, max_w - max_w % 2)
    return {
        "cam_h": cam_h,
        "main_h": main_h,
        "card_h": card_h,
        "max_w": max_w,
        "radius": max(0, int(cfg("layout.card_radius", 14))),
        "blur": max(0, int(cfg("layout.blur", 30))),
    }


def _rounded_mask(radius: int) -> str:
    """geq alpha expression for a rounded rectangle (W/H are the card size)."""
    r = max(1, int(radius))
    corner = r * r
    return (
        "if("
        f"lt(X,{r})*lt(Y,{r})*lte(pow(X-{r},2)+pow(Y-{r},2),{corner})+"
        f"gt(X,W-{r})*lt(Y,{r})*lte(pow(X-(W-{r}),2)+pow(Y-{r},2),{corner})+"
        f"lt(X,{r})*gt(Y,H-{r})*lte(pow(X-{r},2)+pow(Y-(H-{r}),2),{corner})+"
        f"gt(X,W-{r})*gt(Y,H-{r})*lte(pow(X-(W-{r}),2)+pow(Y-(H-{r}),2),{corner})+"
        f"gte(X,{r})*lte(X,W-{r})+gte(Y,{r})*lte(Y,H-{r}),255,0)"
    )


def layout_filter(
    layout: str,
    w: int,
    h: int,
    fps: int,
    facecam: tuple[int, int, int, int] | None,
    ratio: float = 0.45,
    bottom_input: int | None = None,
    style: str = "plain",
    card: dict | None = None,
) -> str:
    """Filter chain that turns any source frame into a 1080x1920 stream labelled [vout].

    `bottom_input` replaces the gameplay pane with another input (a looping b-roll
    file) for talking-only videos. Its audio is never mapped, so the clip keeps the
    original voice. `style="card"` puts the sharp facecam on a blurred pane with
    rounded corners and a soft shadow.
    """
    if layout == "split":
        if not facecam:
            raise ValueError(
                "--layout split needs a facecam box: pass --facecam x:y:w:h or add "
                'facecam to allowed_sources[<channel>] in config.json'
            )
        x, y, cw, ch = facecam
        cam_h, main_h = split_heights(h, ratio)
        if style == "card":
            opts = card or {}
            card_h = int(opts.get("card_h") or int(round(cam_h * 0.82)))
            card_h = max(2, card_h - card_h % 2)
            max_w = int(opts.get("max_w") or int(round(w * 0.75)))
            max_w = max(2, max_w - max_w % 2)
            radius = max(1, int(opts.get("radius", 14)))
            blur = max(0, int(opts.get("blur", 30)))
            mask = _rounded_mask(radius)
            if bottom_input is None:
                head = "[0:v]split=2[main][cam];[cam]split=2[cambg][camcard];"
                main_src = "[main]"
            else:
                head = "[0:v]split=2[cambg][camcard];"
                main_src = f"[{bottom_input}:v]"
            return (
                f"{head}"
                f"[cambg]crop={cw}:{ch}:{x}:{y},"
                f"scale={w}:{cam_h}:force_original_aspect_ratio=increase,"
                f"crop={w}:{cam_h},boxblur={blur}:2,eq=brightness=-0.12:saturation=0.9[topbg];"
                f"[camcard]crop={cw}:{ch}:{x}:{y},"
                f"scale=w='trunc(min({max_w},{card_h}*iw/ih)/2)*2':h=-2,"
                f"setsar=1,format=rgba,"
                f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='{mask}'[card];"
                f"[card]split=2[card0][shadow0];"
                f"[shadow0]lutrgb=r=0:g=0:b=0,"
                f"boxblur=8:2:8:2:8:2,colorchannelmixer=aa=0.45[shadow];"
                f"[topbg][shadow]overlay=(W-w)/2:(H-h)/2+6[topsh];"
                f"[topsh][card0]overlay=(W-w)/2:(H-h)/2[top];"
                f"{main_src}scale={w}:{main_h}:force_original_aspect_ratio=increase,"
                f"crop={w}:{main_h},setsar=1,fps={fps}[game];"
                f"[top][game]vstack=inputs=2,setsar=1,fps={fps}[vout]"
            )
        if bottom_input is None:
            head, cam_src, main_src = "[0:v]split=2[main][cam];", "[cam]", "[main]"
        else:
            head, cam_src, main_src = "", "[0:v]", f"[{bottom_input}:v]"
        return (
            f"{head}"
            f"{cam_src}crop={cw}:{ch}:{x}:{y},"
            f"scale={w}:{cam_h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{cam_h}[cams];"
            f"{main_src}scale={w}:{main_h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{main_h},setsar=1,fps={fps}[ms];"
            f"[cams][ms]vstack=inputs=2,setsar=1,fps={fps}[vout]"
        )
    if layout == "pad":
        return (
            f"[0:v]split=2[bg][fg];"
            f"[bg]scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},boxblur=24:2[bgb];"
            f"[fg]scale={w}:-2[fgs];"
            f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2,setsar=1,fps={fps}[vout]"
        )
    if layout == "crop" and style == "reel" and facecam:
        # Reel keeps the game full-screen, but a face is never cropped away: the
        # webcam becomes a rounded bubble in the top-right corner. This is the
        # punch-in look from the reference editor without giving up the game.
        x, y, cw, ch = facecam
        bubble_h = int(round(h * 0.26))
        bubble_h = max(2, bubble_h - bubble_h % 2)
        max_w = int(round(w * 0.55))
        max_w = max(2, max_w - max_w % 2)
        radius = 24
        margin = max(20, int(round(w * 0.04)))
        mask = _rounded_mask(radius)
        return (
            f"[0:v]split=2[main][cam];"
            f"[main]scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},setsar=1,fps={fps}[bg];"
            f"[cam]crop={cw}:{ch}:{x}:{y},"
            f"scale=w='trunc(min({max_w},{bubble_h}*iw/ih)/2)*2':h=-2,"
            f"setsar=1,format=rgba,"
            f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='{mask}'[card];"
            f"[bg][card]overlay=W-w-{margin}:{margin}:format=auto,"
            f"format=yuv420p,setsar=1,fps={fps}[vout]"
        )
    return (
        f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,"
        f"crop={w}:{h},setsar=1,fps={fps}[vout]"
    )


# --------------------------------------------------------------- facecam detection


def _gray_frames(path: Path, width: int, height: int, count: int = 6, target_width: int = 320):
    """Evenly spaced small grayscale frames, or None when numpy is unavailable."""
    try:
        import numpy as np
    except ImportError:
        return None
    if width <= 0 or height <= 0:
        return None
    tw = max(16, min(target_width, width))
    th = int(round(height * tw / width))
    th = max(2, th - th % 2)
    duration = ffprobe_duration(path)
    if duration <= 0:
        return None
    frames = []
    for i in range(count):
        t = duration * (i + 0.5) / count
        p = subprocess.run(
            [
                "ffmpeg", "-v", "error",
                "-ss", f"{t:.2f}",
                "-i", str(path),
                "-frames:v", "1",
                "-vf", f"scale={tw}:{th},format=gray",
                "-f", "rawvideo", "-pix_fmt", "gray", "-",
            ],
            capture_output=True,
        )
        if p.returncode != 0:
            continue
        buf = np.frombuffer(p.stdout, dtype=np.uint8)
        if buf.size != tw * th:
            continue
        frames.append(buf.reshape(th, tw).astype(np.float32))
    return frames or None


def _edges(frame):
    """Cheap gradient magnitude; no OpenCV needed."""
    import numpy as np

    gx = np.abs(np.diff(frame, axis=1, prepend=frame[:, :1]))
    gy = np.abs(np.diff(frame, axis=0, prepend=frame[:1, :]))
    return gx + gy


def persistent_edges(frames):
    """Edges that exist in *every* sampled frame - an overlay border, not moving game."""
    import numpy as np

    return np.stack([_edges(f) for f in frames]).min(axis=0)


# Auto-detect acceptance bar. Deliberately conservative: a wrong box crops the
# face out of the clip, while refusing costs one --facecam flag.
MIN_SCORE = 2.0  # border vs the frame's typical edge
MIN_PEAK = 1.5  # border vs the pixels immediately either side of it
MIN_MARGIN = 1.2  # best corner vs the runner-up corner


def accept_candidate(score: float, peak: float, runner_up: float) -> bool:
    """Strong border, crisp line, clear winner - or no guess at all."""
    return (
        score >= MIN_SCORE
        and peak >= MIN_PEAK
        and score >= MIN_MARGIN * max(0.0, runner_up)
    )


def _slice(arr, axis: int, fixed: int, lo: int, hi: int, shift: int = 0):
    """One row/column of `arr`, or zeros when the offset leaves the frame."""
    import numpy as np

    at = fixed + shift
    limit = arr.shape[axis]
    if at < 0 or at >= limit:
        return np.zeros(1, dtype=np.float32)
    return arr[lo:hi, at] if axis == 1 else arr[at, lo:hi]


def score_facecam(persistent) -> dict:
    """Best corner rectangle whose two inner edges persist across every frame.

    Two signals per candidate:
      score - how much stronger the border is than the frame's typical edge
      peak  - how much stronger the border is than the pixels either side of it.
              A real overlay is a crisp line; a busy scene has edges everywhere.
    """
    h, w = persistent.shape
    baseline = float(persistent.mean()) + 1e-6
    per_corner: dict[str, dict] = {}

    for corner in ("tl", "tr", "bl", "br"):
        for wf in (0.20, 0.25, 0.30, 0.35, 0.40):
            bw = int(round(w * wf))
            for aspect in (0.75, 1.0, 1.33):
                bh = int(round(bw / aspect))
                if bw < 8 or bh < 8 or bh > h * 0.75 or bw > w * 0.6:
                    continue
                x0 = 0 if corner[1] == "l" else w - bw
                y0 = 0 if corner[0] == "t" else h - bh
                inner_x = x0 + bw - 1 if corner[1] == "l" else x0
                inner_y = y0 + bh - 1 if corner[0] == "t" else y0

                # inward is +1 when the box sits on the left/top edge
                dx = 3 if corner[1] == "l" else -3
                dy = 3 if corner[0] == "t" else -3

                vertical = float(_slice(persistent, 1, inner_x, y0, y0 + bh).mean())
                horizontal = float(_slice(persistent, 0, inner_y, x0, x0 + bw).mean())

                v_side = max(
                    float(_slice(persistent, 1, inner_x, y0, y0 + bh, dx).mean()),
                    float(_slice(persistent, 1, inner_x, y0, y0 + bh, -dx).mean()),
                )
                h_side = max(
                    float(_slice(persistent, 0, inner_y, x0, x0 + bw, dy).mean()),
                    float(_slice(persistent, 0, inner_y, x0, x0 + bw, -dy).mean()),
                )

                peak = min(vertical / (v_side + 1e-6), horizontal / (h_side + 1e-6))
                score = ((vertical + horizontal) / 2) / baseline
                if corner not in per_corner or score > per_corner[corner]["score"]:
                    per_corner[corner] = {
                        "corner": corner,
                        "score": score,
                        "peak": peak,
                        "box": (x0, y0, bw, bh),
                    }

    if not per_corner:
        return {"corner": "", "score": 0.0, "peak": 0.0, "box": None, "runner_up": 0.0}
    ranked = sorted(per_corner.values(), key=lambda item: item["score"], reverse=True)
    best = dict(ranked[0])
    best["runner_up"] = ranked[1]["score"] if len(ranked) > 1 else 0.0
    # Keep every corner, so a stream whose facecam is bottom-left is one click
    # away even when a busier top-left overlay wins the automatic cut.
    best["candidates"] = ranked
    return best


def _draw_preview(source: Path, preview: Path, box: tuple[int, int, int, int] | None, accepted: bool) -> None:
    """One frame with the rectangle drawn on it, so a guess is never invisible."""
    preview.parent.mkdir(parents=True, exist_ok=True)
    chain = []
    if box:
        x, y, bw, bh = box
        colour = "lime" if accepted else "red"
        chain.append(f"drawbox=x={x}:y={y}:w={bw}:h={bh}:color={colour}@0.95:t=6")
    chain.append("scale=540:-2")
    try:
        ffmpeg(
            [
                "-ss", "0.5",
                "-i", str(source),
                "-frames:v", "1",
                "-vf", ",".join(chain),
                str(preview),
            ]
        )
    except Exception:  # noqa: BLE001 - a missing preview must not stop the render
        pass


def detect_facecam(source: Path, width: int, height: int, preview: Path, margin: float = 0.10) -> dict:
    """Best-effort corner webcam box. Always writes `preview` so the guess is checkable."""
    result = {
        "box": None,
        "score": 0.0,
        "peak": 0.0,
        "accepted": False,
        "corner": "",
        "preview": preview,
        "reason": "",
    }
    frames = _gray_frames(source, width, height)
    if not frames:
        result["reason"] = "needs numpy (it ships with faster-whisper)"
        _draw_preview(source, preview, None, False)
        return result

    best = score_facecam(persistent_edges(frames))
    small = best.get("box")
    score = float(best.get("score") or 0.0)
    peak = float(best.get("peak") or 0.0)
    runner_up = float(best.get("runner_up") or 0.0)
    accepted = bool(small and accept_candidate(score, peak, runner_up))

    scale_x = width / max(1, frames[0].shape[1])
    scale_y = height / max(1, frames[0].shape[0])

    def scaled(item: dict) -> dict:
        sx, sy, sw, sh = item["box"]
        scaled_box = (
            int(round(sx * scale_x)),
            int(round(sy * scale_y)),
            int(round(sw * scale_x)),
            int(round(sh * scale_y)),
        )
        scaled_box = expand_box(scaled_box, width, height, margin)
        return {
            "corner": item.get("corner", ""),
            "score": float(item.get("score") or 0.0),
            "peak": float(item.get("peak") or 0.0),
            "box": scaled_box,
        }

    candidates = [scaled(item) for item in best.get("candidates", [])]
    box = candidates[0]["box"] if candidates else None
    if small and candidates:
        box = next(
            (c["box"] for c in candidates if c["corner"] == best.get("corner")),
            box,
        )
    else:
        box = None

    result.update(
        {
            "box": box if accepted else None,
            "candidate": box,
            "candidates": candidates,
            "score": score,
            "peak": peak,
            "accepted": accepted,
            "corner": best.get("corner", ""),
        }
    )
    _draw_preview(source, preview, box, accepted)
    return result


# ---------------------------------------------------------------------- captions


def _read_wav(path: Path):
    """Mono float32 samples from the 16 kHz PCM wav we just extracted.

    faster-whisper decodes files through PyAV, and its `metadata_errors=` kwarg
    is not accepted by every PyAV release (19.0.2 rejects it). Reading our own
    wav with the stdlib keeps captions working regardless of the PyAV version.
    """
    try:
        import wave

        import numpy as np
    except ImportError:
        return None
    try:
        with wave.open(str(path), "rb") as handle:
            if handle.getnchannels() != 1 or handle.getsampwidth() != 2:
                return None
            frames = handle.readframes(handle.getnframes())
        data = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
        return data if data.size else None
    except Exception:  # noqa: BLE001 - fall back to letting whisper open the path
        return None


WHISPER_MODEL = "base"
PROBE_WAV = Path(__file__).resolve().parent / "data" / "probe-16k.wav"

# Whisper must transcribe, never translate: the clip has to carry the words the
# streamer actually said. "auto" lets it detect the spoken language itself.
LANGUAGES = ("auto", "hi", "ur", "en")
# The caption pass gets a bigger model than the moment-finding pass: captions
# are read on screen, while moments only need the gist.
CLIP_MODEL_DEFAULT = "small"
CLIP_MODELS = ("base", "small", "medium")
DEFAULT_INITIAL_PROMPT = (
    "Yeh ek Hinglish stream hai jisme Hindi, Urdu aur English mix bolte hain."
)


def clip_model(cfg) -> str:
    """The per-clip caption model, validated against the accepted sizes."""
    name = str(
        cfg("transcribe.clip_model", CLIP_MODEL_DEFAULT) or CLIP_MODEL_DEFAULT
    ).strip().lower()
    if name not in CLIP_MODELS:
        raise ValueError(
            f"transcribe.clip_model must be one of: {', '.join(CLIP_MODELS)} "
            f"(got {name!r})"
        )
    return name


def transcribe_settings(cfg) -> tuple[str | None, str, str]:
    """(language, initial_prompt, script) for this run: validated once, used by
    both the Whisper call and the transcript cache key."""
    language = str(cfg("transcribe.language", "auto") or "auto").strip().lower()
    if language not in LANGUAGES:
        raise ValueError(
            f"transcribe.language must be one of: {', '.join(LANGUAGES)} (got {language!r})"
        )
    prompt = str(
        cfg("transcribe.initial_prompt", DEFAULT_INITIAL_PROMPT) or ""
    ).strip()
    return (None if language == "auto" else language), prompt, captions.script_mode(cfg)


_MODELS: dict[str, object] = {}


def _whisper(local_files_only: bool = False, model_name: str | None = None):
    """Load (and cache) a whisper model by name. `local_files_only` blocks downloads."""
    name = model_name or WHISPER_MODEL
    if name not in _MODELS:
        from faster_whisper import WhisperModel

        _MODELS[name] = WhisperModel(
            name,
            device="cpu",
            compute_type="int8",
            local_files_only=local_files_only,
        )
    return _MODELS[name]


def model_cached() -> bool:
    """True when the whisper model is already on disk (so doctor need not download)."""
    root = Path.home() / ".cache" / "huggingface" / "hub"
    if not root.exists():
        return False
    return any(root.glob(f"models--*faster-whisper-{WHISPER_MODEL}*"))


def transcribe(
    media: Path, local_files_only: bool = False, cfg=None, clip_pass: bool = False
) -> list[dict] | None:
    """Word timings from speech, or None when faster-whisper is not installed.

    Always task="transcribe" (never translate), in the language config names,
    with an initial prompt that asks Whisper to write the spoken mix as it is.
    Words are romanised when captions.script says so.

    `clip_pass` is the pass that makes the on-screen captions: it uses
    transcribe.clip_model, beam_size=5 and no previous-text conditioning for
    better per-word timings. The full-video pass keeps the base model.
    """
    if cfg is None:
        language, initial_prompt, script = None, "", "original"
        model_name = CLIP_MODEL_DEFAULT if clip_pass else WHISPER_MODEL
    else:
        language, initial_prompt, script = transcribe_settings(cfg)
        model_name = clip_model(cfg) if clip_pass else WHISPER_MODEL
    try:
        model = _whisper(local_files_only=local_files_only, model_name=model_name)
    except ImportError:
        return None
    samples = _read_wav(media)
    segments, _ = model.transcribe(
        samples if samples is not None else str(media),
        task="transcribe",
        language=language,
        initial_prompt=initial_prompt or None,
        word_timestamps=True,
        vad_filter=True,
        beam_size=5 if clip_pass else 1,
        condition_on_previous_text=not clip_pass,
    )
    words: list[dict] = []
    for segment in segments:
        for word in segment.words or []:
            text = apply_script((word.word or "").strip(), script)
            if text:
                words.append({"word": text, "start": float(word.start), "end": float(word.end)})
    return words


def transcription_probe(wav: Path | None = None, local_files_only: bool = False) -> tuple[bool, str]:
    """Actually transcribe a short spoken wav.

    `doctor` used to only check that the package imports, which stayed green while
    every real transcription failed inside PyAV. This runs the whole path (decode,
    model, word timings) and returns the exception text when it breaks.
    """
    wav = Path(wav) if wav else PROBE_WAV
    try:
        from faster_whisper import WhisperModel  # noqa: F401
    except ImportError:
        return False, "faster-whisper is not installed (pip install faster-whisper)"
    if not wav.exists():
        return False, f"the test wav is missing: {wav}"
    try:
        model = _whisper(local_files_only=local_files_only)
        samples = _read_wav(wav)
        segments, _ = model.transcribe(
            samples if samples is not None else str(wav),
            task="transcribe",
            word_timestamps=True,
            vad_filter=False,
            beam_size=1,
        )
        words = [w.word.strip() for s in segments for w in (s.words or []) if w.word.strip()]
    except Exception as exc:  # noqa: BLE001 - the message *is* the diagnosis
        return False, f"{type(exc).__name__}: {exc}"
    if not words:
        return False, "the model ran but found no words in the test wav"
    return True, f"{len(words)} words: {' '.join(words)[:70]}"


# ----------------------------------------------------------- sentence boundaries

SNAP_MAX_SHIFT = 8.0  # never move the start further than this to find a sentence
SNAP_PAD = 10.0  # transcribe this much either side of the start when snapping
SENTENCE_END = (".", "!", "?", "…")


def sentence_starts(words: list[dict]) -> list[float]:
    """Source times where a sentence begins: the first word and after . ! ?"""
    starts: list[float] = []
    previous = ""
    for word in words:
        text = str(word.get("word", "")).strip()
        if not text:
            continue
        if not starts or previous.rstrip("\"')]").endswith(SENTENCE_END):
            starts.append(round(float(word["start"]), 3))
        previous = text
    return starts


def snap_to_sentence(
    start: float,
    words: list[dict],
    duration: float,
    min_len: float,
    max_shift: float = SNAP_MAX_SHIFT,
) -> tuple[float, bool]:
    """Nearest usable sentence start to `start`, or (start, False).

    A boundary is only usable when a full `min_len` clip still fits after it, so
    snapping can never produce a clip shorter than the minimum.
    """
    usable = [b for b in sentence_starts(words) if 0.0 <= b <= duration - min_len]
    if not usable:
        return float(start), False
    best = min(usable, key=lambda b: abs(b - start))
    if abs(best - start) > max_shift:
        return float(start), False
    return float(best), True


def _padded_words(
    source: Path, work: Path, index: int, start: float, duration: float, cfg
) -> list[dict] | None:
    """Words around `start` in source time, so the nearest sentence start is visible.

    None means faster-whisper is not installed (as opposed to [] = no speech).
    """
    pad_start = max(0.0, start - SNAP_PAD)
    pad_end = min(duration, start + SNAP_PAD)
    if pad_end - pad_start < 1.0:
        return []
    audio = work / f"snap_{index:02d}.wav"
    _extract_audio(source, pad_start, pad_end - pad_start, audio)
    words = transcribe(audio, cfg=cfg, clip_pass=True)
    if words is None:
        return None
    for word in words:
        word["start"] = round(float(word["start"]) + pad_start, 3)
        word["end"] = round(float(word["end"]) + pad_start, 3)
    return words


# ---------------------------------------------------------------------------- hook

HOOK_WORDS = 5
HOOK_OPTIONS = 3

# Words that carry no claim, so a hook may use them without them being spoken.
STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "if", "to", "of", "in", "on", "for", "with",
    "is", "are", "was", "were", "be", "been", "being", "it", "its", "this", "that",
    "these", "those", "you", "your", "yours", "i", "my", "me", "we", "our", "us",
    "they", "their", "them", "he", "she", "his", "her", "not", "no", "yes", "do",
    "does", "did", "can", "could", "will", "would", "should", "just", "so", "then",
    "than", "as", "at", "by", "from", "up", "out", "about", "what", "why", "how",
    "when", "who", "which", "more", "most", "very", "really", "all", "every", "here",
    "there", "get", "got", "make", "makes", "made", "one", "two", "three", "s",
}


# "Wait ten minutes" and "wait 10 minutes" are the same claim, so numbers are
# compared in one form. Whisper writes digits, the LLM usually writes words.
NUMBER_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
    "eleven": "11", "twelve": "12", "thirteen": "13", "fourteen": "14",
    "fifteen": "15", "sixteen": "16", "seventeen": "17", "eighteen": "18",
    "nineteen": "19", "twenty": "20", "thirty": "30", "forty": "40",
    "fifty": "50", "sixty": "60", "seventy": "70", "eighty": "80", "ninety": "90",
    "hundred": "100", "thousand": "1000",
}

# Endings that turn a word into an inflection of itself. "buy" + "ing" = "buying"
# is the same claim; "buy" + "er" would not be, so only real inflections count.
INFLECTIONS = ("s", "es", "ed", "d", "ing", "ly", "er", "est", "ies", "ied")


def _tokens(text: str) -> list[str]:
    out = []
    for token in str(text).split():
        clean = re.sub(r"[^\w']", "", token.lower()).strip("'")
        out.append(NUMBER_WORDS.get(clean, clean))
    return out


def _same_word(a: str, b: str) -> bool:
    """True when one word is the other plus an inflection, e.g. buy/buying."""
    if a == b:
        return True
    if len(a) < 3 or len(b) < 3:
        return False
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    if not long.startswith(short):
        return False
    return long[len(short):] in INFLECTIONS


def hook_grounded(hook: str, transcript: str) -> bool:
    """Every content word in the hook must have been said in the clip.

    Stopwords are allowed, inflections of a spoken word are allowed, and numbers
    are compared in digit form. Anything else would be an invented claim
    ("scientists proved", "lose 10 pounds").
    """
    said = {token for token in _tokens(transcript) if token}
    if not said:
        return False
    for token in _tokens(hook):
        if not token or token in STOPWORDS or token in said:
            continue
        if any(_same_word(token, word) for word in said):
            continue
        return False
    return True


def trim_to_hook_words(hook: str) -> str:
    """Drop harmless stopwords from the ends until the hook is HOOK_WORDS long.

    The LLM overshoots by a word often ("Your brain is wired to spend"). Since a
    stopword carries no claim, removing one from an edge keeps the hook honest
    instead of throwing a usable hook away. Content words are never touched.

    Trailing punctuation is stripped too: on screen a hook is a caption, not a
    sentence, and the prompt asks for "no full stop" that the model still adds.
    """
    tokens = hook.split()
    while len(tokens) > HOOK_WORDS:
        if _tokens(tokens[0])[0] in STOPWORDS:
            tokens = tokens[1:]
        elif _tokens(tokens[-1])[0] in STOPWORDS:
            tokens = tokens[:-1]
        else:
            break
    if not tokens:
        return ""
    tokens[-1] = tokens[-1].rstrip(".,;:!?")
    return " ".join(t for t in tokens if t)


def transcript_hook(transcript: str, words: int = HOOK_WORDS) -> str:
    """A hook taken straight from the transcript: its first `words` words."""
    tokens = [token for token in str(transcript or "").split() if token.strip()]
    if not tokens:
        return ""
    return " ".join(tokens[:words]).rstrip(".,;:!?")


def build_hook(words: list[dict] | None, cfg) -> str:
    """Three LLM hook options; the first grounded one wins, else the transcript.

    A clip is never left without a hook: if the model is unavailable, fails, or
    returns nothing usable, the first five spoken words are used instead.
    """
    if not bool(cfg("hook.enabled", True)):
        return ""
    script = captions.script_mode(cfg)
    transcript = apply_script(
        " ".join(str(w["word"]).strip() for w in words or []).strip(), script
    )
    if not transcript:
        warn("hook skipped: no transcript to write it from")
        return ""
    fallback = transcript_hook(transcript)
    if not llm.available(cfg):
        warn(f"hook: no LLM configured - using the transcript ({fallback!r})")
        return fallback
    prompt = (
        "You write on-screen hooks for a vertical YouTube Short cut from a longer video.\n"
        f'Transcript: "{transcript[:1200]}"\n\n'
        f"Give {HOOK_OPTIONS} different hook options. Each option is at most {HOOK_WORDS} "
        "words and makes someone stop scrolling. Use the transcript's language and style "
        "exactly, in Roman letters if the transcript is Roman; never translate to English. "
        "Only use words or ideas that appear in the transcript: do not invent facts, "
        "numbers, names or promises. No emoji, no hashtags, no quotes, no full stop.\n"
        'Return ONLY JSON: {"hooks": ["first option", "second option", "third option"]}.'
    )
    try:
        data = llm.chat_json(prompt, cfg, max_tokens=400)
        options = data.get("hooks") if isinstance(data, dict) else None
        if not isinstance(options, list):
            options = [data.get("hook", "")] if isinstance(data, dict) else []
        for option in options:
            candidate = apply_script(
                trim_to_hook_words(" ".join(str(option).split())), script
            )
            count = len(candidate.split())
            if 1 <= count <= HOOK_WORDS and hook_grounded(candidate, transcript):
                return candidate
        warn("hook: no LLM option was grounded - using the transcript")
    except Exception as exc:  # noqa: BLE001 - a hook is never worth losing the clip
        warn(f"hook: LLM failed ({exc}) - using the transcript")
    return fallback


# ------------------------------------------------------------------- game check

GAME_FRAME_POINTS = (0.2, 0.5, 0.8)
GAME_PROMPT = (
    "Look at this frame from a stream. Is a video game being played full screen "
    "(streamer only in a small corner), or is it only a webcam, just chatting or a "
    "starting-soon screen? Answer with JSON only: "
    '{"game": true} if game footage is playing full screen, otherwise {"game": false}.'
)


def _game_frames(source: Path, start: float, length: float, work: Path, index: int) -> list[Path]:
    """Three shrunken frames (20/50/80% of the clip) for the game check."""
    frames: list[Path] = []
    for slot, point in zip(("a", "b", "c"), GAME_FRAME_POINTS):
        when = start + max(0.0, length) * point
        out = work / f"game_{index:02d}_{slot}.jpg"
        try:
            ffmpeg(
                [
                    "-ss", f"{when:.3f}",
                    "-i", str(source),
                    "-frames:v", "1",
                    "-vf", "scale=512:-2",
                    "-q:v", "3",
                    str(out),
                ]
            )
        except Exception as exc:  # noqa: BLE001 - a missing frame must not lose the clip
            warn(f"game check: could not grab a frame at {when:.1f}s ({exc})")
            continue
        if out.exists() and out.stat().st_size:
            frames.append(out)
    return frames


def game_votes(frames: list[Path], cfg) -> tuple[int, int] | None:
    """(yes, no) votes from the model, or None when it could not answer."""
    if not llm.available(cfg):
        return None
    yes = no = 0
    for frame in frames:
        try:
            # Gemini 3 spends part of the budget on thinking; 40 tokens produced
            # "no text (MAX_TOKENS)" and skipped the check on every frame.
            data = llm.chat_json(GAME_PROMPT, cfg, max_tokens=256, images=[frame])
        except Exception as exc:  # noqa: BLE001 - one bad frame is not fatal
            warn(f"game check: model failed on a frame ({exc})")
            continue
        value = data.get("game") if isinstance(data, dict) else None
        if isinstance(value, str):
            value = value.strip().lower() in ("true", "yes", "1")
        if value is True:
            yes += 1
        elif value is False:
            no += 1
    return (yes, no) if yes + no else None


def filter_game_moments(
    moments: list[dict], source: Path, cfg, work: Path, require_game: bool | None = None
) -> list[dict]:
    """Keep only moments whose majority frames show actual game footage.

    `require_game=False` skips the check for this run (the --no-game-check flag).
    """
    if not moments:
        return moments
    enabled = (
        bool(cfg("moments.require_game", True)) if require_game is None else bool(require_game)
    )
    if not enabled:
        return moments
    if not llm.available(cfg):
        warn("game check skipped: no LLM configured (keeping every planned moment)")
        for number in range(1, len(moments) + 1):
            log(f"moment {number}: kept (game check skipped)")
        return moments

    kept: list[dict] = []
    for number, moment in enumerate(moments, start=1):
        frames = _game_frames(
            source,
            float(moment["start"]),
            float(moment.get("length") or 0.0),
            work,
            number,
        )
        if not frames:
            warn(f"moment {number}: kept (game check skipped: no frames)")
            kept.append(moment)
            continue
        votes = game_votes(frames, cfg)
        if votes is None:
            warn(f"moment {number}: kept (game check skipped: model unavailable)")
            kept.append(moment)
            continue
        yes, no = votes
        if yes > no:
            log(f"moment {number}: kept (game footage {yes}/{yes + no})")
            kept.append(moment)
        else:
            warn(f"moment {number}: dropped (game footage {yes}/{yes + no})")
    return kept


# ---------------------------------------------------------------- moment finding

TRANSCRIPT_VERSION = 2
CHUNK_SECONDS = 600.0  # 10 minutes
CHUNK_OVERLAP = 15.0  # words in the overlap are only kept once
WINDOW_WORDS = 12000  # transcript words per LLM request
MAX_WINDOWS = 12

MOMENT_PROMPT = (
    "Find the 10 moments in this video most likely to go viral as a 30-60 second short. "
    "For each one give: start and end timestamp, a one-line reason, and a 5-word hook caption. "
    "Write the reason and the hook in the same language and style as the transcript "
    "(Hinglish stays Hinglish, in whatever script it is written) - never translate to English. "
    "Do not claim anything the clip does not show; do not invent facts, numbers, names or "
    "promises. Sort from strongest to weakest. Return JSON only."
)

# Weight of each signal in the final ranking. Chat is optional, so the weights are
# renormalised over the signals that actually exist.
LLM_WEIGHT = 0.55
LOUDNESS_WEIGHT = 0.30
CHAT_WEIGHT = 0.15


def _hms(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    hours, rem = divmod(int(seconds), 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}"


def parse_timestamp(value) -> float | None:
    """Seconds from 83, "83.5", "1:23", "01:02:03", "83s" or "1m23s"."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if value == value else None
    text = str(value or "").strip().lower().replace(",", ".")
    if not text:
        return None
    if ":" in text:
        parts = text.split(":")
        if len(parts) > 3:
            return None
        try:
            numbers = [float(part) for part in parts]
        except ValueError:
            return None
        total = 0.0
        for number in numbers:
            total = total * 60 + number
        return total
    if text.endswith("s") and "m" in text:
        match = re.fullmatch(r"(\d+(?:\.\d+)?)m(\d+(?:\.\d+)?)s", text)
        return float(match.group(1)) * 60 + float(match.group(2)) if match else None
    if text.endswith("m"):
        try:
            return float(text[:-1]) * 60
        except ValueError:
            return None
    try:
        return float(text.rstrip("s"))
    except ValueError:
        return None


def validate_moment(
    raw, duration: float, min_len: float = 20.0, max_len: float = 60.0
) -> dict | None:
    """A moment we are willing to trust: inside the video, forwards, 20-60s."""
    if not isinstance(raw, dict):
        return None
    start = parse_timestamp(raw.get("start"))
    end = parse_timestamp(raw.get("end"))
    if start is None or end is None:
        return None
    # The spec is 20-60s regardless of a looser --min/--max on the command line.
    lo, hi = max(20.0, float(min_len)), min(60.0, float(max_len))
    if hi < lo:
        # Only a Studio batch on a short source asks for clips under 20s.
        lo = float(min_len)
    if start < 0 or end > duration + 0.5:
        return None
    if end <= start:
        return None
    length = end - start
    if hi < length <= 60.0:
        # A good moment that is only longer than this run allows is shortened,
        # not thrown away.
        end = start + hi
        length = hi
    if length < lo or length > hi:
        return None
    return {
        "start": round(start, 3),
        "end": round(end, 3),
        "length": round(length, 3),
        "reason": " ".join(str(raw.get("reason") or "").split())[:200],
        "hook": " ".join(str(raw.get("hook") or "").split()),
    }


def loudness_score(start: float, end: float, series: list[tuple[float, float]]) -> float:
    """Mean RMS over the window, mapped from -60..0 dBFS to 0..1."""
    values = [value for when, value in series if start <= when <= end]
    if not values:
        return 0.0
    mean = sum(values) / len(values)
    return round(max(0.0, min(1.0, (mean + 60.0) / 60.0)), 4)


def chat_spikes(
    source: Path | None, duration: float, cfg=None
) -> list[tuple[float, float]]:
    """Chat activity as (timestamp, score 0..1) pairs.

    A finished live stream's chat replay sits next to the video (yt-dlp writes
    `<name>.live_chat.json`). Returning [] means "no chat signal", and
    `combined_score` then renormalises the weights of the signals that do exist.
    """
    from . import livechat

    return livechat.spikes(source, duration, cfg)


def spike_score(
    start: float, end: float, spikes: list[tuple[float, float]] | None
) -> float | None:
    """Mean chat score inside the window, or None when there is no chat signal."""
    if not spikes:
        return None
    values = [score for when, score in spikes if start <= when <= end]
    if not values:
        return 0.0
    return round(max(0.0, min(1.0, sum(values) / len(values))), 4)


def combined_score(llm_rank: float, loudness: float, chat: float | None = None) -> float:
    """Weighted blend, renormalised over the signals that exist (chat is optional)."""
    parts = [(LLM_WEIGHT, llm_rank), (LOUDNESS_WEIGHT, loudness)]
    if chat is not None:
        parts.append((CHAT_WEIGHT, chat))
    total = sum(weight for weight, _ in parts) or 1.0
    return round(sum(weight * value for weight, value in parts) / total, 4)


def chat_moments(
    spikes: list[tuple[float, float]] | None,
    series: list[tuple[float, float]],
    duration: float,
    count: int,
    min_len: float,
    max_len: float,
    transcript: list[dict] | None = None,
) -> list[dict]:
    """Candidate windows centred on the strongest chat peaks."""
    if not spikes or count <= 0:
        return []
    target = min(max(DEFAULT_TARGET, min_len), max_len)
    chosen: list[dict] = []
    for when, chat in sorted(spikes, key=lambda item: item[1], reverse=True):
        if chat < 0.55:
            continue
        start, length = fit_window(when - target / 2.0, target, duration, min_len, max_len)
        end = start + length
        if transcript:
            start, end = snap_window(start, end, transcript, duration, min_len, max_len)
            length = round(end - start, 3)
            if length < min_len - 0.05 or length > max_len + 0.05:
                continue
        if any(
            start < other["end"] + 1.0 and other["start"] < end + 1.0
            for other in chosen
        ):
            continue
        loudness = loudness_score(start, end, series)
        chat_score = spike_score(start, end, spikes)
        chosen.append(
            {
                "start": start,
                "end": end,
                "length": round(end - start, 3),
                "reason": f"chat spike ({chat_score or 0.0:.2f})",
                "hook": "",
                "llm": 0.55,
                "loudness": loudness,
                "chat": chat_score,
                "score": combined_score(0.55, loudness, chat_score),
            }
        )
        if len(chosen) >= count:
            break
    return chosen


def sentence_ends(words: list[dict]) -> list[float]:
    """End times of words that finish a sentence."""
    ends: list[float] = []
    for word in words:
        text = str(word.get("word", "")).strip()
        if text and text.rstrip("\"')]").endswith(SENTENCE_END):
            ends.append(round(float(word["end"]), 3))
    return ends


def snap_window(
    start: float,
    end: float,
    words: list[dict],
    duration: float,
    min_len: float,
    max_len: float,
    max_shift: float = SNAP_MAX_SHIFT,
) -> tuple[float, float]:
    """Move both ends onto sentence boundaries, keeping the 20-60s window."""
    snapped, _ = snap_to_sentence(start, words, duration, min_len, max_shift)
    ends = [
        when
        for when in sentence_ends(words)
        if snapped + min_len - 0.05 <= when <= snapped + max_len + 0.05
        and abs(when - end) <= max_shift
    ]
    if ends:
        finish = min(ends, key=lambda when: abs(when - end))
    else:
        finish = min(max(end, snapped + min_len), snapped + max_len, duration)
    if finish <= snapped:
        finish = min(duration, snapped + min_len)
    return round(snapped, 3), round(finish, 3)


def transcript_lines(words: list[dict], per_line: int = 14) -> list[str]:
    """Timestamped lines, so every timestamp the LLM returns is absolute."""
    lines: list[str] = []
    for index in range(0, len(words), per_line):
        group = words[index : index + per_line]
        text = " ".join(str(word["word"]).strip() for word in group)
        lines.append(f"[{_hms(group[0]['start'])}] {text}")
    return lines


def transcript_windows(
    words: list[dict], window_words: int = WINDOW_WORDS, max_windows: int = MAX_WINDOWS
) -> list[str]:
    """Split the transcript into requests that fit the model's context."""
    windows: list[str] = []
    current: list[str] = []
    count = 0
    for line in transcript_lines(words):
        size = len(line.split())
        if current and count + size > window_words:
            windows.append("\n".join(current))
            current, count = [], 0
        current.append(line)
        count += size
    if current:
        windows.append("\n".join(current))
    if len(windows) > max_windows:
        warn(
            f"transcript is {len(windows)} windows long; only the first {max_windows} "
            "are sent (raise moments.max_windows for a longer video)"
        )
        windows = windows[:max_windows]
    return windows


def _moment_prompt(window: str, min_len: float = 20.0, max_len: float = 60.0) -> str:
    prompt = MOMENT_PROMPT
    if max_len < 60.0:
        # Asking for 30-60s and then refusing anything over 25s wastes the call.
        prompt = prompt.replace(
            "30-60 second short", f"{min_len:.0f}-{max_len:.0f} second short"
        )
    return (
        prompt
        + '\n\nJSON shape: {"moments": [{"start": "H:MM:SS", "end": "H:MM:SS", '
        '"reason": "one line", "hook": "five words"}]}\n\nTranscript:\n'
        + window
    )


def plan_moments(
    transcript: list[dict],
    series: list[tuple[float, float]],
    duration: float,
    count: int,
    min_len: float,
    max_len: float,
    cfg,
    source: Path | None = None,
) -> list[dict]:
    """Ask the LLM for moments, validate them, blend in loudness/chat, snap, dedupe."""
    if count <= 0:
        return []
    spikes = chat_spikes(source, duration, cfg)
    if not transcript or not llm.available(cfg):
        return chat_moments(spikes, series, duration, count, min_len, max_len, transcript)

    windows = transcript_windows(
        transcript,
        int(cfg("moments.window_words", WINDOW_WORDS)),
        int(cfg("moments.max_windows", MAX_WINDOWS)),
    )
    candidates: list[dict] = []
    for index, window in enumerate(windows, start=1):
        log(f"asking the LLM for moments (window {index}/{len(windows)})")
        try:
            data = llm.chat_json(
                _moment_prompt(window, min_len, max_len), cfg, max_tokens=6000
            )
        except Exception as exc:  # noqa: BLE001 - fall back to loudness
            warn(f"moment finder window {index} failed ({exc})")
            continue
        items = data.get("moments") if isinstance(data, dict) else data
        if not isinstance(items, list):
            warn(f"moment finder window {index}: no moments list in the answer")
            continue
        for position, raw in enumerate(items[:10]):
            moment = validate_moment(raw, duration, min_len, max_len)
            if not moment:
                continue
            # Strongest first in each answer, so the first entry gets 1.0.
            moment["llm"] = round(max(0.1, 1.0 - position * 0.1), 3)
            candidates.append(moment)

    if not candidates and not spikes:
        return []
    candidates.extend(
        chat_moments(spikes, series, duration, count, min_len, max_len, transcript)
    )

    for moment in candidates:
        moment["loudness"] = loudness_score(moment["start"], moment["end"], series)
        moment["chat"] = spike_score(moment["start"], moment["end"], spikes)
        moment["score"] = combined_score(moment["llm"], moment["loudness"], moment["chat"])

    # Snap both ends, then drop anything the snap pushed out of 20-60s.
    kept: list[dict] = []
    for moment in candidates:
        start, end = snap_window(
            moment["start"], moment["end"], transcript, duration, min_len, max_len
        )
        length = round(end - start, 3)
        if length < min_len - 0.05 or length > max_len + 0.05:
            continue
        moment.update({"start": start, "end": end, "length": length})
        kept.append(moment)

    # Strongest first, never overlapping (one second of breathing room).
    kept.sort(key=lambda item: item["score"], reverse=True)
    chosen: list[dict] = []
    for moment in kept:
        if any(
            moment["start"] < other["end"] + 1.0 and other["start"] < moment["end"] + 1.0
            for other in chosen
        ):
            continue
        chosen.append(moment)
        if len(chosen) >= count:
            break
    return chosen


def loudness_moments(
    series: list[tuple[float, float]],
    duration: float,
    count: int,
    min_len: float,
    max_len: float,
) -> list[dict]:
    """The Phase 4 picker, shaped like a moment so the caller has one path."""
    target = min(max(DEFAULT_TARGET, min_len), max_len)
    moments: list[dict] = []
    for start in pick_starts(series, duration, count, min_len, max_len):
        start, length = fit_window(start, target, duration, min_len, max_len)
        moments.append(
            {
                "start": start,
                "end": round(start + length, 3),
                "length": length,
                "reason": "loudest window (LLM moments unavailable)",
                "hook": "",
                "llm": None,
                "loudness": loudness_score(start, start + length, series),
                "chat": None,
                "score": 0.0,
            }
        )
    return moments


def _overlaps(moment: dict, others: list[dict]) -> bool:
    return any(
        moment["start"] < other["end"] - 0.05 and other["start"] < moment["end"] - 0.05
        for other in others
    )


def fill_moments(
    moments: list[dict],
    series: list[tuple[float, float]],
    duration: float,
    count: int,
    min_len: float,
    max_len: float,
) -> list[dict]:
    """Exactly `count` distinct moments, keeping as many picked ones as possible.

    The picked moments stay where they are and the free time between them is
    filled with its own loudest windows. Only when the free time is too broken up
    to hold the missing clips is the weakest pick given up.
    """
    kept: list[dict] = []
    # Loudness-only picks are not kept: the fill below finds the same peaks, and
    # gives each one a section that sentence snapping has to respect.
    picked = [moment for moment in moments if moment.get("llm") is not None]
    for moment in sorted(picked, key=lambda item: item["score"], reverse=True):
        if len(kept) < count and not _overlaps(moment, kept):
            kept.append(moment)

    while True:
        need = count - len(kept)
        edges = [0.0]
        for moment in sorted(kept, key=lambda item: item["start"]):
            edges += [moment["start"], moment["end"]]
        edges.append(duration)
        gaps = [(edges[i], edges[i + 1]) for i in range(0, len(edges), 2)]
        shares = [0] * len(gaps)
        for _ in range(need):
            room = [
                i for i, (left, right) in enumerate(gaps)
                if (right - left) / (shares[i] + 1) >= min_len - 0.001
            ]
            if not room:
                break
            widest = max(room, key=lambda i: (gaps[i][1] - gaps[i][0]) / (shares[i] + 1))
            shares[widest] += 1
        if sum(shares) == need or not kept:
            break
        kept.pop()  # sorted strongest first, so this is the weakest

    filled = list(kept)
    for (left, right), share in zip(gaps, shares):
        for index in range(share):
            size = (right - left) / share
            low = left + index * size
            local = [(t - low, level) for t, level in series if low <= t < low + size]
            found = loudness_moments(local, max(size, min_len), 1, min_len, max_len)
            if not found:
                continue
            best = found[0]
            best.update(
                start=round(low + best["start"], 3),
                end=round(low + best["end"], 3),
                reason="Highlight from this section of the source",
                # Sentence snapping may not push this clip into its neighbours.
                bounds=(low, low + size),
            )
            filled.append(best)
    return sorted(filled, key=lambda item: item["start"])


def slice_words(words: list[dict], start: float, length: float) -> list[dict]:
    """Clip-time words for [start, start+length], from a source-time transcript."""
    end = start + length
    out: list[dict] = []
    for word in words:
        if float(word["end"]) <= start or float(word["start"]) >= end:
            continue
        when = max(0.0, float(word["start"]) - start)
        finish = min(length, float(word["end"]) - start)
        if finish <= when:
            continue
        out.append({"word": word["word"], "start": round(when, 3), "end": round(finish, 3)})
    return out


# ------------------------------------------------------------------ transcript cache


def _cache_key(source: Path, cfg) -> str:
    stat = source.stat()
    language, prompt, script = transcribe_settings(cfg)
    # A transcript made with different Whisper settings is a different
    # transcript: language, initial prompt and script are all part of the key,
    # so an old English-style cache is never reused.
    raw = "|".join(
        [
            str(source.resolve()),
            str(stat.st_size),
            str(int(stat.st_mtime)),
            WHISPER_MODEL,
            language or "auto",
            prompt,
            script,
            clip_model(cfg),
        ]
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def transcript_cache_path(source: Path, cache_dir: Path, cfg) -> Path:
    return cache_dir / f"transcript-{_cache_key(source, cfg)}.json"


def load_transcript(path: Path) -> list[dict] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if data.get("version") != TRANSCRIPT_VERSION:
        return None
    words = data.get("words")
    return words if isinstance(words, list) and words else None


def save_transcript(
    path: Path,
    source: Path,
    duration: float,
    words: list[dict],
    settings: dict | None = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write then swap, so a run sharing the cache never reads half a transcript.
    partial = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    partial.write_text(
        json.dumps(
            {
                "version": TRANSCRIPT_VERSION,
                "source": str(source),
                "duration": round(float(duration), 3),
                "model": WHISPER_MODEL,
                "settings": settings or {},
                "words": words,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    os.replace(partial, path)


def transcribe_full(
    source: Path,
    cache_dir: Path,
    duration: float,
    cfg,
    chunk_seconds: float | None = None,
    overlap: float | None = None,
) -> list[dict] | None:
    """The whole video's word timings, in ~10 min chunks, cached on disk.

    None means faster-whisper is not installed; [] means there is no audio.
    """
    cache = transcript_cache_path(source, cache_dir, cfg)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = load_transcript(cache)
    if cached is not None:
        log(f"transcript: using the cached one ({len(cached)} words, {cache.name})")
        return cached
    if duration <= 0:
        return []

    language, initial_prompt, script = transcribe_settings(cfg)
    log(
        f"transcript settings: language={language or 'auto'}, script={script}"
        + (", custom initial prompt" if initial_prompt != DEFAULT_INITIAL_PROMPT else "")
    )

    chunk = max(30.0, float(chunk_seconds or cfg("moments.chunk_seconds", CHUNK_SECONDS)))
    gap = float(overlap if overlap is not None else cfg("moments.overlap_seconds", CHUNK_OVERLAP))
    gap = max(0.0, min(gap, chunk / 2))
    starts: list[float] = []
    when = 0.0
    while when < duration:
        starts.append(round(when, 3))
        if when + chunk >= duration:
            break
        when += chunk - gap

    log(
        f"transcribing the full video: {len(starts)} chunk(s) of ~{chunk / 60:.0f} min "
        f"(this is the slow part on CPU)"
    )
    words: list[dict] = []
    for index, chunk_start in enumerate(starts, start=1):
        chunk_end = min(duration, chunk_start + chunk)
        # The cache folder is shared, so two runs must not write the same wav.
        audio = cache_dir / f"chunk_{cache.stem[-8:]}_{os.getpid()}_{index:03d}.wav"
        began = time.time()
        try:
            _extract_audio(source, chunk_start, chunk_end - chunk_start, audio)
            part = transcribe(audio, cfg=cfg)
        finally:
            audio.unlink(missing_ok=True)
        if part is None:
            return None
        for word in part:
            word["start"] = round(float(word["start"]) + chunk_start, 3)
            word["end"] = round(float(word["end"]) + chunk_start, 3)
        if index > 1 and gap:
            # The overlap was already transcribed; keep each word once.
            part = [word for word in part if word["start"] >= chunk_start + gap / 2]
        words.extend(part)
        log(
            f"  chunk {index}/{len(starts)}: {chunk_start:.0f}-{chunk_end:.0f}s -> "
            f"{len(part)} words ({time.time() - began:.1f}s)"
        )

    words.sort(key=lambda word: word["start"])
    if words:
        save_transcript(
            cache,
            source,
            duration,
            words,
            {
                "language": language or "auto",
                "initial_prompt": initial_prompt,
                "script": script,
            },
        )
        log(f"transcript cached: {cache} ({len(words)} words)")
    return words


def _extract_audio(src: Path, start: float, length: float, out: Path) -> None:
    ffmpeg(
        [
            "-ss",
            f"{start:.3f}",
            "-t",
            f"{length:.3f}",
            "-i",
            str(src),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            str(out),
        ]
    )


def render_clip(
    source: Path,
    out: Path,
    start: float,
    length: float,
    chain: str,
    cwd: Path,
    subs: Path | None = None,
    bottom: Path | None = None,
    has_audio: bool = True,
    watermark_image: Path | None = None,
    watermark_placement=None,
    sfx_effects: list[dict] | None = None,
    cfg=None,
    lut: Path | None = None,
    frame_image: Path | None = None,
    stickers: list[dict] | None = None,
) -> None:
    """Encode one vertical clip from `source`.

    `frame_image` is a full-size transparent PNG laid over the video under the
    captions; `stickers` are images on top of everything, each with its own
    box (x, y, w in output pixels) and time (from/to in clip seconds).

    Shared by `clip` and `rerender` on purpose: a rerender must produce exactly the
    same kind of file as the original, so both go through this one call.
    """
    # Seek on the input (fast + accurate with -ss before -i), and limit the
    # length on the *output* so the result is exactly `length` seconds. An
    # input -t on top of that drops the first frame after the seek and lands
    # one frame short.
    from . import sfx as sfxmod
    from . import watermark as watermarkmod

    # Resolve every media input before ffmpeg runs with cwd=work: a relative
    # path would otherwise be resolved against the work folder.
    source = Path(source).expanduser().resolve()
    out = Path(out).expanduser().resolve()
    bottom = Path(bottom).expanduser().resolve() if bottom else None
    if watermark_image is not None:
        watermark_image = Path(watermark_image).expanduser().resolve()

    args = ["-ss", f"{start:.3f}", "-i", str(source)]
    next_input = 1
    if bottom:
        # Loop the b-roll forever; the output -t below stops the render.
        args += ["-stream_loop", "-1", "-i", str(bottom)]
        next_input = 2

    graph = chain
    if lut is not None:
        # ffmpeg runs with cwd=work; a local copy avoids Windows path escaping
        # in the filtergraph. The LUT is applied before the watermark/captions.
        shutil.copyfile(lut, Path(cwd) / "lut3d.cube")
        graph = graph.replace("[vout]", "[vprelut]", 1)
        graph = f"{graph};[vprelut]lut3d=file=lut3d.cube[vout]"
    video_label = "[vout]"
    # The image watermark goes under the .ass burn, so captions always win.
    if watermark_image is not None and watermark_placement is not None:
        if cfg is None:
            raise RuntimeError("render_clip needs cfg to draw an image watermark")
        wm_inputs, wm_chain = watermarkmod.overlay_filter(
            cfg, watermark_image, watermark_placement, base_label=video_label, input_index=next_input
        )
        args += wm_inputs
        next_input += 1
        graph = f"{graph};{wm_chain}"
        video_label = "[vwm]"

    if frame_image is not None:
        args += ["-loop", "1", "-i", str(Path(frame_image).resolve())]
        graph = (f"{graph};[{next_input}:v]format=rgba[frm];"
                 f"{video_label}[frm]overlay=0:0:shortest=1:format=auto[vfr]")
        next_input += 1
        video_label = "[vfr]"

    if subs is not None:
        graph = f"{graph};{video_label}ass={subs.name}[vcap]"
        video_label = "[vcap]"

    for number, sticker in enumerate(stickers or []):
        args += ["-loop", "1", "-i", str(Path(sticker["path"]).resolve())]
        size = max(2, int(sticker["w"]))
        start_at, end_at = float(sticker["from"]), float(sticker["to"])
        graph = (f"{graph};[{next_input}:v]scale={size}:-1,format=rgba[stk{number}];"
                 f"{video_label}[stk{number}]overlay={int(sticker['x'])}:{int(sticker['y'])}:shortest=1:"
                 f"format=auto:enable='between(t,{start_at:.2f},{end_at:.2f})'[vst{number}]")
        next_input += 1
        video_label = f"[vst{number}]"

    # Sound effects are mixed under the voice; the voice itself is never scaled.
    audio_label = "0:a:0"
    effects = sfx_effects or []
    if has_audio and effects:
        if cfg is None:
            raise RuntimeError("render_clip needs cfg to mix sound effects")
        sfx_inputs, sfx_chain = sfxmod.mix_graph(cfg, effects, "[vo]", next_input)
        graph = f"{graph};[0:a]aresample=48000,aformat=channel_layouts=stereo[vo];{sfx_chain}"
        args += sfx_inputs
        audio_label = "[aout]"

    args += [
        "-filter_complex",
        graph,
        "-map",
        video_label,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
    ]
    if has_audio:
        args += ["-map", audio_label, "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]
    # Absolute output: ffmpeg runs inside `work` so the .ass file can be
    # referenced by bare name, and a relative output would land there too -
    # then get deleted with the work folder.
    # The output -t is what pins the length when --bottom loops forever:
    # -shortest alone overshoots by a frame or two of the looped input.
    args += [
        "-t",
        f"{length:.3f}",
        "-movflags",
        "+faststart",
        "-shortest",
        str(out.resolve()),
    ]
    ffmpeg(args, cwd=cwd)
    if not out.exists() or out.stat().st_size == 0:
        raise RuntimeError(f"ffmpeg reported success but wrote no file: {out}")


def save_layout_preview(video: Path, out_dir: Path, at: float = 0.0) -> Path:
    """Save a frame of `video` as out/layout_preview.png, at `at` seconds."""
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / "layout_preview.png"
    ffmpeg(["-ss", f"{max(0.0, float(at)):.3f}", "-i", str(video), "-frames:v", "1", str(dest)])
    return dest


def preview_timestamp(words: list[dict] | None, length: float) -> float:
    """A time inside the first caption, so the layout preview shows one."""
    if not words:
        return 0.0
    first = words[0]
    at = (float(first["start"]) + float(first["end"])) / 2.0
    return max(0.0, min(max(0.0, float(length) - 0.05), at))


# ------------------------------------------------------------------------ metadata


def build_meta(
    source: Path,
    index: int,
    words: list[dict] | None,
    cfg,
    duration: float,
    credit: str = "",
    source_url: str = "",
    hook: str = "",
) -> dict:
    """LLM title/description from the transcript, else something honest."""
    transcript = apply_script(
        " ".join(w["word"] for w in words or []).strip(), captions.script_mode(cfg)
    )
    fallback_title = f"{source.stem.replace('_', ' ')[:60]} - clip {index}"

    def with_credit(description: str) -> str:
        """Attribution is required, so it is appended whatever wrote the description."""
        if not credit:
            return description.strip()
        line = f"Clip from {credit}" + (f" - {source_url}" if source_url else "")
        if line in description:
            return description.strip()
        return f"{description.strip()}\n\n{line}".strip()

    if transcript and llm.available(cfg):
        prompt = (
            "Write metadata for a vertical YouTube Short cut from a longer video.\n"
            f'Transcript: "{transcript[:1200]}"\n\n'
            "Keep the transcript's language and style exactly - if it is Hinglish, write "
            "Hinglish; never translate to English. Do not claim anything the clip does not "
            "show, and do not invent facts, numbers, names or promises.\n"
            "Return ONLY JSON: {\"title\": string (under 60 chars, curiosity driven, "
            "no emoji), \"description\": string (1-2 sentences then 3 hashtags then "
            "\"#Shorts\"), \"tags\": array of 8-12 lowercase keywords, \"keyword\": string (the "
            "2-4 word phrase somebody would search on YouTube to find this clip)}."
        )
        try:
            data = llm.chat_json(prompt, cfg, max_tokens=2000)
            description = str(data.get("description", "")).strip()
            if "#shorts" not in description.lower():
                description = (description + "\n\n#Shorts").strip()
            draft = {
                "title": str(data.get("title") or fallback_title)[:100].strip(),
                "description": description,
                "tags": [str(t).strip().lower() for t in (data.get("tags") or []) if str(t).strip()][:14],
            }
            try:
                seed = str(data.get("keyword") or "").strip() or draft["title"]
                draft.update(vidiq.improve(draft, seed[:80], transcript, cfg))
            except Exception as exc:  # noqa: BLE001 - the draft is good enough to publish
                warn(f"vidIQ step failed ({exc}); using the normal title and tags")
            return {
                **draft,
                "description": with_credit(draft["description"]),
                "transcript": transcript[:2000],
                "credit": credit,
                "source_url": source_url,
                "hook": hook,
            }
        except Exception as exc:  # noqa: BLE001 - metadata is never worth losing a clip
            warn(f"clip metadata LLM failed ({exc}); using fallback title")

    if credit:
        fallback = f"Clip from {credit}" + (f" - {source_url}" if source_url else "")
    else:
        fallback = f"Clip from {source.stem}."
    fallback += "\n\n#clips #Shorts"
    return {
        "title": ((hook or transcript_hook(transcript, 9)) if transcript else fallback_title)[:100],
        "description": with_credit((transcript[:220].rstrip() + "\n\n" if transcript else "") + fallback),
        "tags": list(dict.fromkeys(["clips", "shorts", "highlights"] + ([credit.lstrip("@")] if credit else []))),
        "transcript": transcript[:2000],
        "credit": credit,
        "source_url": source_url,
        "hook": hook,
    }


# --------------------------------------------------------------------------- main


def clip_video(
    source: Path,
    cfg,
    channel: str = "",
    count: int = 0,
    min_len: float = 20.0,
    max_len: float = 60.0,
    layout: str = "auto",
    facecam: str = "",
    split_ratio: float | None = None,
    bottom: str = "",
    do_captions: bool | None = None,
    keep_work: bool = False,
    source_url: str = "",
    forced_hook: str = "",
    style: str | None = None,
    require_game: bool | None = None,
    lut: str = "",
    chosen: list[dict] | None = None,
) -> list[dict]:
    """Cut Shorts from one source. `chosen` skips the moment search: the clips are
    made from exactly those windows (each a dict with start, end and reason)."""
    if layout not in LAYOUTS + ("auto",):
        raise ValueError(f"layout must be one of auto, {', '.join(LAYOUTS)}")
    if min_len < 3 or max_len <= min_len:
        raise ValueError("need 3 <= --min < --max")
    style = style_settings(cfg, style)
    if style == "reel":
        # The reference-reel look: the game fills the whole frame, with the
        # hook at the top, captions low and the credit above the bottom UI.
        layout = "crop"
        log("template: reel (full-screen game, captions low)")
    lut_path = resolve_lut(cfg, lut)
    if lut_path is not None:
        log(f"LUT: {lut_path.name}")
    if split_ratio is not None:
        ratio = float(split_ratio)
    elif style == "card":
        ratio = float(cfg("layout.split_ratio", 0.35))
    else:
        # plain is the previous look, so it keeps the old top-level ratio.
        ratio = float(cfg("split_ratio", 0.45))
    if not 0.25 <= ratio <= 0.75:
        raise ValueError("split_ratio must be between 0.25 and 0.75 (0.45 = 45% creator pane)")
    bottom_path = Path(bottom).expanduser().resolve() if bottom else None
    if bottom_path and not bottom_path.exists():
        raise FileNotFoundError(f"no such --bottom video: {bottom_path}")
    if bottom_path and layout in ("crop", "pad"):
        raise ValueError("--bottom needs --layout split (or auto): the b-roll replaces the game pane")

    # Optional channel metadata (credit, source url, facecam). Never a gate.
    allowed = sources.resolve(cfg, channel)
    log(f"channel: {allowed.name}" + (f" ({allowed.campaign})" if allowed.campaign else ""))
    if allowed.notes:
        log(f"  campaign rules: {allowed.notes}")

    count = int(count or cfg("clips_per_video", 3))
    if count <= 0:
        raise ValueError("clips_per_video must be at least 1")
    if do_captions is None:
        do_captions = captions.enabled(cfg)
    caption_position = captions.position_mode(cfg)
    script = captions.script_mode(cfg)
    facecam = facecam or allowed.facecam

    source = Path(source).expanduser().resolve()
    if not source.exists():
        raise FileNotFoundError(f"no such video: {source}")

    info = probe(source)
    if info["duration"] <= 0:
        raise RuntimeError(f"could not read the duration of {source}")
    log(
        f"source: {source.name} {info['width']}x{info['height']} "
        f"{info['duration']:.1f}s audio={'yes' if info['has_audio'] else 'no'}"
    )

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    if cfg("studio.batch", ""):
        stamp += "-" + cfg("studio.batch")
    work = cfg.dir("paths.work", "work") / f"{stamp}-clip-{slugify(source.stem, 30)}"
    # Stable path on purpose: work/<run>/ is deleted after a render, and the whole
    # point of the preview is to be checkable afterwards.
    preview = work.parent / "preview.png"
    out_dir = cfg.dir("paths.out", "out")
    work.mkdir(parents=True, exist_ok=True)

    # ---- facecam box: --facecam, then allowed_sources, then detection, then crop
    margin = float(cfg("facecam_margin", 0.10))
    explicit = (facecam or "").strip()
    box: tuple[int, int, int, int] | None = None
    if explicit:
        box = parse_facecam(explicit, info["width"], info["height"])
        log(f"facecam ({'--facecam' if facecam else 'allowed_sources'}): {box[0]}:{box[1]}:{box[2]}:{box[3]}")
    elif not bottom_path and (layout in ("auto", "split") or style == "reel"):
        # Reel needs the box too: it keeps the game full-screen and overlays the
        # webcam as a bubble. Without this the face was silently cropped away.
        found = detect_facecam(source, info["width"], info["height"], preview, margin)
        if found["accepted"] and found["box"]:
            box = found["box"]
            log(
                f"facecam auto-detected ({found['corner']} corner, {found['score']:.1f}x edge "
                f"contrast, {found['peak']:.1f}x peak): {box[0]}:{box[1]}:{box[2]}:{box[3]}"
            )
            log(f"  check the box here: {found['preview']}")
        else:
            # Never guess silently: the preview shows the candidate in red (or the
            # bare frame when nothing was found at all).
            candidate = found.get("candidate")
            where = (
                f"best guess {candidate[0]}:{candidate[1]}:{candidate[2]}:{candidate[3]} "
                f"scored {found['score']:.1f}x edge contrast / {found['peak']:.1f}x peak "
                f"(needs {MIN_SCORE:.1f}x, {MIN_PEAK:.1f}x peak and a clear winner)"
                if candidate
                else found["reason"] or "no rectangle stood out"
            )
            warn(f"auto-detect could not find a facecam: {where}")
            warn(f"  look at {found['preview']} - the candidate is drawn in red")
            warn("  then pass --facecam x:y:w:h or add it to allowed_sources[<channel>]")
    if box and explicit:
        box = expand_box(box, info["width"], info["height"], margin)
    if bottom_path and not box:
        # Talking-only video: the source itself is the top pane, the b-roll is below.
        box = (0, 0, info["width"], info["height"])
        log("talking-only mode: the source fills the top pane, the b-roll fills the bottom")

    if layout == "auto":
        layout = "split" if box else "crop"
        log(f"layout: {layout} (auto)" + ("" if box else " - no facecam, cropping instead"))
    if layout == "split" and not box:
        raise ValueError(
            "--layout split needs a facecam box: pass --facecam x:y:w:h, add "
            "allowed_sources[<channel>].facecam, or let auto-detect find it"
        )
    if layout != "split" and explicit and style != "reel":
        warn("--facecam is ignored unless --layout split")
    if style == "card" and layout != "split":
        warn("layout.style=card needs a facecam split - rendering the plain layout instead")
        effective_style = "plain"
    else:
        effective_style = style

    series = loudness_series(source) if info["has_audio"] else []
    if info["has_audio"] and not series:
        warn("could not read the loudness profile; spacing clips evenly")
    target = min(max(DEFAULT_TARGET, min_len), max_len)

    # ---- moments: full transcript -> LLM -> loudness -> sentence boundaries
    whisper_ready = True
    moments_enabled = bool(cfg("moments.enabled", True))
    # A Studio batch has its own work folder but shares the transcript cache.
    cache_dir = (
        cfg.dir("paths.cache", "work/cache")
        if cfg("paths.cache", "")
        else cfg.dir("paths.work", "work") / "cache"
    )
    transcript: list[dict] | None = None
    moments: list[dict] = []
    # Why the LLM picker was not used, so the fallback can say so in one line
    # instead of leaving the user to guess why every clip scored 0.00.
    skip_reason = ""
    if chosen:
        moments = [
            {
                "start": float(item["start"]),
                "end": float(item["end"]),
                "length": round(float(item["end"]) - float(item["start"]), 3),
                "reason": str(item.get("reason") or "picked by you"),
                "hook": str(item.get("hook") or ""),
                # Not None, so the window is kept exactly as picked (no snapping).
                "llm": 1.0,
                "loudness": None,
                "score": float(item.get("score") or 0.0),
            }
            for item in chosen
            if 0 <= float(item["start"]) < float(item["end"]) <= info["duration"] + 0.5
        ]
        if not moments:
            raise ValueError("none of the picked moments fit inside this video")
        if info["has_audio"]:
            try:
                transcript = transcribe_full(source, cache_dir, info["duration"], cfg)
            except Exception as exc:  # noqa: BLE001 - captions get their own pass
                warn(f"could not load the transcript ({exc})")
    elif not moments_enabled:
        skip_reason = "moments.enabled is false in config.json"
    elif not info["has_audio"]:
        skip_reason = "the source has no audio track"
    else:
        try:
            transcript = transcribe_full(source, cache_dir, info["duration"], cfg)
        except Exception as exc:  # noqa: BLE001 - the loudness picker still works
            warn(f"moment finder skipped: could not transcribe the video ({exc})")
            transcript = None
            skip_reason = f"transcription failed ({exc})"
        if transcript is None:
            if not skip_reason:
                whisper_ready = False
                skip_reason = "faster-whisper is not installed"
            # A failed full-video pass can still succeed on the shorter clip audio.
        elif not transcript:
            skip_reason = "the transcript came back empty"
        else:
            moments = plan_moments(
                transcript, series, info["duration"], count, min_len, max_len, cfg, source
            )
            if not moments:
                skip_reason = "the LLM returned no usable moments"

    if not moments:
        if skip_reason:
            warn(f"LLM moment picker skipped ({skip_reason}) - using the loudness picker instead")
        moments = loudness_moments(series, info["duration"], count, min_len, max_len)
    if not moments:
        warn("nothing to cut")
        return []

    if not chosen:
        # Every run leaves a heat graph behind, so its moments can be looked at
        # (and more clips picked) in the app later. Never a reason to fail.
        try:
            from . import heat

            fetched: dict = {}
            record = source.with_suffix(".fetch.json")
            if record.is_file():
                fetched = json.loads(record.read_text(encoding="utf-8"))
            heat.from_source(cfg, source, duration=info["duration"], series=series,
                             words=transcript or None, fetched=fetched, url=source_url)
        except Exception as exc:  # noqa: BLE001
            warn(f"could not save the heat graph ({exc})")

        ordered = sorted(moments, key=lambda moment: moment["start"])
        overlaps = any(b["start"] < a["end"] - 0.05 for a, b in zip(ordered, ordered[1:]))
        if cfg("studio.batch", "") and (len(moments) < count or overlaps):
            # Keep the picked moments and fill the free time between them, so short
            # or quiet inputs still yield the requested number of distinct cuts.
            moments = fill_moments(moments, series, info["duration"], count, min_len, max_len)

        # Keep only moments that show actual game footage (majority of 3 frames).
        moments = filter_game_moments(moments, source, cfg, work, require_game)
        if not moments:
            warn("nothing to cut: no planned moment shows game footage")
            return []

    log(f"planned {len(moments)} clip(s):")
    for number, moment in enumerate(moments, start=1):
        log(
            f"  {number}. {moment['start']:.1f}-{moment['end']:.1f}s "
            f"({moment['length']:.1f}s) score {moment['score']:.2f} - {moment['reason']}"
            + (f" | hook: {moment['hook']}" if moment.get("hook") else "")
        )

    w = int(cfg("video.width", 1080))
    h = int(cfg("video.height", 1920))
    fps = int(cfg("video.fps", 30))
    card = (
        card_settings(cfg, w, h, ratio)
        if effective_style == "card" and layout == "split"
        else None
    )
    chain = layout_filter(
        layout,
        w,
        h,
        fps,
        box,
        ratio,
        1 if bottom_path else None,
        style=effective_style,
        card=card,
    )
    log(f"layout style: {effective_style}")
    if bottom_path:
        log(f"bottom pane: {bottom_path.name} (looped, muted)")

    # In split mode captions sit on the boundary between the two panes, which is
    # exactly where the reference style puts them (captions.position can move
    # them back to the bottom instead).
    seam = float(split_heights(h, ratio)[0]) if layout == "split" else None
    if seam is not None and do_captions and caption_position == "seam":
        log(f"captions centred on the pane seam (y={seam:.0f})")

    # Attribution is part of the deal, not an option: it goes in the frame and in
    # the description. `url` is only used when the allow-list actually has one.
    credit_text = f"credit {allowed.credit}".strip() if allowed.credit else ""
    # A downloaded source carries its own URL, so the description links the exact
    # video rather than only the channel.
    clip_url = (source_url or "").strip() or allowed.url
    if credit_text and not clip_url:
        warn(
            "allowed_sources[...].url is empty, so the description has no source link "
            '(add "url": "https://..." to that entry)'
        )
    hook_enabled = bool(cfg("hook.enabled", True))

    # Watermark (text goes in the .ass, an image is overlaid) and the effect pool.
    from . import sfx as sfxmod
    from . import watermark as watermarkmod

    wm = watermarkmod.settings(cfg)
    wm_ass = (
        {"text": wm.text, "size": wm.size, "opacity": wm.opacity, "position": wm.position}
        if wm.enabled and wm.text
        else None
    )
    sfx_files = sfxmod.files(cfg) if sfxmod.enabled(cfg) else []

    results: list[dict] = []
    for index, moment in enumerate(moments, start=1):
        start = float(moment["start"])
        length = float(moment.get("length") or 0.0)

        # LLM moments were snapped in plan_moments; the loudness fallback is not.
        if moment.get("llm") is None and info["has_audio"] and whisper_ready:
            try:
                around = transcript
                if around is None:
                    around = _padded_words(source, work, index, start, info["duration"], cfg)
                if around is None:
                    whisper_ready = False
                    warn(
                        "sentence snapping skipped: faster-whisper is not installed "
                        "(pip install faster-whisper)"
                    )
                elif around:
                    was = start
                    finish = start + (length or target)
                    start, finish = snap_window(
                        start, finish, around, info["duration"], min_len, max_len
                    )
                    low, high = moment.get("bounds") or (0.0, info["duration"])
                    if start < low - 0.05 or finish > high + 0.05:
                        start, finish = was, round(was + (length or target), 3)
                    length = round(finish - start, 3)
                    moment.update({"start": start, "end": finish, "length": length})
                    if abs(start - was) > 0.01:
                        log(
                            f"clip {index}: start snapped {was:.1f}s -> {start:.1f}s "
                            f"(sentence boundary, {length:.1f}s clip)"
                        )
            except Exception as exc:  # noqa: BLE001 - snapping is best-effort
                warn(f"clip {index}: could not snap to a sentence boundary ({exc})")

        if length <= 0:
            start, length = fit_window(start, target, info["duration"], min_len, max_len)
            moment.update({"start": start, "end": round(start + length, 3), "length": length})

        words: list[dict] | None = None
        subs: Path | None = None
        if info["has_audio"] and whisper_ready and (do_captions or hook_enabled):
            # Captions get their own per-clip pass with the caption model: the
            # full-video transcript is good enough to find moments, but the
            # on-screen words need better timings.
            audio = work / f"seg_{index:02d}.wav"
            try:
                _extract_audio(source, start, length, audio)
                words = transcribe(audio, cfg=cfg, clip_pass=True)
                if words is None:
                    whisper_ready = False
                    warn(
                        "transcription skipped: faster-whisper is not installed "
                        "(pip install faster-whisper; --captions off + hook.enabled=false skips it)"
                    )
                elif not words:
                    warn(f"clip {index}: no speech found")
            except Exception as exc:  # noqa: BLE001 - captions must not kill the clip
                warn(f"clip {index}: transcription failed ({exc})")

        if not words and transcript and (do_captions or hook_enabled):
            words = slice_words(transcript, start, length)
        # The moment finder already wrote a hook; use it when it passes the same
        # 5-word + grounded checks, and only ask the LLM again when it does not.
        hook = ""
        if forced_hook.strip():
            hook = apply_script(" ".join(forced_hook.split()), script)
            log(f'clip {index}: hook (forced): "{hook}"')
        else:
            planned = str(moment.get("hook") or "").strip()
            if planned and hook_enabled and words:
                said = " ".join(str(word["word"]) for word in words)
                candidate = apply_script(trim_to_hook_words(planned), script)
                if len(candidate.split()) == HOOK_WORDS and hook_grounded(candidate, said):
                    hook = candidate
                    log(f'clip {index}: hook (planned): "{hook}"')
            if not hook and hook_enabled:
                hook = build_hook(words, cfg)
                if hook:
                    log(f'clip {index}: hook: "{hook}"')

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
            sfx_files,
            [(when, 1.0) for when in sfxmod.peak_times(series, start, length, sfxmod.max_per_clip(cfg))],
            hook=bool(hook),
        )

        # The credit is burned in even with --captions off; that flag only turns
        # off the karaoke lines.
        if words or hook or credit_text or wm_ass:
            subs = captions.build_ass(
                words if do_captions else [],
                work / f"subs_{index:02d}.ass",
                cfg,
                seam,
                hook=hook,
                credit=credit_text,
                duration=length,
                watermark=wm_ass,
            )

        out = out_dir / f"{stamp}-{slugify(source.stem, 36)}-clip{index}.mp4"
        render_clip(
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
        )

        if index == 1:
            try:
                at = preview_timestamp(words, length) if do_captions else 0.0
                preview_path = save_layout_preview(out, out_dir, at=at)
                log(f"layout preview: {preview_path}")
            except Exception as exc:  # noqa: BLE001 - a preview must not lose the clip
                warn(f"could not save the layout preview ({exc})")

        meta = build_meta(
            source,
            index,
            words,
            cfg,
            length,
            credit=allowed.credit,
            source_url=clip_url,
            hook=hook,
        )
        meta.update(
            {
                "file": str(out),
                "duration": round(length, 2),
                "source": str(source),
                "start": round(start, 2),
                "layout": layout,
                "style": effective_style,
                "clip_index": index,
                "score": round(float(moment.get("score") or 0.0), 4),
                "reason": str(moment.get("reason") or ""),
                "llm_rank": moment.get("llm"),
                "loudness": moment.get("loudness"),
                # Everything `rerender` needs to rebuild this clip without the LLM
                # or a new moment search. `layout: split` is only usable with a box,
                # so it is recorded even when the box came from auto-detection.
                "channel": allowed.name,
                "facecam": f"{box[0]}:{box[1]}:{box[2]}:{box[3]}" if box else "",
                "split_ratio": ratio,
                "captions": do_captions,
                "caption_words": words or [],
                "look_template": cfg("studio.template", ""),
                "hook_enabled": hook_enabled,
                "bottom": str(bottom_path) if bottom_path else "",
                "watermark": wm.mode,
                "lut": str(lut_path) if lut_path else "",
                "sfx_count": len(effects),
            }
        )
        (out_dir / f"{out.stem}.json").write_text(
            json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        log(f"clip {index}/{len(moments)}: {start:.1f}s +{length:.1f}s [{layout}] -> {out.name}")

        # One line per clip: how much of the spoken time actually has a caption.
        if do_captions:
            coverage = captions.caption_coverage(subs, words or [])
            summary = f"clip {index}: captions cover {coverage:.1f}% of speech seconds"
            if coverage < 70.0:
                warn(summary + " (under 70%)")
            else:
                log(summary)
        else:
            log(f"clip {index}: captions off (0.0% of speech seconds)")

        results.append(meta)

    if not keep_work:
        shutil.rmtree(work, ignore_errors=True)
        log("work files cleaned up")
    return results
