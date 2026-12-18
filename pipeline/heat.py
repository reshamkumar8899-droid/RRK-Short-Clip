"""The heat of a whole video: where viewers, chat, loudness and the streamer spike.

A scan of one source is saved as `work/scans/<id>.json`. It drives the heat graph
and the "moments, hottest first" list in the app. Every lane is optional: the heat
line blends only the lanes this video has, so a plain upload with no chat or
replay graph still gets a useful line from its sound and speech.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path

LANES = ("replays", "chat", "comments", "loudness", "reactions")
# Chat and replays come from real viewers, so they count most.
WEIGHTS = {"replays": 1.1, "chat": 1.3, "comments": 0.8, "loudness": 0.8, "reactions": 0.9}
MAX_POINTS = 480
MOMENTS = 10

# What a streamer says when something happens. Hinglish too: many clips are.
REACTIONS = {
    "wow", "whoa", "woah", "omg", "bro", "bruh", "yo", "yoo", "yooo", "wait", "nah",
    "nooo", "noo", "yesss", "holy", "crazy", "insane", "damn", "dang",
    "haha", "hahaha", "lol", "lmao", "ohh", "ohhh", "goated", "clutch",
    "sheesh", "wtf", "jesus", "dude", "unreal", "impossible",
    "bhai", "arre", "arey", "kya", "abe", "oye", "bhago", "maza", "pagal", "bc", "yaar",
}
STRONG = {"wow", "omg", "holy", "insane", "crazy", "nooo", "yesss", "sheesh", "wtf", "unreal",
          "impossible", "haha", "hahaha", "lmao", "bhago", "pagal", "goated", "clutch"}
STAMP = re.compile(r"(?<![\d:])(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?![\d:])")


# ------------------------------------------------------------------------ lanes


def bucket_size(duration: float) -> float:
    return max(1.0, round(duration / MAX_POINTS, 3))


def _bins(duration: float, bucket: float) -> int:
    return max(1, int(math.ceil(duration / bucket)))


def replays_lane(heatmap, duration: float, bucket: float) -> list[float] | None:
    """YouTube's "most replayed" graph (yt-dlp's `heatmap`), one value per bin."""
    points = []
    for item in heatmap or []:
        try:
            points.append((float(item["start_time"]), float(item["end_time"]), float(item["value"])))
        except (KeyError, TypeError, ValueError):
            continue
    if not points:
        return None
    points.sort()
    values = []
    for index in range(_bins(duration, bucket)):
        mid = (index + 0.5) * bucket
        value = next((v for s, e, v in points if s <= mid < e), points[-1][2] if mid >= points[-1][1] else 0.0)
        # Everyone watches the first seconds, so the graph always starts high.
        values.append(value * min(1.0, mid / 30.0))
    return values


def count_lane(stamps, duration: float, bucket: float, spread: float = 0.0) -> list[float] | None:
    """Weighted events per bin. `spread` seconds share one event with its neighbours."""
    if not stamps:
        return None
    bins = _bins(duration, bucket)
    values = [0.0] * bins
    reach = int(spread // bucket)
    for when, weight in stamps:
        if not 0 <= when < duration:
            continue
        centre = min(bins - 1, int(when // bucket))
        low, high = max(0, centre - reach), min(bins, centre + reach + 1)
        share = weight / (high - low)
        for index in range(low, high):
            values[index] += share
    return values if any(values) else None


def loudness_lane(series, duration: float, bucket: float) -> list[float] | None:
    """Mean loudness (dBFS) per bin from `clip.loudness_series`."""
    if not series:
        return None
    bins = _bins(duration, bucket)
    total, seen = [0.0] * bins, [0] * bins
    for when, value in series:
        if 0 <= when < duration:
            index = min(bins - 1, int(when // bucket))
            total[index] += value
            seen[index] += 1
    values, last = [], -90.0
    for index in range(bins):
        if seen[index]:
            last = total[index] / seen[index]
        values.append(last)
    return values


def _clean(word: str) -> str:
    return re.sub(r"[^\w']", "", str(word).lower())


def reactions_lane(words, duration: float, bucket: float) -> list[float] | None:
    """How hard the streamer reacts: words per second, and reaction words count triple."""
    if not words:
        return None
    bins = _bins(duration, bucket)
    values = [0.0] * bins
    for word in words:
        when = float(word["start"])
        if not 0 <= when < duration:
            continue
        token = _clean(word["word"])
        weight = 1.0 + (2.0 if token in REACTIONS else 0.0) + (2.0 if token in STRONG else 0.0)
        values[min(bins - 1, int(when // bucket))] += weight
    return [value / bucket for value in values]


def comment_stamps(comments, duration: float) -> list[tuple[float, float]]:
    """Timestamps people wrote in the comments ("2:07:10 lmao"), weighted by likes."""
    found = []
    for comment in comments or []:
        text = str(comment.get("text") or "")
        likes = comment.get("like_count") or 0
        try:
            weight = 1.0 + math.log10(1 + max(0, int(likes)))
        except (TypeError, ValueError):
            weight = 1.0
        for hours, minutes, seconds in STAMP.findall(text):
            if int(seconds) > 59 or (hours and int(minutes) > 59):
                continue
            when = int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds)
            if 0 < when < duration:
                found.append((float(when), weight))
    return found


# ------------------------------------------------------------------------ maths


def _percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    spot = (len(ordered) - 1) * share
    low = int(spot)
    high = min(len(ordered) - 1, low + 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (spot - low)


def normalise(values: list[float]) -> list[float]:
    """0 for an ordinary moment, 1 for the top half-percent: spikes, not averages."""
    low = _percentile(values, 0.5)
    high = _percentile(values, 0.995)
    if high - low < 1e-9:
        high = max(values) if values else 0.0
    if high - low < 1e-9:
        return [0.0 for _ in values]
    return [max(0.0, min(1.0, (value - low) / (high - low))) for value in values]


def smooth(values: list[float], radius: int) -> list[float]:
    if radius <= 0 or not values:
        return list(values)
    cum = [0.0]
    for value in values:
        cum.append(cum[-1] + value)
    out = []
    for index in range(len(values)):
        low, high = max(0, index - radius), min(len(values), index + radius + 1)
        out.append((cum[high] - cum[low]) / (high - low))
    return out


def peaks(heat: list[float], gap_bins: int, count: int = MOMENTS) -> list[int]:
    """The highest bins, at least `gap_bins` apart, hottest first."""
    chosen: list[int] = []
    for index in sorted(range(len(heat)), key=lambda i: heat[i], reverse=True):
        if heat[index] <= 0:
            break
        if all(abs(index - other) >= gap_bins for other in chosen):
            chosen.append(index)
            if len(chosen) >= count:
                break
    return chosen


def stars(value: float) -> int:
    return 5 if value >= 85 else 4 if value >= 70 else 3 if value >= 55 else 2 if value >= 40 else 1


def _clock(seconds: float) -> str:
    whole = int(round(seconds))
    hours, rest = divmod(whole, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


# ------------------------------------------------------------------------ report


def reasons(start: float, end: float, *, messages=None, chat_typical: float = 0.0, words=None,
            loud_value: float | None = None, loud_top: float | None = None, replay: float | None = None,
            comments: int = 0) -> list[str]:
    """Why a moment is hot, in plain words, strongest first."""
    out: list[str] = []
    if messages:
        inside = sum(1 for when, _ in messages if start <= when < end)
        if chat_typical > 0 and inside >= 5 and inside >= 1.5 * chat_typical:
            out.append(f"Chat {inside / chat_typical:.1f}x busier than normal ({inside} messages)")
    if replay is not None and replay >= 0.6:
        out.append("Viewers rewatch this part" + (" the most" if replay >= 0.9 else " a lot"))
    if comments:
        out.append("1 comment points here" if comments == 1 else f"{comments} comments point here")
    if words:
        heard = Counter(
            token for word in words if start <= float(word["start"]) < end
            for token in [_clean(word["word"])] if token in REACTIONS and len(token) > 1
        )
        if heard:
            top, times = max(heard.items(), key=lambda item: (item[0] in STRONG, item[1]))
            if times >= 2 or top in STRONG:
                out.append(f"Streamer reacts: \"{top}\"" + (f" x{times}" if times > 1 else ""))
    if loud_value is not None and loud_top is not None and loud_value >= loud_top:
        out.append("One of the loudest parts")
    return out or ["A spike across the signals"]


def build(duration: float, *, heatmap=None, messages=None, comments=None, series=None, words=None,
          target: float = 30.0, min_len: float = 15.0, max_len: float = 60.0) -> dict:
    """The heat line, its lanes and the top moments of one video."""
    duration = float(duration)
    bucket = bucket_size(duration)
    stamps = comment_stamps(comments, duration)
    raw = {
        "replays": replays_lane(heatmap, duration, bucket),
        "chat": count_lane(messages, duration, bucket),
        "comments": count_lane(stamps, duration, bucket, spread=12.0),
        "loudness": loudness_lane(series, duration, bucket),
        "reactions": reactions_lane(words, duration, bucket),
    }
    lanes = {name: normalise(values) for name, values in raw.items() if values}
    bins = _bins(duration, bucket)
    radius = max(1, int(round(8.0 / bucket)))
    blended = [0.0] * bins
    if lanes:
        total = sum(WEIGHTS[name] for name in lanes)
        for name, values in lanes.items():
            for index, value in enumerate(smooth(values, radius)):
                blended[index] += WEIGHTS[name] * value / total
    top = max(blended) if blended else 0.0
    heat = [round(100 * value / top, 1) if top > 0 else 0.0 for value in blended]

    from . import clip as clipmod

    gap = max(int(round(max(target * 1.5, duration / 40.0) / bucket)), 1)
    chat_typical = 0.0
    if raw["chat"]:
        per_window = target / bucket
        chat_typical = sorted(raw["chat"])[len(raw["chat"]) // 2] * per_window
        chat_typical = max(chat_typical, 1.0)
    loud = raw["loudness"]
    loud_top = _percentile(loud, 0.99) if loud else None
    moments = []
    for index in peaks(heat, gap):
        peak = (index + 0.5) * bucket
        start = max(0.0, min(peak - target * 0.6, duration - target))
        end = min(duration, start + target)
        if words:
            try:
                start, end = clipmod.snap_window(start, end, words, duration, min(min_len, end - start), max_len)
            except Exception:  # noqa: BLE001 - snapping is a nicety
                pass
        if end - start < 3:
            continue
        inside = [i for i in range(int(start // bucket), min(bins, int(math.ceil(end / bucket))))]
        said = [str(w["word"]).strip() for w in words or [] if start <= float(w["start"]) < end]
        moments.append({
            "start": round(start, 2),
            "end": round(end, 2),
            "peak": round(peak, 2),
            "heat": round(heat[index]),
            "stars": stars(heat[index]),
            "reasons": reasons(
                start, end, messages=messages, chat_typical=chat_typical, words=words,
                loud_value=max((loud[i] for i in inside), default=None) if loud else None, loud_top=loud_top,
                replay=max((raw["replays"][i] for i in inside), default=None) if raw["replays"] else None,
                comments=sum(1 for when, _ in stamps if start - 5 <= when < end + 5),
            ),
            "quote": " ".join(said[:16]) + (" …" if len(said) > 16 else ""),
        })
    for number, moment in enumerate(moments, start=1):
        moment["n"] = number

    words_heard = len(words or [])
    message_count = len(messages or [])
    signals = {
        "replays": {"ok": bool(raw["replays"]), "detail": "Most-replayed graph from YouTube" if raw["replays"]
                    else "YouTube has no replay graph for this video"},
        "chat": {"ok": bool(raw["chat"]), "detail": f"{_count(message_count)} messages" if raw["chat"]
                 else "No live-chat replay"},
        "comments": {"ok": bool(raw["comments"]), "detail": f"{len(stamps)} timestamps" if raw["comments"]
                     else ("No timestamps in comments" if comments is not None else "Comments not read")},
        "loudness": {"ok": bool(raw["loudness"]), "detail": "Loud spikes measured" if raw["loudness"] else "No sound"},
        "reactions": {"ok": bool(raw["reactions"]), "detail": f"{_count(words_heard)} words heard" if raw["reactions"]
                      else "No speech found"},
    }
    return {
        "duration": round(duration, 2),
        "bucket": bucket,
        "heat": [round(value) for value in heat],
        "lanes": {name: [round(100 * value) for value in values] for name, values in lanes.items()},
        "signals": signals,
        "moments": moments,
    }


def _count(number: int) -> str:
    return f"{number / 1000:.1f}K".replace(".0K", "K") if number >= 1000 else str(number)


# ----------------------------------------------------------------------- storage


def folder(cfg) -> Path:
    # Its own setting: a Studio batch points paths.work at its own folder.
    return cfg.dir("paths.scans", "work/scans")


def scan_id(source: Path, video_id: str = "") -> str:
    """The YouTube id when there is one, else a short name from the file."""
    from .util import slugify

    if video_id and re.fullmatch(r"[\w-]{6,20}", video_id):
        return video_id
    import hashlib

    digest = hashlib.sha1(str(Path(source).resolve()).encode("utf-8")).hexdigest()[:8]
    return f"{slugify(Path(source).stem, 24)}-{digest}"


def valid_id(value: str) -> bool:
    return bool(re.fullmatch(r"[\w-]{1,60}", value or ""))


def save(cfg, report: dict) -> Path:
    path = folder(cfg) / f"{report['id']}.json"
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    partial.replace(path)
    return path


def load(cfg, ident: str) -> dict | None:
    if not valid_id(ident):
        return None
    try:
        return json.loads((folder(cfg) / f"{ident}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def listing(cfg) -> list[dict]:
    out = []
    for path in sorted(folder(cfg).glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:40]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.append({key: data.get(key) for key in ("id", "title", "channel", "duration", "url", "created")}
                   | {"moments": len(data.get("moments") or []), "made": len(data.get("made") or {})})
    return out


def from_source(cfg, source: Path, *, duration: float, series, words, fetched: dict | None = None,
                comments=None, url: str = "") -> dict:
    """Build and save the report for one source, with its download details."""
    from . import livechat

    fetched = dict(fetched or {})
    if not fetched.get("id"):
        found = re.search(r"(?:v=|youtu\.be/|shorts/|live/)([\w-]{11})", url or str(fetched.get("url") or ""))
        if found:
            fetched["id"] = found.group(1)
    report = build(
        duration,
        heatmap=fetched.get("heatmap"),
        messages=livechat.messages(source),
        comments=comments,
        series=series,
        words=words,
    )
    report.update({
        "id": scan_id(source, str(fetched.get("id") or "")),
        "source": str(Path(source).resolve()),
        "url": url or fetched.get("url") or "",
        "title": fetched.get("title") or Path(source).stem,
        "channel": str(fetched.get("channel") or fetched.get("uploader") or "").strip(),
        "views": fetched.get("view_count"),
        "made": {},
    })
    old = load(cfg, report["id"])
    if old:
        report["made"] = old.get("made") or {}
        report["custom"] = old.get("custom") or []
    from datetime import datetime, timezone

    report["created"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    save(cfg, report)
    return report
