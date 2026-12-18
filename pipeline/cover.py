"""Cover maker: a 1080x1920 picture for a Short, drawn with Pillow.

A cover is a frame of the clip (or the same moment without captions), a big headline in one of the
styles below, and an optional emoji. `clean` checks what the app sends, `render` draws it. Rendering
needs no ffmpeg, so the self-test can draw every style on a made-up picture.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from pipeline import editor

W, H = 1080, 1920
FONTS = Path(__file__).resolve().parent.parent / "assets" / "fonts"
MAX_TEXT = 70

# id -> (label, font, upper case, base size)
STYLES: dict[str, tuple[str, str, bool, int]] = {
    "punch": ("Punch", "anton", True, 200),
    "sunset": ("Sunset", "wide", True, 155),
    "boxed": ("Boxed", "archivo", True, 160),
    "comic": ("Comic", "bangers", True, 190),
    "news": ("Must see", "anton", True, 190),
    "neon": ("Neon", "wide", True, 150),
    "gold": ("Gold", "anton", True, 200),
    "retro": ("Retro", "wide", True, 150),
    "tape": ("Tape", "anton", True, 185),
    "clean": ("Clean", "archivo", False, 145),
}
PLACES = ("top", "middle", "bottom")
HIGHLIGHT = {
    "punch": "#ffd400", "sunset": "#2b0a3d", "boxed": "#e8103a", "comic": "#ff3b30", "news": "#ffd400",
    "neon": "#ff4fd8", "gold": "#ffffff", "retro": "#ffe14d", "tape": "#e8103a", "clean": "#ffd84d",
}
IDEAS = [
    "Wait for it...", "Nobody expected this", "Did that just happen?", "How is this real?",
    "This went wrong fast", "Watch till the end", "The best part", "Hardest moment ever",
]


class CoverError(ValueError):
    """A cover the app sent that can't be drawn."""


# ---------------------------------------------------------------------- what the app sends


def _plain(text: str) -> str:
    """Words only: no hashtags, emoji or doubled spaces (emoji go in the sticker, fonts can't draw them)."""
    text = re.sub(r"#\w+", " ", str(text or ""))
    text = "".join(ch for ch in text if ord(ch) < 0x2190 or 0x2E80 <= ord(ch) < 0xD800)
    return re.sub(r"\s+", " ", text).strip()


def default(meta: dict, has_source: bool) -> dict:
    duration = float(meta.get("duration") or 0)
    text = _plain(meta.get("hook") or "") or " ".join(_plain(meta.get("title") or "").split()[:5])
    words = text.split()
    return {
        "picture": "clean" if has_source else "clip", "at": round(duration * 0.45, 2), "zoom": 1.0,
        "text": text[:MAX_TEXT], "highlight": len(words) - 1 if len(words) > 1 else -1,
        "style": "punch", "place": "top", "size": 1.0, "emoji": "", "pop": True,
    }


def suggestions(meta: dict) -> list[str]:
    title = _plain(meta.get("title") or "")
    found = [_plain(meta.get("hook") or ""), " ".join(title.split()[:4]), " ".join(title.split()[:6]), title]
    seen, out = set(), []
    for text in [*found, *IDEAS]:
        text = text.strip(" .,:;-")[:MAX_TEXT] if text not in IDEAS else text
        if text and text.lower() not in seen:
            seen.add(text.lower())
            out.append(text)
    return out[:10]


def clean(raw: dict, duration: float, has_source: bool) -> dict:
    if not isinstance(raw, dict):
        raise CoverError("The cover is not readable. Reload the cover maker.")
    try:
        text = _plain(raw.get("text", ""))[:MAX_TEXT]
        picture = raw.get("picture") if raw.get("picture") in ("clip", "clean") else "clip"
        emoji = str(raw.get("emoji") or "")
        cover = {
            "picture": picture if has_source or picture == "clip" else "clip",
            "at": round(min(max(0.0, float(raw.get("at", 0))), max(0.0, duration - 0.05)), 2),
            "zoom": round(min(1.6, max(1.0, float(raw.get("zoom", 1)))), 2),
            "text": text,
            "highlight": min(max(-1, int(raw.get("highlight", -1))), len(text.split()) - 1),
            "style": raw.get("style") if raw.get("style") in STYLES else "punch",
            "place": raw.get("place") if raw.get("place") in PLACES else "top",
            "size": round(min(1.3, max(0.7, float(raw.get("size", 1)))), 2),
            "emoji": emoji if emoji in editor.sticker_names() else "",
            "pop": bool(raw.get("pop", True)),
        }
    except (TypeError, ValueError):
        raise CoverError("Some of the cover is not readable. Reload the cover maker.") from None
    return cover


