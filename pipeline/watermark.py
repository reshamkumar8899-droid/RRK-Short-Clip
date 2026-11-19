"""Where the watermark may sit, and how it is drawn.

A watermark is only useful if it does not fight the rest of the frame. The hook
owns the top band, the karaoke captions own the pane seam, and the credit owns a
line near the bottom, so the requested corner is only a preference: `place()`
slides the box by the smallest distance that clears those bands and clamps it
inside the frame. If the preferred corner cannot be cleared, the next corner is
tried, so a watermark can never land on top of the text the edit spec protects.

Text watermarks are drawn by libass (the .ass file already burned for the hook,
captions and credit), on layer -1, so they are painted before every other
overlay. Image watermarks go through ffmpeg's `overlay` filter, also before the
`ass` burn, for the same reason.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .util import log, warn

POSITIONS = (
    "top-left",
    "top-center",
    "top-right",
    "bottom-left",
    "bottom-center",
    "bottom-right",
    "center",
)
MARGIN = 24  # never closer to an edge than this
GAP = 8  # clearance kept around every reserved band
ALPHA_MIN, ALPHA_MAX = 0.0, 1.0
SIZE_MIN, SIZE_MAX = 8, 200


@dataclass
class Settings:
    """The resolved `watermark` config block."""

    enabled: bool = False
    text: str = ""
    image: Path | None = None
    position: str = "top-right"
    opacity: float = 0.6
    size: int = 28

    @property
    def mode(self) -> str:
        if not self.enabled:
            return "off"
        return "image" if self.image else "text"


@dataclass
class Placement:
    x: int
    y: int
    w: int
    h: int
    position: str
    clear: bool  # False only when no candidate corner could clear every band


def settings(cfg) -> Settings:
    """Read and sanitise the `watermark` block. Never raises: a bad block is off."""
    if not bool(cfg("watermark.enabled", False)):
        return Settings()

    text = str(cfg("watermark.text", "") or "").strip()
    position = str(cfg("watermark.position", "top-right") or "top-right").strip().lower()
    if position not in POSITIONS:
        warn(f"watermark.position {position!r} is not one of {', '.join(POSITIONS)}; using top-right")
        position = "top-right"

    try:
        opacity = float(cfg("watermark.opacity", 0.6))
    except (TypeError, ValueError):
        opacity = 0.6
    try:
        size = int(cfg("watermark.size", 28))
    except (TypeError, ValueError):
        size = 28

    image = _image_path(cfg, str(cfg("watermark.image", "") or "").strip())
    if not text and not image:
        warn(
            "watermark.enabled is true but neither watermark.text nor watermark.image is set - "
            "skipping the watermark"
        )
        return Settings()

    return Settings(
        enabled=True,
        text=text,
        image=image,
        position=position,
        opacity=min(ALPHA_MAX, max(ALPHA_MIN, opacity)),
        size=min(SIZE_MAX, max(SIZE_MIN, size)),
    )


def _image_path(cfg, name: str) -> Path | None:
    """Resolve an image name inside assets/watermark. Traversal is refused."""
    if not name:
        return None
    candidate = Path(name)
    if candidate.is_absolute() or ".." in candidate.parts:
        warn(f"watermark.image {name!r} must be a file name inside assets/watermark - ignoring it")
        return None
    folder = cfg.dir("paths.assets", "assets") / "watermark"
    path = folder / candidate
    if not path.exists():
        warn(f"watermark.image {path} does not exist - skipping the image watermark")
        return None
    return path


def text_box(text: str, size: int) -> tuple[int, int]:
    """Rough box for one line of text (Arial Black-ish advances)."""
    width = 0
    for ch in str(text):
        if ch == " " or ch in ",.'!|:;":
            width += 0.30
        elif ch.isupper() or ch.isdigit():
            width += 0.72
        else:
            width += 0.60
    return max(1, int(round(width * size))), int(round(size * 1.30))


def reserved_bands(
    w: int,
    h: int,
    cfg,
    seam: float | None = None,
    hook_on: bool = False,
    caption_on: bool = True,
    credit_on: bool = True,
    caption_size: int | None = None,
) -> list[tuple[int, int, int, int]]:
    """Rectangles the watermark must not cover: (x0, y0, x1, y1), frame pixels."""
    bands: list[tuple[int, int, int, int]] = []

    if hook_on:
        pane = float(seam) if seam else h * 0.5
        bottom = int(round(pane * float(cfg("hook.max_bottom_ratio", 0.35))))
        # The hook box is centred and can use most of the width, so reserve the band.
        bands.append((0, 0, w, max(int(cfg("hook.y", 170)), bottom) + GAP))

    if caption_on:
        size = int(caption_size if caption_size is not None else cfg("caption.size", 88))
        half = int(size * 0.85)
        centre = int(round(seam)) if seam else h - int(cfg("caption.margin_v", 420))
        bands.append((0, centre - half, w, centre + half))

    if credit_on:
        centre = h - int(cfg("credit.margin_v", 320))
        bands.append((0, centre - 50, w, centre + 50))

    return bands


def _anchor(position: str, w: int, h: int, bw: int, bh: int, margin: int) -> tuple[int, int]:
    left = margin
    right = w - margin - bw
    top = margin
    bottom = h - margin - bh
    if position == "top-left":
        return left, top
    if position == "top-center":
        return (w - bw) // 2, top
    if position == "top-right":
        return right, top
    if position == "bottom-left":
        return left, bottom
    if position == "bottom-center":
        return (w - bw) // 2, bottom
    if position == "bottom-right":
        return right, bottom
    return (w - bw) // 2, (h - bh) // 2


def _overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> int:
    x0, y0, x1, y1 = a
    bx0, by0, bx1, by1 = b
    dx = min(x1, bx1) - max(x0, bx0)
    dy = min(y1, by1) - max(y0, by0)
    return dx * dy if dx > 0 and dy > 0 else 0


def _clamp(value: int, low: int, high: int) -> int:
    if high < low:
        return low
    return min(high, max(low, value))


def place(
    w: int,
    h: int,
    bw: int,
    bh: int,
    position: str = "top-right",
    reserved: list[tuple[int, int, int, int]] | None = None,
    margin: int = MARGIN,
) -> Placement:
    """A rect that is inside the frame and clears every reserved band if possible."""
    reserved = reserved or []
    order = [position] + [p for p in POSITIONS if p != position]
    best: Placement | None = None
    best_overlap = None

    for candidate in order:
        x, y = _anchor(candidate, w, h, bw, bh, margin)
        x = _clamp(x, margin, w - margin - bw)
        y = _clamp(y, margin, h - margin - bh)

        # Slide by the smallest move that clears each band. Vertical moves are
        # preferred; a horizontal nudge is the fallback. Two passes settle bands
        # that overlap each other.
        for _ in range(2):
            for band in reserved:
                rect = (x, y, x + bw, y + bh)
                if not _overlap(rect, band):
                    continue
                bx0, by0, bx1, by1 = band
                moves: list[tuple[int, int]] = []  # (delta, axis)
                down = by1 + GAP - y
                if down > 0 and y + down + bh <= h - margin:
                    moves.append((down, 1))
                up = y + bh - (by0 - GAP)
                if up > 0 and y - up >= margin:
                    moves.append((-up, 1))
                right = bx1 + GAP - x
                if right > 0 and x + right + bw <= w - margin:
                    moves.append((right, 0))
                left = x + bw - (bx0 - GAP)
                if left > 0 and x - left >= margin:
                    moves.append((-left, 0))
                if not moves:
                    continue
                delta, axis = min(moves, key=lambda move: abs(move[0]))
                if axis == 1:
                    y += delta
                else:
                    x += delta

        rect = (x, y, x + bw, y + bh)
        total = sum(_overlap(rect, band) for band in reserved)
        if total == 0:
            return Placement(x, y, bw, bh, candidate, True)
        if best is None or total < best_overlap:
            best, best_overlap = Placement(x, y, bw, bh, candidate, False), total

    if best is None:
        return Placement(margin, margin, bw, bh, position, False)
    return best


def spot_for(
    cfg,
    w: int,
    h: int,
    *,
    seam: float | None = None,
    hook_on: bool = False,
    caption_on: bool = True,
    credit_on: bool = True,
    caption_size: int | None = None,
) -> Placement:
    """Place the configured watermark in a frame with these overlays."""
    conf = settings(cfg)
    if not conf.enabled:
        return Placement(0, 0, 0, 0, "off", True)
    if conf.image:
        bw = bh = conf.size
    else:
        bw, bh = text_box(conf.text, conf.size)
    bands = reserved_bands(
        w, h, cfg, seam=seam, hook_on=hook_on, caption_on=caption_on, credit_on=credit_on,
        caption_size=caption_size,
    )
    placed = place(w, h, bw, bh, conf.position, bands)
    if not placed.clear:
        warn("watermark: no corner cleared the hook/caption/credit bands; using the least overlap")
    return placed


def alpha(opacity: float) -> str:
    """ASS alpha override for an opacity in 0..1 (&H00 is opaque, &HFF invisible)."""
    value = int(round((1.0 - min(1.0, max(0.0, float(opacity)))) * 255))
    return f"&H{value:02X}"


def overlay_filter(
    cfg,
    image: Path,
    placed: Placement,
    base_label: str = "[vout]",
    input_index: int = 1,
) -> tuple[list[str], str]:
    """(extra ffmpeg inputs, filter chain) that lays the PNG over `base_label`."""
    conf = settings(cfg)
    scale = f"scale=-1:{max(1, placed.h)}"
    opacity = f"colorchannelmixer=aa={conf.opacity:.3f}"
    chain = (
        f"[{input_index}:v]{scale},format=rgba,{opacity}[wm];"
        f"{base_label}[wm]overlay={placed.x}:{placed.y}:format=auto[vwm]"
    )
    return ["-i", str(image)], chain


def preview_frame(cfg, out: Path, size: tuple[int, int] = (1080, 1920)) -> Path:
    """Render one frame showing hook, captions, credit and watermark together.

    Used as a visual check (`work/watermark-check.png`); it renders a synthetic
    colour clip, so it needs no source video and no network.
    """
    import tempfile

    from . import captions
    from .util import ffmpeg

    conf = settings(cfg)
    if not conf.enabled:
        raise RuntimeError("watermark.enabled is false - enable it to render a preview")

    w, h = size
    seam = float(int(h * float(cfg("split_ratio", 0.45))) // 2 * 2)
    credit = "credit @example"
    words = [
        {"word": "this", "start": 0.30, "end": 0.55},
        {"word": "is", "start": 0.55, "end": 0.70},
        {"word": "a", "start": 0.70, "end": 0.80},
        {"word": "watermark", "start": 0.80, "end": 1.20},
    ]
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        ass = captions.build_ass(
            words,
            work / "preview.ass",
            cfg,
            seam=seam,
            hook="five word hook sits here",
            credit=credit,
            duration=2.0,
            watermark={
                "text": conf.text,
                "size": conf.size,
                "opacity": conf.opacity,
                "position": conf.position,
            },
        )
        clip = work / "preview.mp4"
        ffmpeg(
            [
                "-f",
                "lavfi",
                "-i",
                f"color=c=0x14304A:s={w}x{h}:r=30:d=2",
                "-vf",
                f"ass={ass.name}",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-pix_fmt",
                "yuv420p",
                str(clip),
            ],
            cwd=work,
        )
        out.parent.mkdir(parents=True, exist_ok=True)
        ffmpeg(["-ss", "1.0", "-i", str(clip), "-frames:v", "1", str(out)])
    log(f"watermark preview: {out}")
    return out
