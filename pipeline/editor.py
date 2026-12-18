"""What the clip editor can add to a clip: frames, caption styles, stickers and sounds.

An edit is a plain dict saved in the clip's sidecar under "edit" (see `clean`).
`rerender` turns it into a new version of the clip; the app's preview draws the
same frame PNGs and stickers, so what you see is what is exported.

Frames are drawn here with Pillow as 1080x1920 transparent overlays. Sounds are
made by ffmpeg from plain tones and noise, so none of them belongs to anyone.
Stickers are Noto Emoji images (Apache 2.0, see assets/stickers/LICENSE.txt).
"""

from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STICKERS = ROOT / "assets" / "stickers"
W, H = 1080, 1920
MAX_LENGTH = 180.0  # YouTube Shorts can be up to 3 minutes

LAYOUTS = {
    # name: (layout, style, needs a facecam box)
    "full": ("crop", "plain", False),
    "fit": ("pad", "plain", False),
    "split": ("split", "plain", True),
    "card": ("split", "card", True),
    "bubble": ("crop", "reel", True),
}

FRAMES = {
    "none": "None",
    "vignette": "Vignette",
    "neon": "Neon",
    "glow": "Soft glow",
    "corners": "Camera",
    "bars": "Bars",
    "film": "Film",
    "vhs": "VHS",
    "wanted": "Wanted",
    "polaroid": "Polaroid",
    "gold": "Gold",
    "comic": "Comic",
    "custom": "Your image",
}

# ASS colours are &HAABBGGRR. Each style is a look layered over config.json.
CAPTION_STYLES = {
    "yellow": {"label": "Yellow pop", "spoken": "#ffe600", "pending": "#ffffff", "size": 92, "outline": 8, "shadow": 0, "words": 3},
    "clean": {"label": "Clean white", "spoken": "#ffffff", "pending": "#d6d6d6", "size": 80, "outline": 4, "shadow": 3, "words": 4},
    "neon": {"label": "Neon blue", "spoken": "#38b6ff", "pending": "#ffffff", "size": 90, "outline": 7, "shadow": 0, "words": 3},
    "fire": {"label": "Fire", "spoken": "#ff6a00", "pending": "#ffd166", "size": 94, "outline": 8, "shadow": 0, "words": 3},
    "lime": {"label": "Lime", "spoken": "#a3ff12", "pending": "#ffffff", "size": 90, "outline": 8, "shadow": 0, "words": 3},
    "pink": {"label": "Hot pink", "spoken": "#ff3ea5", "pending": "#ffffff", "size": 90, "outline": 8, "shadow": 0, "words": 3},
    "big": {"label": "Big bold", "spoken": "#ffe600", "pending": "#ffffff", "size": 122, "outline": 11, "shadow": 0, "words": 2},
    "subtitle": {"label": "Subtitle", "spoken": "#ffffff", "pending": "#ffffff", "size": 64, "outline": 3, "shadow": 2, "words": 4},
}
CAPTION_PLACES = {"low": 330, "middle": 820, "high": 1250}

# ffmpeg lavfi sources. Tones and noise only: free to use anywhere.
SOUNDS = {
    # name: (label, lavfi source, extra filters)
    "boom": ("Bass boom", "aevalsrc=0.7*sin(2*PI*(70-35*t)*t)*exp(-3*t):d=1.4", ""),
    "whoosh": ("Whoosh", "anoisesrc=d=0.8:c=pink:a=0.6",
               "highpass=f=500,lowpass=f=6000,afade=t=in:d=0.35,afade=t=out:st=0.4:d=0.4"),
    "ding": ("Ding", "aevalsrc=0.5*sin(2*PI*1320*t)*exp(-4*t)+0.25*sin(2*PI*2640*t)*exp(-6*t):d=1.2", ""),
    "pop": ("Pop", "aevalsrc=0.8*sin(2*PI*(900-6000*t)*t)*exp(-40*t):d=0.2", ""),
    "riser": ("Riser", "aevalsrc=0.35*sin(2*PI*(180+500*t)*t):d=1.6", "afade=t=in:d=1.4,afade=t=out:st=1.45:d=0.15"),
    "drop": ("Drop", "aevalsrc=0.8*sin(2*PI*(400-330*t)*t)*exp(-1.5*t):d=1.5", ""),
    "horn": ("Air horn", "aevalsrc=0.22*(sgn(sin(2*PI*440*t))+sgn(sin(2*PI*554*t))+sgn(sin(2*PI*659*t))):d=0.9",
             "lowpass=f=3500,afade=t=out:st=0.75:d=0.15"),
}