# ---------------------------------------------------------------------- drawing


def _rgb(hex_colour: str) -> tuple[int, int, int]:
    return editor._rgb(hex_colour)


def _latin(text: str) -> bool:
    return all(ord(ch) < 0x0250 or 0x2000 <= ord(ch) < 0x2070 for ch in text)


@lru_cache(maxsize=64)
def _font(kind: str, size: int, latin: bool = True):
    from PIL import ImageFont

    if not latin:  # Hindi and other scripts: a system font that has them, never empty boxes
        for path in (Path("C:/Windows/Fonts/Nirmala.ttc"), Path("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf")):
            if path.is_file():
                try:
                    return ImageFont.truetype(str(path), size, index=1 if path.suffix == ".ttc" else 0)
                except OSError:
                    return ImageFont.truetype(str(path), size)
        return editor._font(size)
    file = {"anton": "Anton-Regular.ttf", "bangers": "Bangers-Regular.ttf"}.get(kind, "Archivo-Variable.ttf")
    try:
        font = ImageFont.truetype(str(FONTS / file), size)
    except OSError:
        return editor._font(size)
    if file.startswith("Archivo"):
        try:  # axes are weight, width
            font.set_variation_by_axes([900, 125] if kind == "wide" else [850, 100])
        except (OSError, ValueError):
            pass
    return font


