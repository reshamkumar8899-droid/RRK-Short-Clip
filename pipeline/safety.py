"""Checks that run before a clip may be approved or published.

The allow-list alone says *who* may be clipped. These checks answer the two
questions that decide whether it may go out at all:

1. does the channel's allow-list entry record a permission type and a proof?
2. does the sidecar describe the video well enough to publish it honestly
   (a credit line, the source link, a title that fits)?

Both are re-run at publish time, not just at approve time, because config.json
can change between the two.
"""

from __future__ import annotations

import re

from . import sources
from .util import warn

TITLE_LIMIT = 100


def permission_type_of(cfg, channel: str) -> str:
    entry = _raw_entry(cfg, channel)
    return str(entry.get("permission_type") or "").strip().lower()


def proof_of(cfg, channel: str) -> str:
    entry = _raw_entry(cfg, channel)
    return str(entry.get("proof") or "").strip()


def _raw_entry(cfg, channel: str) -> dict:
    """The allow-list entry as written in config.json (not the Source dataclass)."""
    raw = cfg("allowed_sources", {}) or {}
    if not isinstance(raw, dict):
        return {}
    key = sources.normalize(channel)
    for name, data in raw.items():
        if sources.normalize(name) == key and isinstance(data, dict):
            return data
    return {}


def permission_ok(cfg, channel: str, permission_type: str = "", proof: str = "") -> bool:
    """True when the allow-list entry (or the override) carries permission + proof.

    `permission_type` / `proof` let `approve` supply them explicitly when the
    config has not been updated yet; they are recorded with the approval.
    """
    from .queue import PERMISSION_TYPES

    kind = (permission_type or permission_type_of(cfg, channel)).strip().lower()
    evidence = (proof or proof_of(cfg, channel)).strip()

    if not kind:
        warn(
            f"allowed_sources[{channel!r}] has no permission_type. Add one of "
            f"{' / '.join(PERMISSION_TYPES)} - it records why clipping this channel is allowed"
        )
        return False
    if kind not in PERMISSION_TYPES:
        warn(
            f"allowed_sources[{channel!r}].permission_type is {kind!r}, which is not one of "
            f"{' / '.join(PERMISSION_TYPES)}"
        )
        return False
    if not evidence:
        warn(
            f"allowed_sources[{channel!r}] has no proof. Record where the permission lives "
            "(a campaign page, a written reply, a public policy URL) so it can be shown later"
        )
        return False
    return True


def check_publishable(cfg, meta: dict, stage: str = "publish") -> str:
    """Raise when the sidecar is not fit to publish. Returns the credit line used."""
    from .queue import QueueError

    channel = str(meta.get("channel") or "").strip()
    if not channel:
        raise QueueError(f"cannot {stage}: the sidecar has no channel, so nothing can be re-checked")

    # 1. Still on the allow-list - the entry may have been removed since rendering.
    allowed = sources.resolve(cfg, channel)

    credit = str(meta.get("credit") or allowed.credit or "").strip()
    source_url = str(meta.get("source_url") or allowed.url or "").strip()
    description = str(meta.get("description") or "")
    title = str(meta.get("title") or "")

    # 2. Attribution must be visible in the description. A credit in the frame but
    # not in the description is the shape most campaigns reject.
    problems = []
    if not credit:
        problems.append("no credit line (add credit to allowed_sources or the sidecar)")
    elif credit.lstrip("@") not in description:
        problems.append(f'the description does not contain the credit "{credit}"')
    if not source_url:
        problems.append("no source link (add url to allowed_sources[<channel>])")
    elif source_url not in description:
        problems.append(f"the description does not contain the source link {source_url}")

    if not title.strip():
        problems.append("no title")
    elif len(title) > TITLE_LIMIT:
        problems.append(f"the title is {len(title)} characters, the limit is {TITLE_LIMIT}")

    if problems:
        listed = "\n".join(f"  - {p}" for p in problems)
        raise QueueError(f"cannot {stage}, the clip is not publishable:\n{listed}")

    return credit


def describe_blockers(cfg, meta: dict) -> list[str]:
    """Same checks as `check_publishable`, but as a list (used by `queue list`)."""
    from .queue import QueueError

    try:
        check_publishable(cfg, meta, stage="publish")
    except QueueError as exc:
        return [line.strip()[2:] for line in str(exc).splitlines()[1:] if line.strip()]
    return []


def sanitize(text: str) -> str:
    """Strip anything that looks like a credential before it reaches a log line."""
    return re.sub(r"(ya29\.[\w-]+|AIza[\w-]+|1//[\w-]+)", "***", str(text))