EDIT_KEYS = ("start", "end", "layout", "facecam", "split_ratio", "captions", "caption_style", "caption_place",
             "hook", "hook_text", "hook_seconds", "frame", "frame_color", "stickers", "sounds")


class EditError(ValueError):
    pass


# ------------------------------------------------------------------- the edit


def _colour(value, default: str = "#2f8bff") -> str:
    text = str(value or default).strip()
    return text.lower() if re.fullmatch(r"#[0-9a-fA-F]{6}", text) else default


def sticker_names() -> list[str]:
    return sorted(p.stem.removeprefix("emoji_u") for p in STICKERS.glob("emoji_u*.png"))


def clean(edit: dict, length_limit: float, source_duration: float) -> dict:
    """A checked copy of an edit from the app. Raises EditError with plain words."""
    out: dict = {}
    if not isinstance(edit, dict):
        raise EditError("The edit is not readable.")
    start, end = float(edit.get("start", 0)), float(edit.get("end", 0))
    if not 0 <= start < end <= source_duration + 0.5:
        raise EditError("The trim is outside the video.")
    if end - start < 3:
        raise EditError("A clip must be at least 3 seconds long.")
    if end - start > length_limit:
        raise EditError("A Short can be at most 3 minutes long.")
    out["start"], out["end"] = round(start, 3), round(min(end, source_duration), 3)
    layout = str(edit.get("layout") or "full")
    if layout not in LAYOUTS:
        raise EditError("Pick a layout from the list.")
    out["layout"] = layout
    out["facecam"] = str(edit.get("facecam") or "")
    if LAYOUTS[layout][2] and not re.fullmatch(r"\d+:\d+:\d+:\d+", out["facecam"]):
        raise EditError("This layout needs your facecam. Mark it on the video first.")
    out["split_ratio"] = min(0.6, max(0.25, float(edit.get("split_ratio") or 0.4)))
    out["captions"] = bool(edit.get("captions", True))
    style = str(edit.get("caption_style") or "yellow")
    out["caption_style"] = style if style in CAPTION_STYLES else "yellow"
    place = str(edit.get("caption_place") or "low")
    out["caption_place"] = place if place in (*CAPTION_PLACES, "seam") else "low"
    out["hook"] = bool(edit.get("hook", True))
    out["hook_text"] = " ".join(str(edit.get("hook_text") or "").split())[:60]
    out["hook_seconds"] = min(10.0, max(1.0, float(edit.get("hook_seconds") or 2.5)))
    frame = str(edit.get("frame") or "none")
    out["frame"] = frame if frame in FRAMES else "none"
    out["frame_color"] = _colour(edit.get("frame_color"))
    length = out["end"] - out["start"]
    known = set(sticker_names())
    stickers = []
    for item in (edit.get("stickers") or [])[:12]:
        code = str(item.get("emoji") or "")
        if code not in known:
            continue
        begin = min(max(0.0, float(item.get("from", 0))), length - 0.2)
        finish = min(length, max(begin + 0.2, float(item.get("to", begin + 2))))
        stickers.append({
            "emoji": code, "x": min(1.0, max(0.0, float(item.get("x", 0.5)))),
            "y": min(1.0, max(0.0, float(item.get("y", 0.4)))),
            "size": min(0.6, max(0.08, float(item.get("size", 0.22)))),
            "from": round(begin, 2), "to": round(finish, 2),
        })
    out["stickers"] = stickers
    sounds = []
    for item in (edit.get("sounds") or [])[:10]:
        name = str(item.get("sound") or "")
        if name not in SOUNDS:
            continue
        sounds.append({"sound": name, "at": round(min(max(0.0, float(item.get("at", 0))), length - 0.1), 2),
                       "volume": min(1.0, max(0.1, float(item.get("volume", 0.6))))})
    out["sounds"] = sounds
    return out


