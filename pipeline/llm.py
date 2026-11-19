"""Tiny LLM client: Gemini or any OpenAI-compatible endpoint. No SDKs."""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import time
from pathlib import Path

import requests

from .util import warn

# Google retires models on a schedule. If this one disappears, the 404 handler in
# _chat_once tells the user to update llm.model in config.json.
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

TRUNCATED_REASONS = {"MAX_TOKENS", "LENGTH"}
# Free-tier Gemini regularly answers 429/503 under load; those are worth retrying
# instead of silently falling back to the offline template.
TRANSIENT_STATUS = {408, 429, 500, 502, 503, 504}
FALLBACK_STATUS = TRANSIENT_STATUS | {404}
POST_ATTEMPTS = 2
POST_RETRY_WAIT = 3
DEFAULT_FALLBACK_MODELS = ["gemini-3.6-flash", "gemini-flash-lite-latest"]
# A model that just failed stays out of the way for a while, so `batch -n 5` pays the
# "everything is busy" discovery cost once instead of five times.
COOLDOWN_SECONDS = 600
_COOLDOWN: dict[str, float] = {}

# Which model actually answered the last request (fallbacks make this non-obvious).
LAST_MODEL: str | None = None


class LLMUnavailable(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def provider(cfg) -> str:
    return (cfg("llm.provider", "none") or "none").lower()


def available(cfg) -> bool:
    p = provider(cfg)
    if p == "gemini":
        return bool(os.getenv("GEMINI_API_KEY"))
    if p in ("openai", "openrouter", "groq", "ollama", "custom"):
        return bool(os.getenv("OPENAI_API_KEY") or os.getenv("LLM_BASE_URL") or p == "ollama")
    return False


def _model_chain(cfg) -> list[str]:
    """Primary model first, then llm.fallback_models (or the built-in list)."""
    primary = str(cfg("llm.model", DEFAULT_GEMINI_MODEL) or DEFAULT_GEMINI_MODEL).strip()
    extra = cfg("llm.fallback_models", DEFAULT_FALLBACK_MODELS) or []
    chain = [primary] if primary else []
    for name in extra:
        name = str(name).strip()
        if name and name not in chain:
            chain.append(name)
    return chain or [DEFAULT_GEMINI_MODEL]


def _attempt_order(cfg) -> list[str]:
    """Same chain, but models that just failed go to the back until they cool down."""
    chain = _model_chain(cfg)
    now = time.monotonic()
    ready = [name for name in chain if _COOLDOWN.get(name, 0.0) <= now]
    cooling = [name for name in chain if _COOLDOWN.get(name, 0.0) > now]
    return ready + cooling


def _redact(text: str) -> str:
    """Never let a key reach a log line, an exception or a traceback."""
    for env in ("GEMINI_API_KEY", "OPENAI_API_KEY", "PEXELS_API_KEY", "PIXABAY_API_KEY"):
        key = os.getenv(env)
        if key and len(key) > 3 and key in text:
            text = text.replace(key, "***")
    return text


def _post(url: str, body: dict, headers: dict, timeout: int = 180, attempts: int = POST_ATTEMPTS) -> dict:
    last: LLMUnavailable | None = None
    for attempt in range(1, attempts + 1):
        try:
            response = requests.post(url, json=body, headers=headers, timeout=timeout)
        except requests.Timeout as exc:
            # Already waited the full timeout; retrying the same model just doubles
            # the delay before the fallback model gets a turn.
            raise LLMUnavailable(_redact(f"LLM request timed out after {timeout}s ({exc})")) from None
        except requests.RequestException as exc:
            last = LLMUnavailable(_redact(f"LLM request failed: {exc}"))
        else:
            if response.status_code < 400:
                try:
                    return response.json()
                except ValueError:
                    raise LLMUnavailable(
                        _redact(f"LLM returned non-JSON: {response.text[:300]}")
                    ) from None
            last = LLMUnavailable(
                _redact(f"LLM HTTP {response.status_code}: {response.text[:500]}"),
                status=response.status_code,
            )
            if response.status_code not in TRANSIENT_STATUS:
                raise last
        if attempt < attempts:
            warn(f"{last} - retrying in {POST_RETRY_WAIT}s (attempt {attempt}/{attempts})")
            time.sleep(POST_RETRY_WAIT)
    assert last is not None
    raise last


def _image_parts(images) -> list[dict]:
    """Gemini inline image parts. The bytes never go to a log line."""
    parts: list[dict] = []
    for image in images or []:
        path = Path(image)
        mime = mimetypes.guess_type(str(path))[0] or "image/jpeg"
        data = base64.b64encode(path.read_bytes()).decode("ascii")
        parts.append({"inlineData": {"mimeType": mime, "data": data}})
    return parts


def _openai_content(prompt: str, images) -> object:
    if not images:
        return prompt
    content: list[dict] = [{"type": "text", "text": prompt}]
    for image in images:
        path = Path(image)
        mime = mimetypes.guess_type(str(path))[0] or "image/jpeg"
        data = base64.b64encode(path.read_bytes()).decode("ascii")
        content.append(
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}}
        )
    return content


