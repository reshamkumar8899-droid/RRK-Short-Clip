"""Titles, tags and hashtags from vidIQ, through its official MCP service.

The vidIQ browser extension only works inside an open YouTube page. vidIQ offers
the same data to programs at mcp.vidiq.com with a personal, read-only API key.

Two tools are used per clip, 5 credits each: keyword research and title ideas.
vidIQ never sees the clip, only a draft title, description and search phrase, so
its titles can promise things the clip does not show. The configured LLM therefore
checks them against the transcript before one is used.

Whatever goes wrong here, the caller keeps its own draft.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import requests

from . import llm
from .config import ROOT
from .util import log, warn

ENDPOINT = "https://mcp.vidiq.com/mcp"
KEY_NAME = "VIDIQ_API_KEY"
KEYWORDS = "vidiq_keyword_research"
TITLES = "vidiq_generate_titles"
BALANCE = "vidiq_balance"

# A rejected key or an empty balance fails for every clip, so it is asked only once.
_off = ""


class VidiqError(RuntimeError):
    """vidIQ could not answer. The message says why and never holds the key."""


def key() -> str:
    return os.environ.get(KEY_NAME, "").strip()


def enabled(cfg) -> bool:
    return bool(key()) and bool(cfg("vidiq.enabled", True))


# -------------------------------------------------------------------- the service


class Client:
    """The small part of MCP that calling a tool needs."""

    def __init__(self, api_key: str):
        self._http = requests.Session()
        self._http.headers.update({
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        })
        self._number = 0
        started = self._ask("initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "shorts-studio", "version": "1.0"},
        })
        self._http.headers["MCP-Protocol-Version"] = str(started.get("protocolVersion") or "2025-06-18")
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        listed = self._ask("tools/list", {}).get("tools") or []
        self.tools = {tool["name"]: tool.get("inputSchema") or {} for tool in listed if tool.get("name")}

    def _post(self, message: dict) -> requests.Response:
        try:
            response = self._http.post(ENDPOINT, json=message, timeout=(15, 90), allow_redirects=False)
        except requests.RequestException as exc:
            raise VidiqError(f"vidIQ could not be reached ({type(exc).__name__})") from None
        if response.status_code in (401, 403):
            raise VidiqError("vidIQ refused the key. Create a new one in vidIQ under Account Settings > MCP")
        if response.status_code == 429:
            raise VidiqError("vidIQ asks to slow down (too many requests)")
        if not response.ok:
            raise VidiqError(f"vidIQ answered HTTP {response.status_code}")
        session = response.headers.get("Mcp-Session-Id")
        if session:
            self._http.headers["Mcp-Session-Id"] = session
        return response

    def _ask(self, method: str, params: dict) -> dict:
        self._number += 1
        response = self._post({"jsonrpc": "2.0", "id": self._number, "method": method, "params": params})
        for message in _messages(response):
            if message.get("id") != self._number:
                continue
            if "error" in message:
                raise VidiqError(f"vidIQ: {str((message['error'] or {}).get('message'))[:200]}")
            return message.get("result") or {}
        raise VidiqError("vidIQ sent an empty answer")

    def call(self, tool: str, **arguments):
        """Run one tool and return its data."""
        if tool not in self.tools:
            raise VidiqError(f"this vidIQ key does not offer {tool}")
        known = self.tools[tool].get("properties")
        if known:
            arguments = {name: value for name, value in arguments.items() if name in known}
        result = self._ask("tools/call", {"name": tool, "arguments": arguments})
        text = "\n".join(
            str(part.get("text") or "") for part in result.get("content") or [] if part.get("type") == "text"
        )
        if result.get("isError"):
            raise VidiqError(f"vidIQ: {text.strip()[:200] or 'the request failed'}")
        if result.get("structuredContent"):
            return result["structuredContent"]
        try:
            return json.loads(text)
        except ValueError:
            raise VidiqError("vidIQ's answer could not be read") from None


def _messages(response: requests.Response) -> list[dict]:
    """The JSON-RPC messages of a plain or an event-stream answer."""
    text = response.content.decode("utf-8", "replace")
    if "text/event-stream" in response.headers.get("Content-Type", ""):
        bodies = [
            "\n".join(line[5:].lstrip() for line in event.split("\n") if line.startswith("data:"))
            for event in text.replace("\r\n", "\n").split("\n\n")
        ]
    else:
        bodies = [text]
    found: list[dict] = []
    for body in bodies:
        try:
            data = json.loads(body)
        except ValueError:
            continue
        found += [item for item in (data if isinstance(data, list) else [data]) if isinstance(item, dict)]
    return found


# ------------------------------------------------------------------- the answers


def _walk(data):
    if isinstance(data, dict):
        yield data
        for value in data.values():
            yield from _walk(value)
    elif isinstance(data, list):
        for value in data:
            yield from _walk(value)


def _number(row: dict, *names: str) -> float:
    for name in names:
        value = row.get(name)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return 0.0


def read_titles(data) -> list[tuple[str, float]]:
    """[(title, score)], best first."""
    found: dict[str, float] = {}
    for row in _walk(data):
        title = row.get("title")
        score = _number(row, "score", "titleScore", "overallScore")
        if isinstance(title, str) and title.strip():
            clean = " ".join(re.sub(r"[<>]", "", title).split())
            if len(clean) <= 100:
                found[clean] = max(score, found.get(clean, 0.0))
    return sorted(found.items(), key=lambda item: item[1], reverse=True)[:12]


def read_keywords(data) -> list[tuple[str, float]]:
    """[(keyword, opportunity score)], best first."""
    found: dict[str, float] = {}
    for row in _walk(data):
        word = row.get("keyword")
        if isinstance(word, str) and word.strip():
            score = _number(row, "overallScore", "overall", "score", "volume")
            clean = " ".join(re.sub(r"[<>,]", " ", word).split()).lower()
            found[clean] = max(score, found.get(clean, 0.0))
    return sorted(found.items(), key=lambda item: item[1], reverse=True)[:20]


# ------------------------------------------------------------------ one clip's text

PROMPT = """You finish the metadata of a vertical YouTube Short.
Transcript: "{transcript}"

