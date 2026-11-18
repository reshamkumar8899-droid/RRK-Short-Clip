"""Topic ideas for batch mode."""

from __future__ import annotations

from . import llm
from .util import log, warn

PROMPT = """You brainstorm YouTube Shorts topics.

NICHE: {niche}
AUDIENCE: {audience}

Give {n} fresh, specific, scroll-stopping topics in this niche.
Each topic must be one short sentence (max 12 words), concrete, and answerable in 45 seconds.
Avoid anything in this already-used list: {seen}
No numbering, no duplicates, no vague words like "amazing" or "mind-blowing" alone.

Return ONLY JSON: {{"ideas": ["topic one", "topic two"]}}"""

FALLBACK = [
    "Why your savings account is quietly losing you money",
    "What actually happens inside your stomach when you eat spicy food",
    "The reason prices end in 9 everywhere",
    "Why you forget what you walked into a room for",
    "How one sheet of paper is made from a whole tree",
    "Why airplane windows are round and not square",
    "The real reason your phone battery dies faster in winter",
    "Why hotel room rates change every few minutes",
    "What the inside of a pencil actually is",
    "Why you always feel tired at 3pm",
]


def generate(n: int, cfg, seen: list[str]) -> list[str]:
    if not llm.available(cfg):
        log("no LLM key -> built-in topic list")
        fresh = [t for t in FALLBACK if t not in seen]
        return (fresh + [f"{cfg('niche', 'facts')} part {i}" for i in range(1, n + 1)])[:n]

    prompt = PROMPT.format(
        niche=cfg("niche", ""),
        audience=cfg("audience", ""),
        n=n,
        seen="; ".join(seen[-40:]) or "none",
    )
    try:
        data = llm.chat_json(prompt, cfg, max_tokens=4000)
        ideas = [str(i).strip() for i in (data.get("ideas") or []) if str(i).strip()]
        if ideas:
            return ideas[:n]
    except Exception as exc:  # noqa: BLE001
        warn(f"idea generation failed ({exc})")
    return [t for t in FALLBACK if t not in seen][:n]
