"""Karaoke-style burned-in captions (.ass) built from edge-tts word timings.

The look is fixed by the edit spec: bold white text, a thick black outline, the
active word in yellow, 1-4 words on screen, centred on the seam between the two
panes in split mode. Lines are auto-fitted to the frame width so a caption can
never run off the screen edges.

The same file also carries the hook (a 5-word overlay in a rounded box for the
first two seconds) and the credit line (small text for the whole clip), because
libass can only burn one .ass per render.
"""

from __future__ import annotations

from pathlib import Path

from .util import warn

# WrapStyle 0 wraps at spaces inside the margins. WrapStyle 2 (what this used to
# be) never wraps, so a long line simply ran off the frame.
HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{styles}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

CAP_STYLE = "Style: Cap,{font},{size},{active},{pending},&H00000000,&H00000000,-1,0,0,0,100,100,{spacing},0,1,{outline},{shadow},2,{marginl},{marginr},{marginv},1"
HOOKBOX_STYLE = "Style: HookBox,{font},20,&H00000000,&H00000000,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1"
HOOK_STYLE = "Style: Hook,{font},{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,{outline},0,5,0,0,0,1"
CREDIT_STYLE = "Style: Credit,{font},{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,{outline},0,2,0,0,0,1"

MAX_WORDS = 4  # spec: 1-4 words on screen at a time
MIN_SIZE = 56  # never shrink below this; past it the text stops reading on a phone

HOOK_MIN_TOP = 150  # the phone UI covers roughly the top 150px
HOOK_MIN_SIZE = 44


def _ts(seconds: float) -> str:
    seconds = max(0.0, seconds)
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{int(hours)}:{int(minutes):02d}:{secs:05.2f}"


def _esc(text: str) -> str:
    """libass treats {} as override blocks and \\ as an escape."""
    return str(text).replace("\\", "/").replace("{", "(").replace("}", ")").strip()


def _chunks(words: list[dict], per_line: int, max_gap: float = 0.7) -> list[list[dict]]:
    groups: list[list[dict]] = []
    current: list[dict] = []
    for i, word in enumerate(words):
        if current and i > 0 and word["start"] - words[i - 1]["end"] > max_gap:
            groups.append(current)
            current = []
        current.append(word)
        if len(current) >= per_line:
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    return groups


def _est_width(text: str, size: int) -> float:
    """Rough Arial Black advance widths - enough to keep text inside the frame."""
    width = 0.0
    for ch in text:
        if ch == " " or ch in ",.'!|:;":
            width += 0.30
        elif ch.isupper() or ch.isdigit():
            width += 0.72
        else:
            width += 0.60
    return width * size


def _fit_size(text: str, size: int, avail: int, floor: int = MIN_SIZE) -> int:
    """Shrink one line until it fits `avail`, never below `floor`."""
    est = _est_width(text, size)
    if est <= avail or est <= 0:
        return size
    return max(min(floor, size), int(size * avail / est))


def seam_anchor(width: int, seam: float) -> str:
    """Override that centres the line on the pane boundary.

    `MarginV` is not reliable once the frame comes out of a vstack graph (it
    landed ~79px high in testing); an explicit middle-centre position is exact.
    """
    return f"\\an5\\pos({int(width) // 2},{int(round(float(seam)))})"


def hook_box(w: int, h: int, seam: float | None, text: str, size: int, cfg) -> dict:
    """Where the hook box goes: under the phone UI, above the face.

    The top pane is the facecam, so the hook may only use the band above
    `hook.max_bottom_ratio` (35%) of it - that is the hair/background strip above
    the eye-line. The box is also kept fully inside the frame horizontally.
    """
    pad_x = int(cfg("hook.pad_x", 38))
    pad_y = int(cfg("hook.pad_y", 24))
    avail = int(w * float(cfg("hook.max_width_ratio", 0.86)))
    top = max(HOOK_MIN_TOP, int(cfg("hook.y", 170)))
    pane = float(seam) if seam else h * 0.5
    limit = int(round(pane * float(cfg("hook.max_bottom_ratio", 0.35))))

    text_size = _fit_size(text, size, avail, floor=HOOK_MIN_SIZE)
    box_h = int(text_size * 1.30) + 2 * pad_y
    while top + box_h > limit and text_size > HOOK_MIN_SIZE:
        text_size -= 2
        box_h = int(text_size * 1.30) + 2 * pad_y
    if top + box_h > limit:
        top = max(HOOK_MIN_TOP, limit - box_h)

    box_w = min(w - 80, int(_est_width(text, text_size) * 1.06) + 2 * pad_x)
    box_w = max(220, box_w)
    return {
        "size": text_size,
        "w": box_w,
        "h": box_h,
        "x": (w - box_w) // 2,
        "y": top,
        "text_y": top + box_h // 2,
    }