def _chat_once(
    prompt: str, cfg, json_mode: bool, max_tokens: int, images=None
) -> tuple[str, str]:
    """One request. Returns (text, finish_reason). `images` are optional file paths."""
    global LAST_MODEL
    p = provider(cfg)
    model = cfg("llm.model", DEFAULT_GEMINI_MODEL)
    temp = float(cfg("llm.temperature", 0.9))

    if p == "gemini":
        key = os.getenv("GEMINI_API_KEY")
        if not key:
            raise LLMUnavailable("GEMINI_API_KEY is not set (add it to .env)")
        parts = [{"text": prompt}] + _image_parts(images)
        body = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": temp, "maxOutputTokens": max_tokens},
        }
        if json_mode:
            body["generationConfig"]["responseMimeType"] = "application/json"
        # The key travels in a header, never in the URL, so it cannot leak through
        # proxies, logs or a pasted traceback.
        headers = {"Content-Type": "application/json", "x-goog-api-key": key}

        # The newest model is also the busiest one on the free tier, so a 503 from it
        # should not drop the whole video back to the offline template.
        chain = _attempt_order(cfg)
        data: dict | None = None
        last: LLMUnavailable | None = None
        for index, name in enumerate(chain):
            try:
                data = _post(GEMINI_ENDPOINT.format(model=name), body, headers, timeout=90)
            except LLMUnavailable as exc:
                last = exc
                if exc.status is None or exc.status in FALLBACK_STATUS:
                    _COOLDOWN[name] = time.monotonic() + COOLDOWN_SECONDS
                next_name = chain[index + 1] if index + 1 < len(chain) else None
                can_fall_back = next_name is not None and (
                    exc.status is None or exc.status in FALLBACK_STATUS
                )
                if not can_fall_back:
                    if exc.status == 404 and index == 0:
                        raise LLMUnavailable(
                            f"Gemini model '{name}' is not available (HTTP 404). Google retires "
                            f"models regularly, so update llm.model in config.json to a current "
                            f"one (for example {DEFAULT_GEMINI_MODEL}).",
                            status=404,
                        ) from None
                    raise
                if exc.status == 404:
                    warn(
                        f"{name} was retired (HTTP 404) - update llm.model in config.json; "
                        f"using {next_name} for now"
                    )
                else:
                    warn(f"{name} unavailable ({exc.status or 'network error'}) - trying {next_name}")
                continue
            if index:
                warn(f"using fallback model {name}")
            LAST_MODEL = name
            _COOLDOWN.pop(name, None)
            break
        if data is None:
            assert last is not None
            raise last

        candidate = (data.get("candidates") or [{}])[0]
        finish = str(candidate.get("finishReason") or "")
        parts = (candidate.get("content") or {}).get("parts") or []
        text = "".join(part.get("text", "") for part in parts)
        if not text:
            if finish and finish.upper() != "STOP":
                raise LLMUnavailable(f"Gemini returned no text (finishReason={finish})")
            raise LLMUnavailable(f"unexpected Gemini response: {_redact(json.dumps(data))[:400]}")
        return text, finish

    if p in ("openai", "openrouter", "groq", "ollama", "custom"):
        base = (
            os.getenv("LLM_BASE_URL")
            or cfg("llm.base_url", "")
            or ("http://localhost:11434/v1" if p == "ollama" else "https://api.openai.com/v1")
        ).rstrip("/")
        key = os.getenv("OPENAI_API_KEY") or ("ollama" if p == "ollama" else "")
        body = {
            "model": model,
            "temperature": temp,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": _openai_content(prompt, images)}],
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        try:
            data = _post(f"{base}/chat/completions", body, {"Authorization": f"Bearer {key}"})
        except LLMUnavailable as exc:
            if exc.status == 404:
                raise LLMUnavailable(
                    f"model '{model}' is not available at {base} (HTTP 404). "
                    "Update llm.model in config.json.",
                    status=404,
                ) from None
            raise
        choice = (data.get("choices") or [{}])[0]
        text = (choice.get("message") or {}).get("content") or ""
        finish = str(choice.get("finish_reason") or "")
        if not text:
            raise LLMUnavailable(f"unexpected response: {_redact(json.dumps(data))[:400]}")
        LAST_MODEL = str(model)
        return text, finish

    raise LLMUnavailable("no LLM configured (set llm.provider + API key)")


def chat(
    prompt: str, cfg, json_mode: bool = True, max_tokens: int = 8000, images=None
) -> str:
    """Return the model's raw text answer."""
    return _chat_once(prompt, cfg, json_mode, max_tokens, images=images)[0]


def _probe_note(exc: LLMUnavailable) -> str:
    if exc.status is None:
        return "no answer (timeout or network)"
    if exc.status == 404:
        return "retired or wrong id - update llm.model"
    if exc.status == 429:
        return "rate limited (free-tier quota)"
    if exc.status in TRANSIENT_STATUS:
        return f"busy (HTTP {exc.status})"
    if exc.status in (401, 403):
        return f"key rejected (HTTP {exc.status})"
    return f"HTTP {exc.status}"


def probe(cfg, timeout: int = 30) -> list[tuple[str, bool, str]]:
    """One tiny request per model in the chain, for `doctor --live`.

    Returns (model, answered, detail). Never touches the cooldown state, so a
    check-up cannot change what the next render does.
    """
    if provider(cfg) != "gemini":
        return []
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        return []
    body = {
        "contents": [{"role": "user", "parts": [{"text": "ping"}]}],
        "generationConfig": {"maxOutputTokens": 1, "temperature": 0},
    }
    headers = {"Content-Type": "application/json", "x-goog-api-key": key}
    results: list[tuple[str, bool, str]] = []
    for name in _model_chain(cfg):
        try:
            _post(GEMINI_ENDPOINT.format(model=name), body, headers, timeout=timeout, attempts=1)
        except LLMUnavailable as exc:
            results.append((name, False, _probe_note(exc)))
        else:
            results.append((name, True, "answers"))
    return results


def parse_json(text: str) -> dict:
    """Pull the first JSON object out of a model answer, fences and chatter included."""
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidate = text[start : end + 1]
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            candidate = re.sub(r",\s*([}\]])", r"\1", candidate)
            return json.loads(candidate)
    raise ValueError(f"model did not return JSON: {text[:300]}")


def chat_json(prompt: str, cfg, max_tokens: int = 8000, images=None) -> dict:
    """Ask for JSON. Retries once if the answer was cut off or unparsable.

    `images` is a list of local image paths (used by the game-footage check).
    """
    last_text = ""
    for attempt in (1, 2):
        text, finish = _chat_once(prompt, cfg, True, max_tokens, images=images)
        last_text = text
        truncated = finish.upper() in TRUNCATED_REASONS

        if truncated and attempt == 1:
            warn(f"answer was cut off (finishReason={finish}); retrying once")
            continue
        try:
            return parse_json(text)
        except ValueError as exc:
            if attempt == 1 and not truncated:
                warn(f"{exc}; retrying once")
                continue
            raise

    raise LLMUnavailable(f"model answer was still cut off at {max_tokens} tokens: {last_text[:200]}")