def look(edit: dict) -> dict:
    """The caption and hook settings of an edit, as a look for templates.apply_look."""
    style = CAPTION_STYLES[edit.get("caption_style") or "yellow"]

    def ass(hex_colour: str) -> str:
        r, g, b = hex_colour[1:3], hex_colour[3:5], hex_colour[5:7]
        return f"&H00{b}{g}{r}".upper().replace("&H00", "&H00", 1)

    place = edit.get("caption_place") or "low"
    return {
        "captions": {"enabled": bool(edit.get("captions", True)),
                     "position": "seam" if place == "seam" else "bottom"},
        "caption": {"size": style["size"], "spoken_color": ass(style["spoken"]),
                    "pending_color": ass(style["pending"]), "outline": style["outline"], "shadow": style["shadow"],
                    "margin_v": CAPTION_PLACES.get(place, 330)},
        "words_per_caption": style["words"],
        "hook": {"enabled": bool(edit.get("hook", True)), "seconds": float(edit.get("hook_seconds") or 2.5)},
    }


# ------------------------------------------------------------------- stickers


def sticker_path(code: str) -> Path:
    path = STICKERS / f"emoji_u{code}.png"
    if not re.fullmatch(r"[0-9a-f]{4,6}", code) or not path.is_file():
        raise EditError("That sticker is not available.")
    return path


def sticker_overlays(edit: dict) -> list[dict]:
    """Stickers as overlay boxes in 1080x1920 pixels, for render_clip."""
    out = []
    for item in edit.get("stickers") or []:
        size = int(round(item["size"] * W))
        size -= size % 2
        x = int(round(item["x"] * W - size / 2))
        y = int(round(item["y"] * H - size / 2))
        out.append({"path": sticker_path(item["emoji"]), "x": x, "y": y, "w": size, "from": item["from"], "to": item["to"]})
    return out


# ---------------------------------------------------------------------- sounds


def sound_file(name: str, folder: Path) -> Path:
    """The effect as a wav, made once by ffmpeg and kept."""
    if name not in SOUNDS:
        raise EditError("That sound is not available.")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.wav"
    if not path.is_file():
        _, source, filters = SOUNDS[name]
        args = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", source]
        if filters:
            args += ["-af", filters]
        args += ["-ar", "48000", "-ac", "2", str(path)]
        subprocess.run(args, check=True, capture_output=True, timeout=60)
    return path


def sound_effects(edit: dict, folder: Path) -> list[dict]:
    return [{"path": sound_file(item["sound"], folder), "at": item["at"], "volume": item["volume"]}
            for item in edit.get("sounds") or []]


# ---------------------------------------------------------------------- frames


def _font(size: int, kind: str = "bold"):
    from PIL import ImageFont

    names = {
        "bold": ["impact.ttf", "Impact.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"],
        "mono": ["consola.ttf", "DejaVuSansMono-Bold.ttf", "LiberationMono-Bold.ttf", "cour.ttf"],
        "serif": ["georgiab.ttf", "DejaVuSerif-Bold.ttf", "LiberationSerif-Bold.ttf"],
    }[kind]
    folders = [Path("C:/Windows/Fonts"), Path("/usr/share/fonts/truetype/dejavu"),
               Path("/usr/share/fonts/truetype/liberation"), Path("/usr/share/fonts/TTF"), Path("/Library/Fonts")]
    for folder in folders:
        for name in names:
            path = folder / name
            if path.is_file():
                return ImageFont.truetype(str(path), size)
    return ImageFont.load_default(size)


