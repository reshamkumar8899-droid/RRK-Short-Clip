"""Before you post: what to look at before a clip goes public.

Each check gives a level: "stop" (fix it first), "warn" (look at it), "tip" (could be better) or "ok".
Some are guesses (music, reused content) and say so. The sound of a clip is measured once and kept.
"""
from __future__ import annotations

import json
import re
import statistics
import subprocess
import time
from pathlib import Path

from pipeline import upload_guards

MAX_SHORT = 180.0
MUSIC_WORDS = re.compile(r"\b(song|songs|music|lyrics?|remix|official (?:audio|video)|full video|ft\.|feat\.|"
                         r"cover song|karaoke|beat|dj|gaana|geet)\b", re.I)
FILE_NAME = re.compile(r"(\d{8}-\d{6}|clip\d+\b|studio-test|\.mp4|_{1,}\w+_)", re.I)
HASHTAG = re.compile(r"#[^\s#]+")


def _channel_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(name or "").lower().lstrip("@"))


# ---------------------------------------------------------------------- creator permission


def load_permissions(path: Path) -> dict:
    return _read_json(path)



def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_permission(path: Path, channel: str, answer: str, clip: str = "") -> dict:
    """answer: "yes" (they said yes), "own" (my video) or "" (forget). Saved per channel, or per clip
    when the clip does not know its channel."""
    if answer not in ("yes", "own", ""):
        raise ValueError("unknown answer")
    key = _channel_key(channel) or (f"clip:{Path(clip).name}" if clip else "")
    if not key:
        raise ValueError("This clip does not say which channel it came from.")
    data = load_permissions(path)
    if answer:
        data[key] = {"name": str(channel)[:100], "answer": answer, "at": int(time.time())}
    else:
        data.pop(key, None)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return data


# ---------------------------------------------------------------------- the sound of a clip


def sound_levels(clip: Path, cache: Path) -> list[float]:
    """Loudness (dB) of each half second of the clip, measured once per file."""
    stamp = f"{clip.resolve()}|{clip.stat().st_mtime}"
    saved = _read_json(cache)
    if stamp in saved:
        return saved[stamp]
    try:
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostats", "-i", str(clip), "-vn", "-af",
             "aresample=16000,asetnsamples=n=8000,astats=metadata=1:reset=1,"
             "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-", "-f", "null", "-"],
            capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return []
    levels = []
    for line in proc.stdout.splitlines():
        if "RMS_level=" in line:
            value = line.split("=", 1)[1].strip()
            levels.append(-90.0 if value in ("-inf", "inf", "nan") else max(-90.0, float(value)))
    saved = {key: value for key, value in list(saved.items())[-300:]}
    saved[stamp] = levels
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(saved), encoding="utf-8")
    return levels


def speech_share(meta: dict, duration: float) -> float:
    """How much of the clip has someone talking, from its caption words (or, without them, the transcript)."""
    if duration <= 0:
        return 0.0
    words = meta.get("caption_words") or []
    if words:
        spoken = sum(max(0.0, float(w.get("end", 0)) - float(w.get("start", 0))) for w in words if isinstance(w, dict))
        return min(1.0, spoken / duration)
    count = len(str(meta.get("transcript") or "").split())
    return min(1.0, count * 0.38 / duration)


def music_guess(meta: dict, levels: list[float], duration: float) -> tuple[bool, str]:
    text = " ".join(str(meta.get(k) or "") for k in ("title", "description"))
    if MUSIC_WORDS.search(text) or any(MUSIC_WORDS.search(str(t)) for t in meta.get("tags") or []):
        return True, "Its title or tags talk about a song or music."
    if not levels:
        return False, "The sound could not be measured."
    loud = sum(1 for v in levels if v > -38) / len(levels)
    talk = speech_share(meta, duration)
    steady = statistics.pstdev(v for v in levels if v > -60) if sum(1 for v in levels if v > -60) > 3 else 99
    if loud >= 0.85 and talk < 0.35:
        return True, f"Sound plays through {round(loud * 100)}% of it, but someone talks in only {round(talk * 100)}%."
    if loud >= 0.9 and steady < 3.0 and talk < 0.6:
        return True, "The sound stays loud and even the whole time, like a song does."
    return False, f"Mostly talking ({round(talk * 100)}% of the clip)."


# ---------------------------------------------------------------------- the checks


def _item(key: str, level: str, title: str, detail: str = "", action: str = "") -> dict:
    return {"id": key, "level": level, "title": title, "detail": detail, "action": action}


