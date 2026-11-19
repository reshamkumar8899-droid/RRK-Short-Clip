"""Sound effects: pick a few licensed files and mix them under the voice.

Everything here is local. The folder is `assets/sfx`; when it is empty (a fresh
checkout) the feature is a silent no-op, never an error. Effects are trimmed,
scaled, and delayed to their moment, then mixed with `normalize=0` so the voice
level is untouched - the configured volume only ever applies to the effects.
"""

from __future__ import annotations

import random
from pathlib import Path

from .util import warn

EXTS = (".mp3", ".wav", ".m4a", ".ogg")
# The voice is the programme; an effect may accent it, never compete with it.
MAX_VOLUME = 0.6
MAX_LENGTH = 0.8  # seconds per effect
HOOK_AT = 0.25  # first effect lands with the hook, not on the first syllable
MIN_SPACING = 1.0


def enabled(cfg) -> bool:
    return bool(cfg("sfx.enabled", False))


def folder(cfg) -> Path:
    return cfg.dir("paths.assets", "assets") / "sfx"


def files(cfg) -> list[Path]:
    """Every usable effect file, sorted so a run is reproducible."""
    root = folder(cfg)
    if not root.exists():
        return []
    return sorted(p for p in root.iterdir() if p.is_file() and p.suffix.lower() in EXTS)


def count(cfg) -> int:
    return len(files(cfg))


def volume(cfg) -> float:
    try:
        value = float(cfg("sfx.volume", 0.5))
    except (TypeError, ValueError):
        value = 0.5
    return min(MAX_VOLUME, max(0.0, value))


def max_per_clip(cfg) -> int:
    try:
        value = int(cfg("sfx.max_per_clip", 3))
    except (TypeError, ValueError):
        value = 3
    return max(0, value)


def choose(
    cfg,
    effects: list[Path],
    peaks: list[tuple[float, float]],
    hook: bool = True,
    rng: random.Random | None = None,
) -> list[dict]:
    """Effects to place: `[{"path", "at", "volume"}]` (empty when disabled/empty)."""
    limit = max_per_clip(cfg)
    if not enabled(cfg):
        return []
    if not effects:
        return []
    if limit <= 0:
        return []

    rng = rng or random.Random()
    slots: list[float] = []
    if hook:
        slots.append(HOOK_AT)
    for when, _score in peaks:
        if len(slots) >= limit:
            break
        spot = max(0.0, float(when))
        if all(abs(spot - taken) >= MIN_SPACING for taken in slots):
            slots.append(round(spot, 3))
    slots = slots[:limit]

    picked = []
    for index, at in enumerate(slots):
        picked.append({"path": rng.choice(effects), "at": at, "volume": volume(cfg), "_i": index})
    return picked


def peak_times(
    series: list[tuple[float, float]], start: float, length: float, limit: int
) -> list[float]:
    """The loudest moments inside [start, start+length], as clip-relative seconds."""
    inside = [(float(when) - start, value) for when, value in series if start <= when < start + length]
    inside.sort(key=lambda pair: pair[1], reverse=True)
    picked: list[float] = []
    for when, _value in inside:
        if when < 0:
            continue
        if all(abs(when - taken) >= MIN_SPACING for taken in picked):
            picked.append(round(when, 3))
        if len(picked) >= max(0, limit):
            break
    return picked


def mix_graph(
    cfg,
    effects: list[dict],
    voice_label: str,
    first_input: int,
) -> tuple[list[str], str]:
    """(extra ffmpeg inputs, filter chain ending in [aout]) for the picked effects."""
    if not effects:
        return [], ""

    inputs: list[str] = []
    chains: list[str] = []
    labels = [voice_label]
    for offset, effect in enumerate(effects, start=first_input):
        inputs += ["-i", str(effect["path"])]
        delay = max(0, int(round(float(effect["at"]) * 1000)))
        level = min(MAX_VOLUME, max(0.0, float(effect.get("volume", 0.5))))
        chains.append(
            f"[{offset}:a]aresample=48000,aformat=channel_layouts=stereo,"
            f"atrim=0:{MAX_LENGTH},asetpts=PTS-STARTPTS,volume={level:.3f},"
            f"adelay={delay}:all=1[fx{offset}]"
        )
        labels.append(f"[fx{offset}]")
    chains.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=first:normalize=0[aout]")
    return inputs, ";".join(chains)