def _picture(image, zoom: float, pop: bool):
    from PIL import ImageEnhance, ImageOps

    image = ImageOps.fit(image.convert("RGB"), (W, H), method=3)
    if zoom > 1.0:
        w, h = int(W / zoom), int(H / zoom)
        image = image.crop(((W - w) // 2, (H - h) // 2, (W - w) // 2 + w, (H - h) // 2 + h)).resize((W, H), 3)
    if pop:
        image = ImageEnhance.Color(image).enhance(1.25)
        image = ImageEnhance.Contrast(image).enhance(1.1)
        image = ImageEnhance.Sharpness(image).enhance(1.4)
    return image


def _wrap(words: list[str], font, width: float) -> list[list[int]]:
    """Word indexes per line, greedy, never splitting a word."""
    lines: list[list[int]] = []
    space = font.getlength(" ")
    current: list[int] = []
    used = 0.0
    for i, word in enumerate(words):
        length = font.getlength(word)
        if current and used + space + length > width:
            lines.append(current)
            current, used = [], 0.0
        used += (space if current else 0) + length
        current.append(i)
    if current:
        lines.append(current)
    return lines


def _fit(words: list[str], kind: str, base: int, latin: bool, width: float, max_h: float):
    size = base
    while True:
        font = _font(kind, size, latin)
        lines = _wrap(words, font, width)
        cap = -font.getbbox("H", anchor="ls")[1]
        step = int(cap * 1.3)
        widest = max(sum(font.getlength(words[i]) for i in line) + font.getlength(" ") * (len(line) - 1)
                     for line in lines)
        if size <= 40 or (len(lines) <= 4 and step * len(lines) <= max_h and widest <= width):
            return font, lines, cap, step
        size = int(size * 0.92)


def _shadow(layer, radius: int, opacity: int, offset: tuple[int, int]):
    from PIL import Image, ImageFilter

    alpha = layer.getchannel("A").point(lambda a: a * opacity // 255)
    shade = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    shade.putalpha(alpha)
    shade = shade.filter(ImageFilter.GaussianBlur(radius)) if radius else shade
    out = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    out.alpha_composite(shade, offset)
    out.alpha_composite(layer)
    return out


def _glow(layer, colour: str, radius: int):
    from PIL import Image, ImageFilter

    tint = Image.new("RGBA", layer.size, (*_rgb(colour), 0))
    tint.putalpha(layer.getchannel("A"))
    blur = tint.filter(ImageFilter.GaussianBlur(radius))
    out = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    for _ in range(3):
        out.alpha_composite(blur)
    out.alpha_composite(tint.filter(ImageFilter.GaussianBlur(radius // 3)))
    out.alpha_composite(layer)
    return out


def _headline(cover: dict):
    """The headline as a transparent layer as wide as the cover, already styled and tilted."""
    from PIL import Image, ImageDraw

    style = cover["style"]
    _label, kind, upper, base = STYLES[style]
    text = cover["text"].upper() if upper else cover["text"]
    words = text.split()
    if not words:
        return None
    latin = _latin(text)
    boxed = style in ("boxed", "news", "tape", "sunset")
    width = W * (0.78 if boxed else 0.88)
    font, lines, cap, step = _fit(words, kind, int(base * cover["size"]), latin, width, H * 0.4)
    stroke = {"punch": max(6, cap // 9), "comic": max(6, cap // 8), "gold": max(5, cap // 11),
              "news": 0, "tape": 0, "boxed": 0, "sunset": 0, "neon": 0, "retro": 0, "clean": 0}[style]
    pad_y = int(cap * 0.45)
    tag = int(cap * 0.62) if style == "news" else 0
    height = step * len(lines) + pad_y * 2 + tag + int(cap * 0.4)
    layer = Image.new("RGBA", (W, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    space = font.getlength(" ")
    hi = cover["highlight"]
    accent = HIGHLIGHT[style]
    ink = {"boxed": "#121212", "tape": "#121212", "comic": "#ffe14d"}.get(style, "#ffffff")

    if style == "news":
        label_font = _font("wide", max(24, int(cap * 0.42)))
        label = "MUST SEE"
        lw = label_font.getlength(label) + cap * 0.6
        x0 = (W - lw) / 2
        draw.rounded_rectangle((x0, pad_y - tag * 0.2, x0 + lw, pad_y + tag * 0.75), radius=8, fill="#e8103a")
        draw.text((W / 2, pad_y + tag * 0.28), label, font=label_font, fill="#ffffff", anchor="mm")

    gradient_mask = Image.new("L", layer.size, 0) if style == "gold" else None
    gradient_draw = ImageDraw.Draw(gradient_mask) if gradient_mask else None
    for row, line in enumerate(lines):
        line_w = sum(font.getlength(words[i]) for i in line) + space * (len(line) - 1)
        x = (W - line_w) / 2
        base_y = pad_y + tag + cap + row * step
        if boxed:
            pad = cap * 0.28
            fill = {"boxed": "#ffffff", "news": "#121212", "tape": "#ffd400", "sunset": None}[style]
            if fill:
                box = (x - pad, base_y - cap - pad * 0.8, x + line_w + pad, base_y + pad * 0.8)
                if style == "tape":
                    _tape(draw, box, fill, row)
                else:
                    draw.rounded_rectangle(box, radius=int(cap * 0.16), fill=fill)
        for i in line:
            colour = accent if i == hi else ink
            if gradient_draw is not None and i != hi:
                gradient_draw.text((x, base_y), words[i], font=font, fill=255, anchor="ls")
                if stroke:
                    draw.text((x, base_y), words[i], font=font, fill="#3a2200", anchor="ls",
                              stroke_width=stroke, stroke_fill="#3a2200")
            else:
                draw.text((x, base_y), words[i], font=font, fill=colour, anchor="ls",
                          stroke_width=stroke, stroke_fill="#000000" if style != "gold" else "#3a2200")
            x += font.getlength(words[i]) + space

    if gradient_mask is not None:
        gold = Image.new("RGBA", layer.size)
        gdraw = ImageDraw.Draw(gold)
        for y in range(height):
            t = y / max(1, height - 1)
            top, mid, low = (255, 241, 168), (240, 180, 0), (179, 116, 0)
            a, b, u = (top, mid, t * 2) if t < 0.5 else (mid, low, t * 2 - 1)
            gdraw.line(((0, y), (W, y)), fill=tuple(int(a[k] + (b[k] - a[k]) * u) for k in range(3)))
        layer.paste(gold, (0, 0), gradient_mask)

    if style == "sunset":
        band = Image.new("RGBA", layer.size, (0, 0, 0, 0))
        bdraw = ImageDraw.Draw(band)
        x0, x1 = W * 0.06, W * 0.94
        for x in range(int(x0), int(x1)):
            t = (x - x0) / (x1 - x0)
            colour = tuple(int(a + (b - a) * t) for a, b in zip((255, 122, 26), (255, 42, 95)))
            bdraw.line(((x, pad_y * 0.4), (x, height - pad_y * 0.2)), fill=(*colour, 255))
        mask = Image.new("L", layer.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((x0, pad_y * 0.4, x1, height - pad_y * 0.2), radius=int(cap * 0.35), fill=255)
        band.putalpha(mask)
        band.alpha_composite(layer)
        layer = _shadow(band, 18, 150, (0, 14))
    elif style == "neon":
        layer = _glow(layer, "#1fd1ff", max(10, cap // 4))
    elif style == "retro":
        out = Image.new("RGBA", layer.size, (0, 0, 0, 0))
        for colour, shift in (("#1fd1ff", 18), ("#ff2a5f", 9)):
            tint = Image.new("RGBA", layer.size, (*_rgb(colour), 0))
            tint.putalpha(layer.getchannel("A"))
            out.alpha_composite(tint, (shift, shift))
        out.alpha_composite(layer)
        layer = out
    elif style == "comic":
        layer = _shadow(layer, 0, 255, (10, 12))
    elif style == "clean":
        layer = _shadow(layer, 14, 200, (0, 6))
    else:
        layer = _shadow(layer, 16, 170, (0, 10))

    tilt = {"punch": 3, "comic": 4, "boxed": 2, "tape": 3, "sunset": 2, "news": 0}.get(style, 0)
    if tilt:
        layer = layer.rotate(tilt, resample=3, expand=True)
    return layer


def _tape(draw, box, fill, row):
    """A strip of tape with zigzag ends."""
    x0, y0, x1, y1 = box
    teeth, out = 6, []
    for k in range(teeth + 1):
        out.append((x1 + (10 if k % 2 else 0), y0 + (y1 - y0) * k / teeth))
    for k in range(teeth, -1, -1):
        out.append((x0 - (10 if k % 2 == row % 2 else 0), y0 + (y1 - y0) * k / teeth))
    draw.polygon(out, fill=fill)


def render(picture, cover: dict, emoji_file: Path | None = None):
    """The finished cover as an RGB 1080x1920 image."""
    from PIL import Image, ImageDraw

    image = _picture(picture, cover["zoom"], cover["pop"]).convert("RGBA")
    style, place = cover["style"], cover["place"]
    headline = _headline(cover)
    block_h = headline.height if headline else 0
    top = {"top": int(H * 0.09), "middle": (H - block_h) // 2, "bottom": H - block_h - int(H * 0.13)}[place]

    if style in ("clean", "neon", "gold") and headline:  # darken behind the words so they read on any picture
        shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        sdraw = ImageDraw.Draw(shade)
        centre, reach = top + block_h / 2, block_h * 0.9 + 200
        for y in range(max(0, int(centre - reach)), min(H, int(centre + reach))):
            strength = max(0.0, 1 - abs(y - centre) / reach)
            sdraw.line(((0, y), (W, y)), fill=(0, 0, 0, int(150 * strength ** 1.4)))
        image.alpha_composite(shade)

    if headline:
        image.alpha_composite(headline, ((W - headline.width) // 2, max(0, min(H - headline.height, top))))
    if emoji_file and emoji_file.is_file():
        sticker = Image.open(emoji_file).convert("RGBA").resize((330, 330), 3).rotate(-12, resample=3, expand=True)
        if place == "bottom":
            y = top - sticker.height + 60
        else:
            y = top + block_h - 70
        x = int(W * 0.66)
        image.alpha_composite(sticker, (x, max(0, min(H - sticker.height, y))))
    return image.convert("RGB")