def run(meta: dict, *, title: str, description: str, duration: float, size: tuple[int, int] | None,
        levels: list[float], permissions: dict, my_channel: str = "", on_youtube: bool = False,
        clip_name: str = "", uploaded_by_you: bool = False) -> list[dict]:
    items: list[dict] = []
    for reason in upload_guards.blockers_for(meta):
        items.append(_item("blocked", "stop", "This video can't be posted", reason[0].upper() + reason[1:] + "."))

    # Length and shape
    minutes = f"{int(duration // 60)}:{int(duration % 60):02d}"
    if duration > MAX_SHORT:
        items.append(_item("length", "stop", f"Too long for a Short ({minutes})",
                           "Shorts can be at most 3 minutes. Trim it in Edit clip.", "edit"))
    elif duration < 8:
        items.append(_item("length", "warn", f"Very short ({minutes})", "Clips under 8 seconds rarely make sense on their own."))
    else:
        items.append(_item("length", "ok", f"Length {minutes}", "Fits a Short."))
    if size and size[0] >= size[1]:
        items.append(_item("shape", "warn", "Not upright", "Shorts are tall (9:16). Pick a layout in Edit clip.", "edit"))

    # Title
    clean_title = title.strip()
    if not clean_title:
        items.append(_item("title", "stop", "No title", "Write a title people would click."))
    elif FILE_NAME.search(clean_title):
        items.append(_item("title", "warn", "The title looks like a file name", "Write a title people would click."))
    elif len(clean_title) > 70:
        items.append(_item("title", "tip", "Long title", "The Shorts feed cuts titles short, so put the hook in the first 40 letters."))
    else:
        items.append(_item("title", "ok", "Title looks good"))

    # Hashtags
    tags = HASHTAG.findall(f"{title} {description}")
    if len(tags) > 60:
        items.append(_item("hashtags", "warn", f"{len(tags)} hashtags", "With more than 60, YouTube ignores all of them. Keep 3 to 5."))
    elif len(tags) > 15:
        items.append(_item("hashtags", "warn", f"{len(tags)} hashtags", "That many looks like spam. Keep the best 3 to 5."))
    elif not tags:
        items.append(_item("hashtags", "tip", "No hashtags", "Add 2 or 3, like #shorts and one about the topic."))
    else:
        items.append(_item("hashtags", "ok", f"{len(tags)} hashtag{'s' if len(tags) > 1 else ''}"))

    # Whose video is it?
    channel = str(meta.get("channel") or "").strip()
    if channel.lower() in ("unknown", "na", "n/a", "none", "null"):
        channel = ""
    mine = bool(my_channel and channel and _channel_key(channel) == _channel_key(my_channel))
    saved = permissions.get(_channel_key(channel)) if channel else permissions.get(f"clip:{clip_name}")
    answer = (saved or {}).get("answer")
    if mine or answer == "own":
        items.append(_item("permission", "ok", "Your own video"))
    elif uploaded_by_you and not channel:
        items.append(_item("permission", "ok", "A video you uploaded", "Post it only if it is yours or you may use it."))
    elif answer == "yes":
        items.append(_item("permission", "ok", f"You have permission from {channel}"))
    else:
        who = channel or "the creator"
        items.append(_item("permission", "warn", f"Do you have permission from {who}?",
                           "Only post clips of videos you own or were allowed to use. Credit is not permission.",
                           "permission"))
    if channel and not (mine or answer == "own"):
        credit = str(meta.get("credit") or channel).lstrip("@")
        if _channel_key(credit) not in _channel_key(description) and _channel_key(channel) not in _channel_key(description):
            items.append(_item("credit", "warn", f"Name {channel} in the description", "Say where the clip comes from.", "credit"))
        else:
            items.append(_item("credit", "ok", "The creator is named"))

    # Music (a guess)
    likely, why = music_guess({**meta, "title": title, "description": description}, levels, duration)
    if likely:
        items.append(_item("music", "warn", "Music may be playing (a guess)",
                           f"{why} If there is a song, YouTube may block it or mute the sound."))
    else:
        items.append(_item("music", "ok", "No signs of music (a guess)", why))

    # Something of your own
    if not (mine or answer == "own" or (uploaded_by_you and not channel)):
        own = []
        if meta.get("edit") or meta.get("rerendered_from"):
            own.append("edits")
        if meta.get("cover_file"):
            own.append("a cover")
        if int(meta.get("sfx_count") or 0) > 0:
            own.append("sound effects")
        if own:
            items.append(_item("reuse", "ok", "Has something of your own", f"You added {', '.join(own)}."))
        else:
            items.append(_item("reuse", "warn", "Nothing of your own yet",
                               "YouTube may not pay for Shorts that are only someone else's video. Add your reaction, "
                               "a hook in your own words, stickers or sounds in Edit clip.", "edit"))

    # Cover and where it goes
    if meta.get("cover_file"):
        items.append(_item("cover", "ok", "Cover ready"))
    else:
        items.append(_item("cover", "tip", "No cover yet", "Without one, YouTube picks a frame from the middle.", "cover"))
    if on_youtube:
        items.append(_item("youtube", "ok", "Uploaded as private", "Only you can see it until you make it public."))
    return items


def summary(items: list[dict]) -> dict:
    stops = sum(1 for i in items if i["level"] == "stop")
    warns = sum(1 for i in items if i["level"] == "warn")
    if stops:
        text = f"Fix {stops} thing{'s' if stops > 1 else ''} first"
    elif warns:
        text = f"{warns} thing{'s' if warns > 1 else ''} to look at"
    else:
        text = "Ready to post"
    return {"stops": stops, "warns": warns, "text": text}


def add_credit(description: str, meta: dict) -> str:
    """The description with a credit line for the creator added at the end."""
    channel = str(meta.get("channel") or "").strip()
    credit = str(meta.get("credit") or "").strip() or f"@{channel}"
    line = f"Credit: {credit if credit.startswith('@') else '@' + credit}"
    if meta.get("source_url"):
        line += f" ({meta['source_url']})"
    text = description.rstrip()
    return (f"{text}\n\n{line}" if text else line)[:5000]