def _rgb(hex_colour: str) -> tuple[int, int, int]:
    return tuple(int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]


def _border(size: int, inset: int, width: int, colour, radius: int = 0):
    from PIL import Image, ImageDraw

    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(
        (inset, inset, W - 1 - inset, H - 1 - inset), radius=radius, outline=colour, width=width)
    return layer


def _text(draw, xy, text, font, fill, anchor="mm", stroke=0, stroke_fill=(0, 0, 0, 255)):
    draw.text(xy, text, font=font, fill=fill, anchor=anchor, stroke_width=stroke, stroke_fill=stroke_fill)


def frame_image(name: str, colour: str = "#2f8bff", custom: Path | None = None):
    """The frame as a 1080x1920 RGBA Pillow image, or None for no frame."""
    from PIL import Image, ImageDraw, ImageFilter

    colour = _colour(colour)
    rgb = _rgb(colour)
    if name == "none":
        return None
    if name == "custom":
        if not custom or not custom.is_file():
            raise EditError("Choose your frame image first.")
        image = Image.open(custom)
        image.load()
        return image.convert("RGBA").resize((W, H), Image.LANCZOS)

    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    if name == "vignette":
        small = Image.new("L", (W // 8, H // 8), 0)
        px = small.load()
        for y in range(small.height):
            for x in range(small.width):
                dx, dy = (x / small.width - 0.5) * 2, (y / small.height - 0.5) * 2
                d = math.sqrt(dx * dx * 0.9 + dy * dy * 0.75)
                px[x, y] = int(max(0.0, min(1.0, (d - 0.55) / 0.6)) ** 1.6 * 215)
        alpha = small.resize((W, H), Image.BICUBIC).filter(ImageFilter.GaussianBlur(12))
        img = Image.new("RGBA", (W, H), (0, 0, 0, 255))
        img.putalpha(alpha)
    elif name == "neon":
        halo = _border(0, 30, 30, rgb + (255,), radius=56).filter(ImageFilter.GaussianBlur(26))
        img = Image.alpha_composite(img, halo)
        img = Image.alpha_composite(img, halo)
        img = Image.alpha_composite(img, _border(0, 30, 14, rgb + (255,), radius=56))
        img = Image.alpha_composite(img, _border(0, 34, 5, (255, 255, 255, 230), radius=52))
    elif name == "glow":
        halo = _border(0, 26, 50, rgb + (255,), radius=56).filter(ImageFilter.GaussianBlur(38))
        img = Image.alpha_composite(img, halo)
    elif name == "corners":
        length, thick, m = 150, 12, 70
        white = (255, 255, 255, 235)
        for cx, cy, sx, sy in ((m, m, 1, 1), (W - m, m, -1, 1), (m, H - m, 1, -1), (W - m, H - m, -1, -1)):
            x2, y2 = cx + sx * length, cy + sy * length
            draw.rectangle((min(cx, x2), min(cy, cy + sy * thick), max(cx, x2), max(cy, cy + sy * thick)), fill=white)
            draw.rectangle((min(cx, cx + sx * thick), min(cy, y2), max(cx, cx + sx * thick), max(cy, y2)), fill=white)
        draw.ellipse((m + 40, m + 48, m + 72, m + 80), fill=(255, 45, 45, 255))
        _text(draw, (m + 86, m + 64), "REC", _font(46), white, anchor="lm")
    elif name == "bars":
        bar = 170
        draw.rectangle((0, 0, W, bar), fill=rgb + (255,))
        draw.rectangle((0, H - bar, W, H), fill=rgb + (255,))
    elif name == "film":
        strip = 78
        for left in (0, W - strip):
            draw.rectangle((left, 0, left + strip, H), fill=(10, 10, 12, 255))
            for top in range(18, H, 96):
                draw.rounded_rectangle((left + 20, top, left + strip - 20, top + 56), radius=8, fill=(0, 0, 0, 0))
    elif name == "vhs":
        for y in range(0, H, 6):
            draw.line((0, y, W, y), fill=(0, 0, 0, 34), width=2)
        mono = _font(60, "mono")
        _text(draw, (80, 150), "PLAY", mono, (255, 255, 255, 235), "lm", 3)
        right = 80 + mono.getbbox("PLAY ")[2]
        draw.polygon([(right, 124), (right, 176), (right + 44, 150)], fill=(255, 255, 255, 235),
                     outline=(0, 0, 0, 255), width=3)
        _text(draw, (W - 80, 150), "SP", mono, (255, 255, 255, 235), "rm", 3)
        _text(draw, (80, H - 360), "AM 12:00", mono, (255, 255, 255, 220), "lm", 3)
    elif name == "wanted":
        paper = (214, 182, 126, 255)
        band, side = 260, 46
        draw.rectangle((0, 0, W, band), fill=paper)
        draw.rectangle((0, H - band, W, H), fill=paper)
        draw.rectangle((0, 0, side, H), fill=paper)
        draw.rectangle((W - side, 0, W, H), fill=paper)
        draw.rectangle((side, band, W - side, H - band), outline=(70, 42, 18, 255), width=8)
        _text(draw, (W // 2, 140), "WANTED", _font(170, "serif"), (70, 42, 18, 255))
        _text(draw, (W // 2, H - 135), "DEAD OR ALIVE", _font(96, "serif"), (70, 42, 18, 255))
    elif name == "polaroid":
        white = (250, 250, 247, 255)
        draw.rectangle((0, 0, W, 60), fill=white)
        draw.rectangle((0, 0, 60, H), fill=white)
        draw.rectangle((W - 60, 0, W, H), fill=white)
        draw.rectangle((0, H - 300, W, H), fill=white)
    elif name == "gold":
        for i in range(30):
            shade = int(150 + 80 * math.sin(i / 30 * math.pi))
            draw.rectangle((i, i, W - 1 - i, H - 1 - i), outline=(255, shade, 40 + i * 2, 255))
        img = Image.alpha_composite(img, _border(0, 30, 3, (120, 80, 10, 255)))
    elif name == "comic":
        draw.rectangle((0, 0, W - 1, H - 1), outline=(0, 0, 0, 255), width=30)
        draw.rectangle((30, 30, W - 31, H - 31), outline=(255, 255, 255, 255), width=10)
        for cx, cy in ((W - 40, 40), (40, H - 40)):
            for r in range(0, 260, 26):
                for a in range(0, 360, 14):
                    x = cx + (r * math.cos(math.radians(a)) if cx < W / 2 else -abs(r * math.cos(math.radians(a))))
                    y = cy + (abs(r * math.sin(math.radians(a))) if cy < H / 2 else -abs(r * math.sin(math.radians(a))))
                    dot = max(1, 9 - r // 30)
                    draw.ellipse((x - dot, y - dot, x + dot, y + dot), fill=rgb + (200,))
    return img


def frame_file(name: str, colour: str, folder: Path, custom: Path | None = None) -> Path | None:
    """The frame as a PNG in `folder` (cached by name and colour), or None."""
    if name == "none":
        return None
    folder.mkdir(parents=True, exist_ok=True)
    if name == "custom":
        stamp = int(custom.stat().st_mtime) if custom and custom.is_file() else 0
        path = folder / f"custom-{stamp}.png"
    else:
        path = folder / f"{name}-{_colour(colour)[1:]}.png"
    if not path.is_file():
        image = frame_image(name, colour, custom)
        if image is None:
            return None
        image.save(path, optimize=True)
    return path
