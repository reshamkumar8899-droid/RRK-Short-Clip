"""Parse YouTube/Twitch live-chat replays into engagement spikes.

yt-dlp writes a finished stream's chat next to the video as
`<name>.live_chat.json`. YouTube's replay actions carry `videoOffsetTimeMsec`;
Twitch/tools like chat-downloader use `content_offset_seconds` / `time_in_seconds`.
This module accepts those shapes and turns message counts into 0..1 scores.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from .util import log, warn

CHAT_BUCKET = 10.0
CHAT_WINDOW = 30.0


def find_chat_file(source: Path | None) -> Path | None:
    """The chat replay next to a downloaded video, if there is one."""
    if source is None:
        return None
    source = Path(source)
    candidates = [
        source.with_name(source.stem + ".live_chat.json"),
        source.with_suffix(".live_chat.json"),
        source.with_name(source.stem + ".chat.json"),
        source.with_suffix(".chat.json"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    matches = sorted(
        source.parent.glob(f"{source.stem}*.live_chat.json"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    return matches[0] if matches else None


def _read_replay(path: Path) -> list:
    """Every chat action in the file.

    yt-dlp writes JSON Lines (one action per line); other tools write a single
    JSON document. A truncated last line is skipped instead of losing the replay.
    """
    text = path.read_text(encoding="utf-8-sig")
    try:
        data = json.loads(text)
        return data if isinstance(data, list) else [data]
    except ValueError:
        pass
    rows: list = []
    bad = 0
    # Not splitlines(): chat text may hold U+2028, which is legal inside JSON.
    for line in text.split("\n"):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            bad += 1
    if not rows:
        raise ValueError("no readable chat actions")
    if bad:
        warn(f"chat replay: skipped {bad} unreadable line(s) in {path.name}")
    return rows


def _seconds(value) -> float | None:
    try:
        return float(value) / 1000.0
    except (TypeError, ValueError):
        return None


def _weight(node: dict) -> float:
    if "liveChatPaidMessageRenderer" in node or "liveChatPaidStickerRenderer" in node:
        return 3.0
    if "liveChatMembershipItemRenderer" in node:
        return 2.0
    if "liveChatTextMessageRenderer" in node:
        return 1.0
    return 0.0


def _walk(node, offset: float | None, out: list[tuple[float, float]]) -> None:
    if isinstance(node, dict):
        # Twitch VOD chat and chat-downloader output.
        for key in ("content_offset_seconds", "time_in_seconds", "offset_seconds"):
            value = node.get(key)
            if isinstance(value, (int, float)):
                out.append((float(value), 1.0))
                return

        action = node.get("replayChatItemAction")
        if isinstance(action, dict):
            when = _seconds(action.get("videoOffsetTimeMsec"))
            if when is not None:
                offset = when
            for child in action.get("actions") or []:
                _walk(child, offset, out)
            return

        weight = _weight(node)
        if weight:
            renderer = next(
                value for key, value in node.items()
                if key.startswith("liveChat") and isinstance(value, dict)
            )
            when = _seconds(renderer.get("videoOffsetTimeMsec"))
            if when is None:
                when = offset
            if when is not None:
                out.append((when, weight))
            return

        for value in node.values():
            _walk(value, offset, out)
    elif isinstance(node, list):
        for item in node:
            _walk(item, offset, out)


def _offset_sidecar(source: Path) -> float:
    sidecar = source.with_name(source.stem + ".chat_offset.json")
    if not sidecar.exists():
        return 0.0
    try:
        data = json.loads(sidecar.read_text(encoding="utf-8-sig"))
        return float(data.get("offset") or 0.0)
    except (OSError, TypeError, ValueError):
        return 0.0


def messages(source: Path | None) -> list[tuple[float, float]]:
    """Every chat message as (seconds into the saved video, weight); [] without a replay."""
    path = find_chat_file(source)
    if path is None:
        return []
    try:
        data = _read_replay(path)
    except (OSError, ValueError) as exc:
        warn(f"could not read the chat replay ({path.name}: {exc})")
        return []
    entries: list[tuple[float, float]] = []
    _walk(data, None, entries)
    offset = _offset_sidecar(Path(source)) if source is not None else 0.0
    return [(when - offset, weight) for when, weight in entries]


def spikes(source: Path | None, duration: float, cfg=None) -> list[tuple[float, float]]:
    """(time, 0..1 score) buckets, or [] when there is no chat replay."""
    path = find_chat_file(source)
    if path is None or duration <= 0:
        return []
    try:
        data = _read_replay(path)
    except (OSError, ValueError) as exc:
        warn(f"could not read the chat replay ({path.name}: {exc})")
        return []

    entries: list[tuple[float, float]] = []
    _walk(data, None, entries)
    if not entries:
        return []

    offset = _offset_sidecar(Path(source)) if source is not None else 0.0
    bucket = float(cfg("moments.chat_bucket", CHAT_BUCKET)) if cfg else CHAT_BUCKET
    window = float(cfg("moments.chat_window", CHAT_WINDOW)) if cfg else CHAT_WINDOW
    bucket = max(1.0, bucket)
    window = max(bucket, window)
    bins = max(1, int(math.ceil(duration / bucket)))
    counts = [0.0] * bins
    for when, weight in entries:
        moment = when - offset
        if 0.0 <= moment < duration:
            counts[min(bins - 1, int(moment // bucket))] += weight

    half = max(1, int(round(window / (2.0 * bucket))))
    smooth: list[float] = []
    for index in range(bins):
        low = max(0, index - half)
        high = min(bins, index + half + 1)
        smooth.append(sum(counts[low:high]) / (high - low))
    peak = max(smooth) if smooth else 0.0
    if peak <= 0:
        return []

    scores = [
        ((index + 0.5) * bucket, round(value / peak, 4))
        for index, value in enumerate(smooth)
    ]
    log(
        f"chat replay: {len(entries)} messages from {path.name}; "
        f"peak {peak:.1f} weighted messages per {bucket:.0f}s bucket"
    )
    return scores
