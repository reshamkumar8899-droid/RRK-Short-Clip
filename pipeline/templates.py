"""Saved templates: upload presets from config.json, and look templates on disk.

Upload presets (config.json `upload.templates`) set the platform, privacy,
title/description affixes and extra tags. A missing list falls back to one safe
YouTube-private preset.

Look templates are JSON files in `templates/`. Each holds only the visual
settings from config.json (`LOOK_KEYS`), so `run.py clip --template NAME`
reproduces a saved look for one run without editing config.json.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .util import warn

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


# ------------------------------------------------------------------- look templates

ROOT = Path(__file__).resolve().parent.parent
NAME_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")

# The only settings a look template may hold, named exactly as in config.json.
# `bottom` is CLI-only in config; it records the b-roll input for this look.
LOOK_KEYS = (
    "layout",
    "split_ratio",
    "captions",
    "caption",
    "words_per_caption",
    "hook",
    "watermark",
    "bottom",
    "sfx",
    "music_volume",
)


class LookError(RuntimeError):
    """A look template that cannot be used. The message always says why."""


def look_dir() -> Path:
    """The saved-look folder (`templates/` at the project root)."""
    return ROOT / "templates"


def valid_name(name: str) -> bool:
    return bool(NAME_RE.fullmatch(str(name or "")))


def check_name(name: str) -> str:
    text = str(name or "").strip()
    if not valid_name(text):
        raise LookError(
            f"{text!r} is not a template name - use letters, numbers, dash and "
            "underscore only (no spaces, dots or path characters)"
        )
    return text


def _path(name: str, folder: Path | None = None) -> Path:
    return (Path(folder) if folder else look_dir()) / f"{check_name(name)}.json"


def snapshot(cfg) -> dict:
    """The current look settings from config, copied so later edits do not leak."""
    data: dict = {}
    for key in LOOK_KEYS:
        value = cfg(key, None)
        if key == "layout":
            data["layout"] = {
                "style": str(cfg("layout.style", "card") or "card"),
                "split_ratio": cfg("layout.split_ratio", 0.35),
            }
        elif key in ("caption", "words_per_caption") and value is None:
            continue
        elif key == "hook":
            data["hook"] = {"enabled": bool(cfg("hook.enabled", True))}
        elif key == "sfx":
            data["sfx"] = {"enabled": bool(cfg("sfx.enabled", False))}
        elif key == "bottom":
            data["bottom"] = str(cfg("bottom", "") or "")
        elif key == "music_volume":
            data["music_volume"] = cfg("music_volume", 0.1)
        elif isinstance(value, dict):
            data[key] = json.loads(json.dumps(value))
        else:
            data[key] = value
    return data


def save(cfg, name: str, folder: Path | None = None) -> Path:
    """Write the current look settings to `templates/<name>.json`."""
    path = _path(name, folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"name": path.stem, **snapshot(cfg)}
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return path


def list_names(folder: Path | None = None) -> list[str]:
    """Saved template names, sorted; a missing folder simply has none."""
    base = Path(folder) if folder else look_dir()
    if not base.is_dir():
        return []
    return sorted(
        path.stem
        for path in base.glob("*.json")
        if path.is_file() and valid_name(path.stem)
    )


def load_look(name: str, folder: Path | None = None) -> dict:
    """Read one saved look, dropping (and warning about) anything unrecognised."""
    path = _path(name, folder)
    if not path.exists():
        known = ", ".join(list_names(folder)) or "none yet"
        raise LookError(f"no saved template {path.stem!r} in {path.parent} (saved: {known})")
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise LookError(f"could not read template {path.stem!r}: {exc}") from None
    if not isinstance(raw, dict):
        raise LookError(f"template {path.stem!r} must be a JSON object")

    look: dict = {}
    for key, value in raw.items():
        if key == "name":
            continue
        if key not in LOOK_KEYS:
            warn(f"template {path.stem!r}: ignoring unknown key {key!r}")
            continue
        look[key] = value
    return look


class _LookCfg:
    """cfg with a template's look settings layered over the real config."""

    def __init__(self, base, overlay: dict):
        self._base = base
        self._overlay = overlay

    def __call__(self, dotted: str, default=None):
        head = dotted.split(".")[0]
        if head in self._overlay:
            cur = self._overlay[head]
            for part in dotted.split(".")[1:]:
                if not isinstance(cur, dict) or part not in cur:
                    return self._base(dotted, default)
                cur = cur[part]
            return cur
        return self._base(dotted, default)

    def __getitem__(self, key):
        return self(key)

    def dir(self, dotted: str, default: str) -> Path:
        return self._base.dir(dotted, default)

    def file(self, dotted: str, default: str) -> Path:
        return self._base.file(dotted, default)


def apply_look(cfg, look: dict):
    """A cfg that reads the template's look settings for this run only."""
    return _LookCfg(cfg, look)

