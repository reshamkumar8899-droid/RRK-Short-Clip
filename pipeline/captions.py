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

from .translit import apply_script, script_of
from .util import warn

SCRIPTS = ("roman", "original")
POSITIONS = ("seam", "bottom")
MIN_SIDE_MARGIN = 60  # captions never run closer to the edge than this
MAX_LINES = 2  # a caption block is at most two lines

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
# Layer -1 puts it under every other overlay; size and position come per event.
WATERMARK_STYLE = "Style: Watermark,{font},20,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1"

MAX_WORDS = 4  # spec: 1-4 words on screen at a time
MIN_SIZE = 56  # never shrink below this; past it the text stops reading on a phone
GAP_FILL_SECONDS = 1.2  # a pause shorter than this keeps the previous line visible

HOOK_MIN_TOP = 150  # the phone UI covers roughly the top 150px
HOOK_MIN_SIZE = 44
HOOK_EDGE_MARGIN = 60  # the hook box never comes closer than this to any edge


def enabled(cfg) -> bool:
    """The captions toggle, accepting both the old boolean and the new object."""
    value = cfg("captions", True)
    if isinstance(value, dict):
        return bool(value.get("enabled", True))
    return bool(value)


def script_mode(cfg) -> str:
    """'roman' (default) or 'original', from captions.script."""
    value = cfg("captions", True)
    mode = str(value.get("script", "roman") if isinstance(value, dict) else "roman")
    mode = mode.strip().lower() or "roman"
    if mode not in SCRIPTS:
        raise ValueError(
            f"captions.script must be one of: {', '.join(SCRIPTS)} (got {mode!r})"
        )
    return mode


def position_mode(cfg) -> str:
    """'seam' (default: between the panes) or 'bottom' (the old lower third)."""
    value = cfg("captions", True)
    mode = str(value.get("position", "seam") if isinstance(value, dict) else "seam")
    mode = mode.strip().lower() or "seam"
    if mode not in POSITIONS:
        raise ValueError(
            f"captions.position must be one of: {', '.join(POSITIONS)} (got {mode!r})"
        )
    return mode


def _font_for(cfg, *texts: str) -> str:
    """A font that can actually draw the script the captions are written in.

    Arial Black has no Devanagari/Urdu glyphs, so 'original' transcripts pick a
    script-capable system font instead. Both names are configurable.
    """
    combined = " ".join(str(text or "") for text in texts)
    kind = script_of(combined)
    if kind == "devanagari":
        return str(cfg("caption.font_devanagari", "Nirmala UI"))
    if kind == "arabic":
        return str(cfg("caption.font_arabic", "Urdu Typesetting"))
    return str(cfg("caption.font", "Arial Black"))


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
    """Rough advance widths - enough to keep text inside the frame."""
    width = 0.0
    for ch in text:
        if ch == " " or ch in ",.'!|:;":
            width += 0.30
        elif ord(ch) > 127:
            # Devanagari, Arabic and other non-Latin glyphs are wider than the
            # Latin average; over-estimating only shrinks the line slightly.
            width += 1.00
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


def _wrap_caption(
    group: list[dict], size: int, avail: int, floor: int = MIN_SIZE
) -> tuple[list[list[dict]], int]:
    """Split one caption group into at most two lines, with a size that fits."""
    texts = [str(word.get("word", "")).strip() for word in group]
    plain = " ".join(text for text in texts if text)
    line_size = _fit_size(plain, size, avail, floor)
    if _est_width(plain, line_size) <= avail * 1.02 or len(group) < 2:
        return [list(group)], line_size

    best = None
    for cut in range(1, len(group)):
        first = " ".join(text for text in texts[:cut] if text)
        second = " ".join(text for text in texts[cut:] if text)
        fit = min(
            _fit_size(first, size, avail, floor),
            _fit_size(second, size, avail, floor),
            size,
        )
        # Prefer the largest readable text, then the most balanced break.
        rank = (fit, -abs(cut - len(group) / 2))
        if best is None or rank > best[0]:
            best = (rank, cut, fit)

    assert best is not None
    _, cut, fit = best
    return [list(group[:cut]), list(group[cut:])], fit


def seam_anchor(width: int, seam: float) -> str:
    """Override that centres the line on the pane boundary.

    `MarginV` is not reliable once the frame comes out of a vstack graph (it
    landed ~79px high in testing); an explicit middle-centre position is exact.
    """
    return f"\\an5\\pos({int(width) // 2},{int(round(float(seam)))})"


