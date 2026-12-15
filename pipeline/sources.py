"""Optional channel metadata: credit, source URL and facecam framing.

`allowed_sources` is now just a convenience map. A channel does not have to be
listed: unknown channels are accepted with a default credit, so clips can be made
from any source. Nothing here grants or checks permission.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class Source:
    name: str
    facecam: str = ""
    credit: str = ""
    url: str = ""
    campaign: str = ""
    notes: str = ""
    # The UC... id. Optional, used by `fetch` to match an exact channel identity.
    channel_id: str = ""


def normalize(name: str) -> str:
    """'@Aansh.ai', 'aansh_ai' and 'https://youtube.com/@aansh.ai' are one channel."""
    text = str(name).strip().lower()
    if "://" in text or text.startswith("www."):
        text = re.sub(r"^https?://", "", text)
        text = text.rstrip("/").split("/")[-1]
    text = text.lstrip("@")
    return re.sub(r"[\s_.\-]+", "", text)


def load(cfg) -> dict[str, Source]:
    raw = cfg("allowed_sources", {}) or {}
    if not isinstance(raw, dict):
        raise ValueError(
            "allowed_sources in config.json must be an object keyed by channel name, "
            'e.g. {"aansh.ai": {"facecam": "40:40:400:400"}}'
        )
    sources: dict[str, Source] = {}
    for name, data in raw.items():
        data = data or {}
        if not isinstance(data, dict):
            raise ValueError(f'allowed_sources["{name}"] must be an object, not {type(data).__name__}')
        sources[normalize(name)] = Source(
            name=str(name),
            facecam=str(data.get("facecam") or ""),
            credit=str(data.get("credit") or "@" + str(name).lstrip("@")),
            url=str(data.get("url") or "").strip(),
            campaign=str(data.get("campaign") or ""),
            notes=str(data.get("notes") or ""),
            channel_id=str(data.get("channel_id") or "").strip(),
        )
    return sources


def resolve(cfg, channel: str) -> Source:
    """Return metadata for `channel`, or a default entry when it is not listed.

    This is deliberately non-blocking: the old allow-list gate has been removed.
    """
    wanted = str(channel or "").strip()
    sources = load(cfg)
    key = normalize(wanted)
    if key and key in sources:
        return sources[key]
    if not wanted or wanted.lower() == "unknown":
        # The user's own file: there is nobody to credit.
        return Source(name="unknown")
    return Source(name=wanted, credit="@" + wanted.lstrip("@"))