def _round_rect(w: int, h: int, radius: int) -> str:
    """ASS drawing (\\p1) of a rounded rectangle from (0,0) to (w,h)."""
    r = max(0, min(int(radius), w // 2, h // 2))
    k = round(r * 0.5523)  # cubic approximation of a quarter circle
    return (
        f"m {r} 0 "
        f"l {w - r} 0 "
        f"b {w - r + k} 0 {w} {r - k} {w} {r} "
        f"l {w} {h - r} "
        f"b {w} {h - r + k} {w - r + k} {h} {w - r} {h} "
        f"l {r} {h} "
        f"b {r - k} {h} 0 {h - r + k} 0 {h - r} "
        f"l 0 {r} "
        f"b 0 {r - k} {r - k} 0 {r} 0"
    )


def build_ass(
    words: list[dict],
    out: Path,
    cfg,
    seam: float | None = None,
    hook: str = "",
    credit: str = "",
    duration: float | None = None,
) -> Path | None:
    """Write karaoke .ass plus the hook and credit. `seam` is the pane boundary y."""
    if not words and not hook and not credit:
        warn("no word timings (silent fallback) -> skipping captions")
        return None

    per_line = min(MAX_WORDS, max(1, int(cfg("words_per_caption", 4))))
    w = int(cfg("video.width", 1080))
    h = int(cfg("video.height", 1920))
    font = cfg("caption.font", "Arial Black")
    size = int(cfg("caption.size", 88))
    marginl = int(cfg("caption.margin_l", 90))
    marginr = int(cfg("caption.margin_r", 90))
    marginv = int(cfg("caption.margin_v", 420))
    anchor = "" if seam is None else seam_anchor(w, seam)
    avail = max(120, w - marginl - marginr)

    styles = [
        CAP_STYLE.format(
            font=font,
            size=size,
            active=cfg("caption.spoken_color", "&H0000EBFF"),
            pending=cfg("caption.pending_color", "&H00FFFFFF"),
            spacing=int(cfg("caption.spacing", 1)),
            outline=int(cfg("caption.outline", 8)),
            shadow=int(cfg("caption.shadow", 0)),
            marginl=marginl,
            marginr=marginr,
            marginv=marginv,
        )
    ]

    events: list[str] = []

    # ---- hook: 5 words in a rounded box, first `hook.seconds` only
    if hook:
        box = hook_box(w, h, seam, hook, int(cfg("hook.size", 72)), cfg)
        radius = int(cfg("hook.radius", 26))
        colour = cfg("hook.box_color", "&H000000")
        alpha = cfg("hook.box_alpha", "&H50")
        seconds = float(cfg("hook.seconds", 2.0))
        if duration:
            seconds = min(seconds, float(duration))
        styles.append(HOOKBOX_STYLE.format(font=font))
        styles.append(
            HOOK_STYLE.format(
                font=font,
                size=box["size"],
                outline=int(cfg("hook.outline", 3)),
            )
        )
        events.append(
            f"Dialogue: 1,{_ts(0)},{_ts(seconds)},HookBox,,0,0,0,,"
            f"{{\\an7\\pos({box['x']},{box['y']})\\p1\\c{colour}&\\alpha{alpha}&}}"
            f"{_round_rect(box['w'], box['h'], radius)}"
        )
        events.append(
            f"Dialogue: 2,{_ts(0)},{_ts(seconds)},Hook,,0,0,0,,"
            f"{{\\an5\\pos({w // 2},{box['text_y']})}}{_esc(hook)}"
        )

    # ---- credit: small, whole clip, above the bottom 300px UI
    if credit:
        text = credit if str(credit).lower().startswith("credit") else f"credit {credit}"
        end = float(duration) if duration else (max(w["end"] for w in words) + 1.0)
        y = h - int(cfg("credit.margin_v", 320))
        styles.append(
            CREDIT_STYLE.format(
                font=font,
                size=int(cfg("credit.size", 34)),
                outline=int(cfg("credit.outline", 3)),
            )
        )
        events.append(
            f"Dialogue: 3,{_ts(0)},{_ts(end)},Credit,,0,0,0,,"
            f"{{\\an2\\pos({w // 2},{y})}}{_esc(text)}"
        )

    # ---- karaoke captions
    for group in _chunks(words, per_line):
        start = group[0]["start"]
        plain = " ".join(str(word["word"]).strip() for word in group if str(word["word"]).strip())
        line_size = _fit_size(plain, size, avail)
        pieces = []
        for index, word in enumerate(group):
            # \kf only advances while it is counting, so the silent gap before the
            # next word has to live inside the current word's timing. Otherwise the
            # highlight runs ahead of the voice inside every line.
            if index + 1 < len(group):
                span = group[index + 1]["start"] - word["start"]
            else:
                span = word["end"] - word["start"]
            centis = max(3, int(round(span * 100)))
            text = _esc(word["word"])
            if not text:
                continue
            pieces.append(f"{{\\kf{centis}}}{text} ")
        if not pieces:
            continue
        end = group[-1]["end"] + 0.18
        fit = "" if line_size == size else f"\\fs{line_size}"
        events.append(
            f"Dialogue: 0,{_ts(start)},{_ts(end)},Cap,,0,0,0,,"
            f"{{\\fad(50,50){fit}{anchor}}}{''.join(pieces).strip()}"
        )

    lines = [HEADER.format(w=w, h=h, styles="\n".join(styles))]
    lines.extend(events)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out