def hook_box(
    w: int,
    h: int,
    seam: float | None,
    text: str,
    size: int,
    cfg,
    card_top: float | None = None,
) -> dict:
    """Where the hook box goes: under the phone UI, above the face, inside the frame.

    The top pane is the facecam, so the hook may only use the band above
    `hook.max_bottom_ratio` (35%) of it - that is the hair/background strip above
    the eye-line. The box is also kept fully inside the frame horizontally.

    In the card layout `card_top` is the y where the sharp card starts. The strip
    above it is blurred background, so the hook prefers that strip; when it is too
    shallow for a readable box the hook sits just inside the card's top instead
    of being pushed off the frame or down onto the face.

    The returned box is always fully inside the frame and at least
    `HOOK_EDGE_MARGIN` from the top edge.
    """
    pad_x = int(cfg("hook.pad_x", 38))
    pad_y = int(cfg("hook.pad_y", 24))
    avail = int(w * float(cfg("hook.max_width_ratio", 0.86)))
    floor = HOOK_EDGE_MARGIN
    top = max(floor, HOOK_MIN_TOP, int(cfg("hook.y", 170)))
    pane = float(seam) if seam else h * 0.5
    limit = int(round(pane * float(cfg("hook.max_bottom_ratio", 0.35))))

    text_size = _fit_size(text, size, avail, floor=HOOK_MIN_SIZE)
    box_h = int(text_size * 1.30) + 2 * pad_y
    while top + box_h > limit and text_size > HOOK_MIN_SIZE:
        text_size -= 2
        box_h = int(text_size * 1.30) + 2 * pad_y

    def width_for(candidate: int) -> int:
        # A narrow frame must win over the 220px comfort floor, or the box
        # would hang off the edge; the frame minus both margins is the true cap.
        comfortable = max(220, int(_est_width(text, candidate) * 1.06) + 2 * pad_x)
        return max(1, min(w - 2 * HOOK_EDGE_MARGIN, avail + 2 * pad_x, comfortable))

    box_w = width_for(text_size)

    if card_top is not None and seam:
        # The blurred band above the card is the ideal shelf for the hook.
        band_top = max(HOOK_MIN_TOP, int(round(card_top)) - box_h)
        if band_top >= HOOK_MIN_TOP and band_top + box_h <= card_top:
            top = band_top
        else:
            # No room above the card: sit inside its top edge, clear of the
            # frame margin, and let the eye-line limit keep it off the face.
            top = max(HOOK_MIN_TOP, min(int(round(card_top)), limit - box_h))
            while top + box_h > limit and text_size > HOOK_MIN_SIZE:
                text_size -= 2
                box_h = int(text_size * 1.30) + 2 * pad_y
                box_w = width_for(text_size)
    elif top + box_h > limit:
        top = max(HOOK_MIN_TOP, limit - box_h)

    # Last word on containment: the phone-UI floor when there is room, the 60px
    # edge margin when the frame is short, and never past the bottom edge.
    top = max(floor, top)
    if top + box_h > h:
        top = max(floor, h - box_h)
    box_w = max(1, min(box_w, w - 2 * HOOK_EDGE_MARGIN))
    return {
        "size": text_size,
        "w": box_w,
        "h": box_h,
        "x": max(HOOK_EDGE_MARGIN, (w - box_w) // 2),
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
    watermark: dict | None = None,
    card_top: float | None = None,
) -> Path | None:
    """Write karaoke .ass plus the hook, credit and watermark. `seam` is the pane boundary y."""
    words = words or []
    if not words and not hook and not credit and not watermark:
        warn("no word timings (silent fallback) -> skipping captions")
        return None

    # Roman mode converts Devanagari/Urdu at render time too, so a transcript
    # from an older cache cannot slip native script onto the screen.
    script = script_mode(cfg)
    words = [
        {**word, "word": apply_script(word.get("word", ""), script)} for word in words
    ]
    hook = apply_script(hook, script) if hook else hook

    per_line = min(MAX_WORDS, max(1, int(cfg("words_per_caption", 4))))
    w = int(cfg("video.width", 1080))
    h = int(cfg("video.height", 1920))
    font = _font_for(cfg, hook, *[str(word.get("word") or "") for word in words])
    size = int(cfg("caption.size", 88))
    marginl = max(MIN_SIDE_MARGIN, int(cfg("caption.margin_l", 90)))
    marginr = max(MIN_SIDE_MARGIN, int(cfg("caption.margin_r", 90)))
    marginv = int(cfg("caption.margin_v", 420))
    # "seam" puts the block on the pane boundary; "bottom" keeps the old
    # lower-third position. The hook and credit are unaffected.
    position = position_mode(cfg)
    anchor = "" if seam is None or position != "seam" else seam_anchor(w, seam)
    if credit and not anchor:
        # Low captions would sit on the credit line, so they start just above it.
        clear = int(cfg("credit.margin_v", 320)) + int(cfg("credit.size", 34)) + 14
        marginv = max(marginv, clear)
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
        box = hook_box(w, h, seam, hook, int(cfg("hook.size", 72)), cfg, card_top)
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
        end = float(duration) if duration else (max((w["end"] for w in words), default=5.0) + 1.0)
        y = h - int(cfg("credit.margin_v", 320))
        styles.append(
            CREDIT_STYLE.format(
                font=_font_for(cfg, credit),
                size=int(cfg("credit.size", 34)),
                outline=int(cfg("credit.outline", 3)),
            )
        )
        events.append(
            f"Dialogue: 3,{_ts(0)},{_ts(end)},Credit,,0,0,0,,"
            f"{{\\an2\\pos({w // 2},{y})}}{_esc(text)}"
        )

    # ---- watermark: layer -1, so the hook/captions/credit always paint over it
    if watermark:
        from . import watermark as watermarkmod

        text = str(watermark.get("text") or "").strip()
        if text:
            wm_size = int(watermark.get("size", 28))
            bw, bh = watermarkmod.text_box(text, wm_size)
            bands = watermarkmod.reserved_bands(
                w,
                h,
                cfg,
                seam=seam,
                hook_on=bool(hook),
                caption_on=True,
                credit_on=bool(credit),
                caption_size=size,
            )
            spot = watermarkmod.place(w, h, bw, bh, str(watermark.get("position", "top-right")), bands)
            if spot.w:
                styles.append(WATERMARK_STYLE.format(font=_font_for(cfg, text)))
                end = float(duration) if duration else (max((word["end"] for word in words), default=5.0) + 1.0)
                opacity = float(watermark.get("opacity", 0.6))
                cx, cy = spot.x + spot.w // 2, spot.y + spot.h // 2
                events.append(
                    f"Dialogue: -1,{_ts(0)},{_ts(end)},Watermark,,0,0,0,,"
                    f"{{\\an5\\pos({cx},{cy})\\fs{int(watermark.get('size', 28))}"
                    f"\\alpha{watermarkmod.alpha(opacity)}}}{_esc(text)}"
                )

    # ---- karaoke captions
    groups = _chunks(words, per_line)
    fill_gaps = bool(cfg("captions.fill_gaps", True))
    for group_index, group in enumerate(groups):
        start = group[0]["start"]
        wrapped, line_size = _wrap_caption(group, size, avail)
        piece_lines: list[str] = []
        word_index = 0
        for line in wrapped:
            pieces = []
            for word in line:
                # \kf only advances while it is counting, so the silent gap before
                # the next word has to live inside the current word's timing.
                word_index += 1
                if word_index < len(group):
                    span = group[word_index]["start"] - word["start"]
                else:
                    span = word["end"] - word["start"]
                centis = max(3, int(round(span * 100)))
                text = _esc(word["word"])
                if not text:
                    continue
                pieces.append(f"{{\\kf{centis}}}{text} ")
            if pieces:
                piece_lines.append("".join(pieces).strip())
        if not piece_lines:
            continue
        end = group[-1]["end"] + 0.18
        if fill_gaps and group_index + 1 < len(groups):
            next_start = groups[group_index + 1][0]["start"]
            # A short pause should hold the previous line, not blank the screen.
            if 0.0 <= next_start - group[-1]["end"] < GAP_FILL_SECONDS:
                end = next_start
        if group_index + 1 < len(groups):
            end = min(end, groups[group_index + 1][0]["start"])
        if duration:
            end = min(end, duration)
        if end <= start:
            continue
        fit = "" if line_size == size else f"\\fs{line_size}"
        body = "\\N".join(piece_lines[:MAX_LINES])
        events.append(
            f"Dialogue: 0,{_ts(start)},{_ts(end)},Cap,,0,0,0,,"
            f"{{\\fad(50,50){fit}{anchor}}}{body}"
        )

    lines = [HEADER.format(w=w, h=h, styles="\n".join(styles))]
    lines.extend(events)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def _merge_spans(spans) -> list[tuple[float, float]]:
    merged: list[tuple[float, float]] = []
    for begin, end in sorted((float(a), float(b)) for a, b in spans if b > a):
        if merged and begin <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((begin, end))
    return merged


def _span_total(spans: list[tuple[float, float]]) -> float:
    return sum(end - begin for begin, end in spans)


def _ass_time(text: str) -> float:
    hours, minutes, seconds = text.strip().split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def caption_spans(path: Path | None) -> list[tuple[float, float]]:
    """The on-screen caption intervals written into an .ass file (layer 0 only)."""
    if not path or not Path(path).exists():
        return []
    spans: list[tuple[float, float]] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.startswith("Dialogue: 0,"):
            continue
        fields = line.split(",")
        if len(fields) >= 3:
            try:
                spans.append((_ass_time(fields[1]), _ass_time(fields[2])))
            except ValueError:
                continue
    return spans


def caption_coverage(path: Path | None, words: list[dict] | None) -> float:
    """Percent of spoken seconds that have a caption on screen.

    Speech seconds are the union of the word intervals, so a pause between
    words is not a missing caption. With no speech there is nothing to miss.
    """
    speech = _merge_spans(
        (word.get("start", 0.0), word.get("end", 0.0)) for word in words or []
    )
    if not speech:
        return 100.0
    on_screen = _merge_spans(caption_spans(path))
    covered = 0.0
    i = j = 0
    while i < len(speech) and j < len(on_screen):
        low = max(speech[i][0], on_screen[j][0])
        high = min(speech[i][1], on_screen[j][1])
        if high > low:
            covered += high - low
        if speech[i][1] <= on_screen[j][1]:
            i += 1
        else:
            j += 1
    return min(100.0, 100.0 * covered / _span_total(speech))
