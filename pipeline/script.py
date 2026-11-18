"""Turn a topic into a structured, scene-by-scene script."""

from __future__ import annotations

import json

from . import llm
from .util import log, warn

PROMPT = """You write YouTube Shorts scripts. Fast, factual, no filler.

NICHE: {niche}
AUDIENCE: {audience}
TONE: {tone}

Write a script about: {topic}

Rules:
- 6 to 8 scenes. Each scene is 1-2 short spoken sentences, 10-20 words.
- Scene 1 is a scroll-stopping hook. No greeting, no "in this video", no "welcome back".
- One idea per scene. No repetition. The last scene lands a punchy payoff, 5 words of CTA max.
- Total spoken words between 100 and 150 (that is about 45-60 seconds).
- Never invent fake statistics, dates or studies. Prefer mechanics and vivid comparisons.
- "visual" = 2-4 word stock footage search query that literally shows the scene (concrete
  objects or actions, filmable, no text, no logos, no brand names).
- "title": under 60 characters, curiosity driven, no emoji, no all-caps words.
- "description": 1-2 sentences, then 3 relevant hashtags, then "#Shorts".
- "tags": 8-12 lowercase keywords.

Return ONLY this JSON, nothing else:
{{
  "title": "string",
  "description": "string",
  "tags": ["string"],
  "scenes": [{{"text": "spoken line", "visual": "stock query"}}]
}}"""


def build(topic: str, cfg) -> dict:
    if llm.available(cfg):
        prompt = PROMPT.format(
            niche=cfg("niche", ""),
            audience=cfg("audience", ""),
            tone=cfg("tone", ""),
            topic=topic,
        )
        try:
            data = llm.chat_json(prompt, cfg, max_tokens=8000)
            result = validate(data, topic)
            result["model"] = llm.LAST_MODEL or str(cfg("llm.model", "") or "")
            return result
        except Exception as exc:  # noqa: BLE001 - fall back rather than lose the run
            warn(f"LLM script failed ({exc}); using offline template")
    else:
        log("no LLM key configured -> offline template script")
    return offline(topic)


def validate(data: dict, topic: str) -> dict:
    scenes = []
    for scene in data.get("scenes") or []:
        text = str(scene.get("text", "")).strip()
        visual = str(scene.get("visual", "")).strip()
        if text:
            scenes.append({"text": text, "visual": visual or topic})
    if len(scenes) < 4:
        raise ValueError(f"only {len(scenes)} usable scenes")

    words = sum(len(s["text"].split()) for s in scenes)
    if words > 190:
        raise ValueError(f"script too long ({words} words)")

    tags = [str(t).strip().lower() for t in (data.get("tags") or []) if str(t).strip()][:14]
    description = str(data.get("description", "")).strip()
    if "#shorts" not in description.lower():
        description = (description + "\n\n#Shorts").strip()

    return {
        "topic": topic,
        "title": str(data.get("title") or topic)[:100].strip(),
        "description": description,
        "tags": tags,
        "scenes": scenes,
        "words": words,
        "source": "llm",
    }


def offline(topic: str) -> dict:
    """Zero-key fallback so the pipeline is testable before any API setup."""
    scenes = [
        {
            "text": f"Here is something almost nobody gets right about {topic}.",
            "visual": "close up hands working",
        },
        {
            "text": "Your brain takes the shortcut every single time, and it never tells you.",
            "visual": "person thinking window",
        },
        {
            "text": "The shortcut saves energy now and quietly costs you later.",
            "visual": "clock ticking macro",
        },
        {
            "text": "Once you see the pattern, you cannot unsee it.",
            "visual": "eyes close up macro",
        },
        {
            "text": "So the next time it happens, you will know exactly what is going on.",
            "visual": "city street walking night",
        },
        {
            "text": "That is the whole trick. Nothing more.",
            "visual": "sunset silhouette horizon",
        },
    ]
    words = sum(len(s["text"].split()) for s in scenes)
    return {
        "topic": topic,
        "title": topic[:60],
        "description": f"A quick look at {topic}.\n\n#facts #didyouknow #Shorts",
        "tags": ["facts", "didyouknow", "shorts", "psychology", "science"],
        "scenes": scenes,
        "words": words,
        "source": "offline",
    }


def dumps(data: dict) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False)