Draft title: {title}
Draft description: {description}

Numbered title ideas from a tool that has NOT seen the clip:
{titles}

Search keywords people use on YouTube, best first:
{keywords}

Rules: use the transcript's language and style; if it is Hinglish, write Hinglish. Never
claim anything the transcript does not support, and do not invent facts, numbers or names.
Ignore keywords that are not about this clip.
Return ONLY JSON: {{"true_titles": array of the numbers of the title ideas that are true for
this clip and in its language (may be empty), "description": string (2-3 sentences that
naturally include the best fitting keywords, no hashtags), "hashtags": array of 3-5 single
words without #, "tags": array of 8-15 lowercase search keywords}}."""


def improve(draft: dict, seed: str, transcript: str, cfg) -> dict:
    """{title, description, tags, seo} using vidIQ's data, or {} to keep the draft."""
    global _off
    if not enabled(cfg) or _off:
        return {}
    try:
        client = Client(key())
        keywords = read_keywords(client.call(KEYWORDS, keyword=seed, mode="research"))
        titles = read_titles(
            client.call(TITLES, title=draft["title"], description=draft["description"][:1000])
        )
        if not titles and not keywords:
            raise VidiqError("vidIQ had no ideas for this clip")
    except VidiqError as exc:
        if re.search(r"key|credit|does not offer", str(exc), re.I):
            _off = str(exc)
        warn(f"{exc} - using the normal title and tags")
        return {}

    answer = llm.chat_json(
        PROMPT.format(
            transcript=transcript[:1500],
            title=draft["title"],
            description=draft["description"],
            titles="\n".join(f"{i}. {title}" for i, (title, _) in enumerate(titles, 1)) or "(none)",
            keywords=", ".join(word for word, _ in keywords) or "(none)",
        ),
        cfg,
        max_tokens=2500,
    )
    allowed = {str(number).strip() for number in answer.get("true_titles") or []}
    # Already sorted, so the first true one has the best vidIQ score.
    chosen = next(
        ((title, score) for i, (title, score) in enumerate(titles, 1) if str(i) in allowed), None
    )
    description = re.sub(r"[<>]|#\w+", "", str(answer.get("description") or "")).strip()
    hashtags = [re.sub(r"\W", "", str(tag)) for tag in answer.get("hashtags") or []]
    hashtags = [tag for tag in dict.fromkeys(hashtags) if tag and tag.lower() != "shorts"][:5]
    tags = [" ".join(re.sub(r"[<>,#]", " ", str(tag)).split()).lower() for tag in answer.get("tags") or []]
    result: dict = {
        "title": chosen[0] if chosen else draft["title"],
        "seo": {
            "source": "vidiq",
            "keyword": seed,
            "title_score": chosen[1] if chosen else None,
            "keywords": [word for word, _ in keywords[:10]],
        },
    }
    if description:
        result["description"] = f"{description}\n\n" + " ".join(f"#{tag}" for tag in [*hashtags, "Shorts"])
    if any(tags):
        result["tags"] = [tag for tag in dict.fromkeys(tags) if tag][:15]
    log(f"vidIQ: {result['title']!r}" + (f" (score {chosen[1]:g})" if chosen else " (no vidIQ title fitted)"))
    return result


# ------------------------------------------------------------------------ set-up


def connect(api_key: str, env_file: Path | None = None) -> str:
    """Try a key and, if it works, keep it in .env. Returns what vidIQ said."""
    global _off
    api_key = str(api_key or "").strip().strip("\"'")
    if not re.fullmatch(r"[\x21-\x7e]{10,}", api_key):
        raise VidiqError("that does not look like a vidIQ key")
    client = Client(api_key)
    missing = [tool for tool in (KEYWORDS, TITLES) if tool not in client.tools]
    if missing:
        raise VidiqError(f"this key works, but does not offer {', '.join(missing)}")
    path = env_file or ROOT / ".env"
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.exists() else []
    lines = [line for line in lines if not line.strip().startswith(f"{KEY_NAME}=")]
    path.write_text("\n".join([*lines, f"{KEY_NAME}={api_key}"]) + "\n", encoding="utf-8")
    os.environ[KEY_NAME] = api_key
    _off = ""
    return credits(client)


def credits(client: Client | None = None) -> str:
    """'123 credits left', or '' when vidIQ does not say."""
    try:
        data = (client or Client(key())).call(BALANCE)
    except VidiqError:
        return ""
    for row in _walk(data):
        if isinstance(row.get("totalCredits"), (int, float)):
            return f"{row['totalCredits']:g} credits left"
    return ""
