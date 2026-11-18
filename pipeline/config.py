"""Config + environment loading."""

from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env(path: Path | None = None) -> None:
    """Read KEY=VALUE lines from .env into os.environ (never overwriting real env)."""
    p = Path(path) if path else ROOT / ".env"
    if not p.exists():
        return
    for raw in p.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


class Cfg:
    """Thin dotted-path wrapper around config.json."""

    def __init__(self, data: dict):
        self.data = data

    def __call__(self, dotted: str, default=None):
        cur = self.data
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def __getitem__(self, key):
        return self.data[key]

    def dir(self, dotted: str, default: str) -> Path:
        p = Path(self(dotted, default))
        p = p if p.is_absolute() else ROOT / p
        p.mkdir(parents=True, exist_ok=True)
        return p

    def file(self, dotted: str, default: str) -> Path:
        p = Path(self(dotted, default))
        return p if p.is_absolute() else ROOT / p


def load_config(path: Path | None = None) -> Cfg:
    load_env()
    p = Path(path) if path else ROOT / "config.json"
    data = json.loads(p.read_text(encoding="utf-8-sig"))
    return Cfg(data)
