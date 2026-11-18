"""Reasons a finished video must not be published.

These are the placeholder guards that used to live inline in `make.py`. They are
here so `make`, the queue and the YouTube publisher all apply the same rule -
a video that says so in its own metadata is not fit for the public feed.
"""

from __future__ import annotations


def blockers_for(meta: dict) -> list[str]:
    """Read a sidecar and describe what stops it being uploaded (empty = clear)."""
    blockers: list[str] = []

    source = str(meta.get("script_source") or meta.get("source_script") or "")
    if source == "offline":
        blockers.append("the script came from the offline template (no LLM key)")

    silent = meta.get("silent_scenes") or []
    if silent:
        listed = ", ".join(map(str, silent))
        blockers.append(f"no voiceover in scene(s) {listed} (TTS fell back to silence)")

    return blockers
