"""Voiceover with edge-tts, plus word-level timings for captions.

Microsoft's endpoint is flaky from some networks: it sometimes answers a request
with no audio at all (NoAudioReceived). Each scene is retried a few times, and if
the network keeps refusing we fall back to a silent track with estimated word
timings so the rest of the pipeline still produces a valid video.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from .util import ffmpeg, ffprobe_duration, log, warn

TICKS = 10_000_000  # edge-tts offsets are in 100-nanosecond units


async def _stream(text: str, voice: str, rate: str, pitch: str, out: Path) -> list[dict]:
    import edge_tts

    communicate = edge_tts.Communicate(
        text,
        voice,
        rate=rate,
        pitch=pitch,
        boundary="WordBoundary",
    )
    words: list[dict] = []
    with open(out, "wb") as fh:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                fh.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start = chunk["offset"] / TICKS
                words.append(
                    {
                        "word": chunk["text"],
                        "start": start,
                        "end": start + chunk["duration"] / TICKS,
                    }
                )
    return words


def estimate_timings(text: str, duration: float) -> list[dict]:
    """Spread words across `duration`, weighted by word length."""
    tokens = text.split()
    if not tokens or duration <= 0:
        return []
    weights = [max(1, len(tok)) + 1 for tok in tokens]
    scale = duration / sum(weights)
    out, cursor = [], 0.0
    for token, weight in zip(tokens, weights):
        span = weight * scale
        out.append({"word": token, "start": cursor, "end": cursor + span * 0.94})
        cursor += span
    return out


def _silent(text: str, out: Path) -> tuple[list[dict], float]:
    tokens = max(1, len(text.split()))
    duration = max(2.0, tokens / 2.7)
    ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=24000:cl=mono",
            "-t",
            f"{duration:.2f}",
            "-c:a",
            "libmp3lame",
            "-q:a",
            "6",
            str(out),
        ]
    )
    return estimate_timings(text, duration), duration


def pad_tail(path: Path, seconds: float) -> float:
    """Append `seconds` of silence to an mp3 and return the new duration.

    The video clip for a scene is built slightly longer than the speech so the
    cut does not land on the last syllable. Padding the audio by the same amount
    keeps the voice timeline and the video timeline identical, which is what
    stops burned-in captions from drifting later scene by scene.
    """
    if seconds <= 0:
        return ffprobe_duration(path)
    padded = path.with_name(f"{path.stem}.padded.mp3")
    ffmpeg(
        [
            "-i",
            str(path),
            "-af",
            f"apad=pad_dur={seconds:.3f}",
            "-c:a",
            "libmp3lame",
            "-ar",
            "24000",
            "-ac",
            "1",
            "-q:a",
            "4",
            str(padded),
        ]
    )
    padded.replace(path)
    return ffprobe_duration(path)


def synth(text: str, cfg, out: Path, allow_fallback: bool = True) -> tuple[list[dict], float, bool]:
    """Write an mp3 and return (word timings, duration, used_silent_fallback)."""
    voice = cfg("voice", "en-US-AndrewMultilingualNeural")
    rate = cfg("rate", "+0%")
    pitch = cfg("pitch", "+0Hz")
    attempts = max(1, int(cfg("tts_attempts", 6)))
    last_error: Exception | None = None

    for attempt in range(1, attempts + 1):
        try:
            words = asyncio.run(_stream(text, voice, rate, pitch, out))
            duration = ffprobe_duration(out)
            if duration <= 0.05:
                raise RuntimeError("empty audio")
            if not words:
                words = estimate_timings(text, duration)
            return words, duration, False
        except Exception as exc:  # noqa: BLE001 - retry anything transient
            last_error = exc
            if attempt < attempts:
                time.sleep(0.35 + 0.15 * attempt)

    if not allow_fallback:
        raise RuntimeError(f"TTS failed after {attempts} attempts: {last_error}")

    warn(f"TTS gave up after {attempts} attempts ({last_error}); using silence")
    words, duration = _silent(text, out)
    return words, duration, True


def list_voices(filter_text: str = "") -> list[tuple[str, str]]:
    import edge_tts

    voices = asyncio.run(edge_tts.list_voices())
    out = []
    for v in voices:
        if filter_text.lower() in v["ShortName"].lower():
            out.append((v["ShortName"], v.get("Gender", "")))
    return sorted(out)
