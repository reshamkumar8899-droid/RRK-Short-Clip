"""Named upload presets from config.json.

Each template can set the platform, privacy, title/description affixes and extra
tags. A missing list falls back to one safe YouTube-private preset.
"""

from __future__ import annotations

DEFAULT_TEMPLATE = {
    "name": "YouTube Private",
    "platform": "youtube",
    "privacy": "private",
}


def load(cfg) -> list[dict]:
    raw = cfg("upload.templates", None)
    if not isinstance(raw, list):
        return [dict(DEFAULT_TEMPLATE)]
    templates = []
    for row in raw:
        if isinstance(row, dict) and str(row.get("name") or "").strip():
            templates.append(dict(row))
    return templates or [dict(DEFAULT_TEMPLATE)]


def find(cfg, name: str) -> dict | None:
    wanted = str(name or "").strip().lower()
    for template in load(cfg):
        if str(template.get("name") or "").strip().lower() == wanted:
            return template
    return None


def names(cfg) -> list[str]:
    return [str(template.get("name") or "").strip() for template in load(cfg)]


def apply(meta: dict, template: dict) -> dict:
    """Return a copy of `meta` with the template's text overrides applied."""
    out = dict(meta)
    title_prefix = str(template.get("title_prefix") or "")
    title_suffix = str(template.get("title_suffix") or "")
    if title_prefix or title_suffix:
        out["title"] = f"{title_prefix}{out.get('title') or ''}{title_suffix}"[:100]

    desc_prefix = str(template.get("description_prefix") or "")
    desc_suffix = str(template.get("description_suffix") or "")
    if desc_prefix or desc_suffix:
        out["description"] = (
            f"{desc_prefix}{out.get('description') or ''}{desc_suffix}"
        ).strip()

    extra_tags = template.get("tags") or []
    if isinstance(extra_tags, list):
        tags = [str(tag).strip().lower() for tag in extra_tags if str(tag).strip()]
        for tag in out.get("tags") or []:
            tag = str(tag).strip().lower()
            if tag and tag not in tags:
                tags.append(tag)
        out["tags"] = tags[:15]
    return out
