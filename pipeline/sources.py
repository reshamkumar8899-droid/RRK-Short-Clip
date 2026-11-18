"""Who am I allowed to clip, and how is that streamer's facecam framed?

Clipping someone else's stream is only lawful when the streamer gave permission or
runs an official clipping campaign. `allowed_sources` in config.json *is* the
allow-list: anything not named there is refused, with a message that says so.

Shape of config.json:

    "allowed_sources": {
      "aansh.ai": {
        "facecam": "40:40:400:400",
        "credit": "@aansh.ai",
        "url": "https://youtube.com/@aansh.ai",
        "campaign": "Whop Content Rewards",
        "notes": "20-60s only, credit in the description, never repost a full VOD"
      }
    }
"""

from __future__ import annotations

import re
from dataclasses import dataclass


class Refused(RuntimeError):
    """A source that is not on the allow-list. Deliberately loud and specific."""


@dataclass
class Source:
    name: str
    facecam: str = ""
    credit: str = ""
    url: str = ""
    campaign: str = ""
    notes: str = ""
    # The UC... id. Optional, but when set it is the identity `fetch` matches on:
    # a display name can be changed or copied by somebody else, an id cannot.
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
    """The allow-list check. Raises Refused for anything not explicitly permitted."""
    sources = load(cfg)
    if not sources:
        raise Refused(
            "no allowed_sources in config.json, so nothing may be clipped. Add the streamer "
            "only if they gave you permission or run an official clipping campaign:\n"
            '  "allowed_sources": {\n'
            '    "<channel>": {"facecam": "x:y:w:h", "credit": "@<channel>",\n'
            '                  "campaign": "<campaign name>", "notes": "<their rules>"}\n'
            "  }"
        )
    if not str(channel).strip():
        allowed = ", ".join(sorted(s.name for s in sources.values()))
        raise Refused(
            f"no --channel given. Pass the streamer's name so it can be checked against "
            f"allowed_sources. Allowed: {allowed}"
        )
    key = normalize(channel)
    if key in sources:
        return sources[key]
    allowed = ", ".join(sorted(s.name for s in sources.values()))
    raise Refused(
        f"refusing to clip '{channel}': not in allowed_sources. Allowed: {allowed}.\n"
        "Add it to config.json only if that streamer gave you permission or runs an official "
        "clipping campaign, and record their rules in its \"notes\"."
    )
