"""Offline self-checks: `python run.py selftest`.

No network, no ffmpeg, no API keys. These guard the parts that were easy to get
wrong once already: the LLM fallback/cooldown rules, karaoke timing, the b-roll
picker and the YouTube request body.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import types
from pathlib import Path

from . import captions, clip, llm, script, sources, upload, visuals

PASS = "PASS"
FAIL = "FAIL"


class _Cfg:
    """Minimal stand-in for pipeline.config.Cfg."""

    def __init__(self, data: dict, root: Path | None = None):
        self.data = data
        self.root = Path(root) if root else Path(".")

    def __call__(self, dotted: str, default=None):
        cur = self.data
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def dir(self, dotted: str, default: str) -> Path:
        p = Path(self(dotted, default))
        p = p if p.is_absolute() else self.root / p
        return p

    def file(self, dotted: str, default: str) -> Path:
        p = Path(self(dotted, default))
        return p if p.is_absolute() else self.root / p


def _llm_cfg(**extra):
    data = {
        "llm": {
            "provider": "gemini",
            "model": "gemini-3.8-flash",
            "fallback_models": ["gemini-3.6-flash", "gemini-flash-lite-latest"],
            "temperature": 0.9,
        }
    }
    for key, value in extra.items():
        data[key] = value
    return _Cfg(data)


GOOD = {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "ok"}]}}]}


class _Resp:
    """Stand-in for a requests.Response, so _post's status handling is exercised."""

    def __init__(self, status: int):
        self.status_code = status
        self.text = "fake body"

    def json(self):
        return GOOD


def _model_of(url: str) -> str:
    return url.split("/models/")[1].split(":")[0]


def _fake_post(behaviour, calls):
    import requests

    def fake(url, json=None, headers=None, timeout=180, attempts=2, **kwargs):
        name = _model_of(url)
        calls.append(name)
        outcome = behaviour(name)
        if outcome == "timeout":
            raise requests.Timeout("read timed out")
        return _Resp(200 if outcome is None else int(outcome))

    return fake


def check_llm_chain():
    cfg = _llm_cfg()
    chain = llm._model_chain(cfg)
    assert chain == ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-flash-lite-latest"], chain

    dup = _llm_cfg()
    dup.data["llm"]["fallback_models"] = ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.6-flash"]
    assert llm._model_chain(dup) == ["gemini-3.8-flash", "gemini-3.6-flash"], llm._model_chain(dup)
    return "primary first, duplicates dropped"


def check_llm_cooldown():
    cfg = _llm_cfg()
    llm._COOLDOWN.clear()
    llm._COOLDOWN["gemini-3.8-flash"] = llm.time.monotonic() + 60
    order = llm._attempt_order(cfg)
    llm._COOLDOWN.clear()
    assert order[0] == "gemini-3.6-flash" and order[-1] == "gemini-3.8-flash", order
    return "cooling models move to the back, still tried last"


def check_post_timeout_not_retried():
    calls = []
    original = llm.requests.post
    llm.requests.post = _fake_post(lambda name: "timeout", calls)
    try:
        llm._post("https://x/models/a:generateContent", {}, {})
        raise AssertionError("expected LLMUnavailable")
    except llm.LLMUnavailable:
        pass
    finally:
        llm.requests.post = original
    assert len(calls) == 1, f"{len(calls)} attempts"
    return "one attempt per model"


def check_post_retries_5xx_once():
    calls = []
    original = llm.requests.post
    llm.requests.post = _fake_post(lambda name: 503, calls)
    try:
        llm._post("https://x/models/a:generateContent", {}, {})
        raise AssertionError("expected LLMUnavailable")
    except llm.LLMUnavailable as exc:
        assert exc.status == 503, exc.status
    finally:
        llm.requests.post = original
    assert len(calls) == 2, f"{len(calls)} attempts"
    return "one retry, then give up"


def check_post_does_not_retry_401():
    calls = []
    original = llm.requests.post
    llm.requests.post = _fake_post(lambda name: 401, calls)
    try:
        llm._post("https://x/models/a:generateContent", {}, {})
        raise AssertionError("expected LLMUnavailable")
    except llm.LLMUnavailable as exc:
        assert exc.status == 401, exc.status
    finally:
        llm.requests.post = original
    assert len(calls) == 1, f"{len(calls)} attempts"
    return "bad key fails fast"


def check_chat_falls_back():
    cfg = _llm_cfg()
    llm._COOLDOWN.clear()
    calls = []
    original = llm.requests.post
    llm.requests.post = _fake_post(
        lambda name: 503 if name != "gemini-flash-lite-latest" else None, calls
    )
    try:
        text, _ = llm._chat_once("hi", cfg, True, 100)
    finally:
        llm.requests.post = original
        llm._COOLDOWN.clear()
    assert text == "ok", text
    assert calls[-1] == "gemini-flash-lite-latest", calls
    return "503 walks the chain until a model answers"


def check_chat_stops_on_auth_error():
    cfg = _llm_cfg()
    calls = []
    original = llm.requests.post
    llm.requests.post = _fake_post(lambda name: 401, calls)
    try:
        llm._chat_once("hi", cfg, True, 100)
        raise AssertionError("expected LLMUnavailable")
    except llm.LLMUnavailable as exc:
        assert exc.status == 401, exc.status
    finally:
        llm.requests.post = original
    assert calls == ["gemini-3.8-flash"], calls
    return "a rejected key never falls back"


def check_probe_notes():
    notes = {
        404: "retired",
        429: "rate limited",
        503: "busy",
        401: "key rejected",
        None: "no answer",
    }
    for status, fragment in notes.items():
        text = llm._probe_note(llm.LLMUnavailable("x", status=status))
        assert fragment in text, (status, text)
    return "every failure mode has a readable hint"


def check_pixabay_picker():
    landscape = {"large": {"url": "a", "width": 1920, "height": 1080}}
    portrait = {"large": {"url": "b", "width": 1080, "height": 1920}}
    chosen = visuals._best_pixabay_file({**landscape, **portrait})
    assert chosen and chosen["url"] == "b", chosen
    assert visuals._best_pixabay_file({"tiny": {"url": "c", "width": 320, "height": 180}}) is None
    assert visuals._best_pixabay_file({}) is None
    return "portrait rendition wins, tiny renditions are refused"


def check_no_keys_means_no_network():
    import os

    saved = {k: os.environ.pop(k, None) for k in ("PEXELS_API_KEY", "PIXABAY_API_KEY")}
    try:
        result = visuals.fetch("ocean", _Cfg({}), Path(tempfile.mkdtemp(prefix="broll-")))
    finally:
        for key, value in saved.items():
            if value is not None:
                os.environ[key] = value
    assert result is None, result
    return "no keys -> gradient, no HTTP call"


def check_script_validation():
    cfg = _Cfg({"niche": "n", "audience": "a", "tone": "t"})
    good = {
        "title": "T",
        "description": "D",
        "tags": ["X"],
        "scenes": [{"text": f"line {i} here", "visual": "v"} for i in range(5)],
    }
    data = script.validate(good, "topic")
    assert "#Shorts" in data["description"], data["description"]
    assert data["tags"] == ["x"], data["tags"]

    short = dict(good, scenes=good["scenes"][:2])
    try:
        script.validate(short, "topic")
        raise AssertionError("expected ValueError for 2 scenes")
    except ValueError:
        pass

    long = dict(good, scenes=[{"text": "word " * 50, "visual": "v"} for _ in range(6)])
    try:
        script.validate(long, "topic")
        raise AssertionError("expected ValueError for a 300-word script")
    except ValueError:
        pass

    offline = script.offline("topic")
    assert offline["source"] == "offline" and "model" not in offline
    return "4-scene floor, 190-word ceiling, #Shorts added, offline has no model"


def check_captions():
    words = [
        {"word": "one", "start": 0.0, "end": 0.4},
        {"word": "two", "start": 0.9, "end": 1.2},
    ]
    groups = captions._chunks(words, 4)
    assert len(groups) == 1, groups

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "subs.ass"
        cfg = _Cfg({"words_per_caption": 4, "video": {"width": 1080, "height": 1920}})
        captions.build_ass(words, out, cfg)
        text = out.read_text(encoding="utf-8")
    assert "{\\kf90}one" in text, text
    assert "{\\kf30}two" in text, text
    assert "0:00:00.00" in text, text

    gap = captions._chunks(
        [
            {"word": "a", "start": 0.0, "end": 0.3},
            {"word": "b", "start": 2.0, "end": 2.3},
        ],
        4,
    )
    assert len(gap) == 2, gap
    return "karaoke spans include the silent gap, long pauses break the line"


def check_caption_style():
    cfg = _Cfg(
        {
            "words_per_caption": 10,  # must be clamped to 4
            "video": {"width": 1080, "height": 1920},
            "caption": {"size": 88, "outline": 8, "margin_v": 420},
        }
    )
    words = [
        {"word": w, "start": i * 0.5, "end": i * 0.5 + 0.4}
        for i, w in enumerate(["THIS", "IS", "ABSOLUTELY", "CRAZY", "RIGHT", "NOW"])
    ]
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "subs.ass"
        captions.build_ass(words, out, cfg, seam=864.0)
        text = out.read_text(encoding="utf-8")
        crop = Path(tmp) / "crop.ass"
        captions.build_ass(words, crop, cfg)
        crop_text = crop.read_text(encoding="utf-8")

    # bold white, thick black outline, yellow active word, wrapped not clipped
    assert "WrapStyle: 0" in text, "captions must wrap instead of running off the frame"
    assert ",&H0000EBFF,&H00FFFFFF,&H00000000,&H00000000,-1," in text, text
    assert ",1,8,0,2,90,90," in text, text  # BorderStyle, Outline 8, Shadow 0, Align 2

    # 1-4 words per line, even when config asks for more
    for line in [ln for ln in text.splitlines() if ln.startswith("Dialogue:")]:
        assert line.count("\\kf") <= captions.MAX_WORDS, line

    # seam placement: a middle-centre anchor puts the line on the pane boundary
    assert captions.seam_anchor(1080, 864.0) == "\\an5\\pos(540,864)", captions.seam_anchor(1080, 864.0)
    assert "\\an5\\pos(540,864)" in text, text
    assert "\\an5\\pos" not in crop_text, crop_text
    # without a seam the normal lower-third margin is kept
    assert ",90,90,420,1" in crop_text, crop_text

    # long lines shrink to fit; short ones keep the configured size
    assert captions._fit_size("HI", 88, 900) == 88
    long_text = "THIS IS ABSOLUTELY CRAZY"
    fitted = captions._fit_size(long_text, 88, 900)
    assert captions.MIN_SIZE <= fitted < 88, fitted
    assert captions._est_width(long_text, fitted) <= 900 * 1.02, fitted
    assert "\\fs" in text, "the long line should carry a \\fs override"
    assert captions._fit_size("X" * 40, 88, 900) == captions.MIN_SIZE
    return "bold white/yellow karaoke, 4-word cap, seam-centred, shrinks instead of overflowing"


def check_caption_position():
    from . import captions

    assert captions.position_mode(_Cfg({})) == "seam"
    assert captions.position_mode(_Cfg({"captions": {"position": "bottom"}})) == "bottom"
    assert captions.position_mode(_Cfg({"captions": {"position": "BOTTOM"}})) == "bottom"
    try:
        captions.position_mode(_Cfg({"captions": {"position": "middle"}}))
        raise AssertionError("expected an unknown caption position to be refused")
    except ValueError as exc:
        assert "seam" in str(exc) and "bottom" in str(exc), exc

    words = [
        {"word": "Bhai", "start": 0.0, "end": 0.4},
        {"word": "schedule", "start": 0.4, "end": 0.8},
    ]

    def cfg(position, margin_l=90, margin_r=90):
        return _Cfg(
            {
                "video": {"width": 1080, "height": 1920},
                "caption": {"margin_l": margin_l, "margin_r": margin_r},
                "captions": {"position": position},
            }
        )

    with tempfile.TemporaryDirectory() as tmp:
        seam_out = Path(tmp) / "seam.ass"
        captions.build_ass(words, seam_out, cfg("seam"), seam=672.0)
        seam_text = seam_out.read_text(encoding="utf-8")
        bottom_out = Path(tmp) / "bottom.ass"
        captions.build_ass(words, bottom_out, cfg("bottom"), seam=672.0)
        bottom_text = bottom_out.read_text(encoding="utf-8")
        tight_out = Path(tmp) / "tight.ass"
        captions.build_ass(words, tight_out, cfg("bottom", 10, 12), seam=None)
        tight_text = tight_out.read_text(encoding="utf-8")

    assert "\\an5\\pos(540,672)" in seam_text, seam_text
    assert "\\an5\\pos" not in bottom_text, bottom_text
    assert "Dialogue: 0," in bottom_text, bottom_text
    # Side margins are never closer than 60px to the frame edges.
    assert ",2,60,60,420,1" in tight_text, tight_text
    return "captions default to the seam; position=bottom works; margins clamp to 60px"


def check_caption_two_lines():
    from . import captions

    words = [
        {"word": "BEAUTIFUL", "start": i * 0.5, "end": i * 0.5 + 0.4}
        for i in range(4)
    ]
    cfg = _Cfg(
        {
            "video": {"width": 1080, "height": 1920},
            "words_per_caption": 4,
            "caption": {"size": 88},
            "captions": {"position": "seam"},
        }
    )
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "long.ass"
        captions.build_ass(words, out, cfg, seam=672.0)
        text = out.read_text(encoding="utf-8")

    cap = [line for line in text.splitlines() if line.startswith("Dialogue: 0,")][0]
    assert cap.count("\\N") == 1, cap  # at most two lines
    assert cap.count("\\kf") == 4, cap  # every word still karaoke-timed
    assert "\\an5\\pos(540,672)" in cap, cap  # the block is centred on the seam
    return "a long caption wraps to at most two lines, centred on the seam"


def check_upload_body():
    try:
        import googleapiclient.discovery as disc
        import googleapiclient.http as ghttp
    except ImportError:
        return "skipped (google-api-python-client not installed)"

    captured = {}

    class FakeFD:
        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    class FakeMedia:
        def __init__(self, *args, **kwargs):
            self._fd = FakeFD()
            self.closed = False
            captured["media"] = self

        def close(self):
            self.closed = True

    class FakeRequest:
        calls = 0

        def next_chunk(self):
            FakeRequest.calls += 1
            return (None, {"id": "vid"}) if FakeRequest.calls > 1 else (None, None)

    class FakeYouTube:
        def videos(self):
            class Videos:
                def insert(self, part, body, media_body):
                    captured.update(part=part, body=body)
                    return FakeRequest()

            return Videos()

    original_build, original_media, original_creds = disc.build, ghttp.MediaFileUpload, upload._credentials
    disc.build = lambda *a, **k: FakeYouTube()
    ghttp.MediaFileUpload = FakeMedia
    upload._credentials = lambda cfg: "creds"
    try:
        meta = {"title": "T" * 130, "description": "D", "tags": [f"t{i}" for i in range(20)]}
        video_id = upload.upload(
            Path("x.mp4"), meta, _Cfg({"upload": {"category_id": "27", "privacy": "private"}}), "unlisted"
        )
    finally:
        disc.build, ghttp.MediaFileUpload, upload._credentials = original_build, original_media, original_creds

    body = captured["body"]
    assert video_id == "vid", video_id
    assert len(body["snippet"]["title"]) == 100, len(body["snippet"]["title"])
    assert len(body["snippet"]["tags"]) == 15, len(body["snippet"]["tags"])
    assert body["status"]["privacyStatus"] == "unlisted", body["status"]
    assert captured["part"] == "snippet,status", captured["part"]
    media = captured["media"]
    assert media.closed, "the media upload object must be closed after upload"
    assert media._fd is None or media._fd.closed, "the upload file handle must be closed"
    return "title 100, tags 15, privacy override, resumable request, handle closed"


def check_upload_error_hints():
    cases = {
        "HttpError 403 youtubeSignupRequired": "no YouTube channel",
        "quotaExceeded": "quota is used up",
        "accessNotConfigured": "not enabled",
        "invalid_grant: Token has been expired or revoked.": "sign in again",
        "HTTP 401 Unauthorized": "rejected the credentials",
    }
    for text, fragment in cases.items():
        hint = upload._explain(RuntimeError(text))
        assert fragment in hint, (text, hint)
    return "quota, missing channel, disabled API and dead token each get a fix"


def check_signin_error_hints():
    cases = {
        "AccessDeniedError: ('access_denied', ...)": "Testing mode",
        "RuntimeError: Timed out waiting for the user": "never finished the sign-in",
        "Error: redirect_uri_mismatch": "not a Desktop app client",
        "Error: invalid_client": "rejected the OAuth client",
        "ValueError: something else": "Google sign-in failed",
    }
    for text, fragment in cases.items():
        hint = upload._explain_signin(RuntimeError(text))
        assert fragment in hint, (text, hint)
    return "denied, timed out, wrong client type and bad client each get a fix"


def check_upload_records_sidecar():
    import run as runmod
    import publishers
    from publishers.base import PublishResult

    class FakePublisher:
        def publish(self, meta, dry_run=False, privacy=None):
            return PublishResult(
                platform="youtube",
                video_id="vid42",
                url="https://youtube.com/shorts/vid42",
                privacy=privacy,
            )

    class Args:
        file = ""
        privacy = "private"
        template = ""
        dry_run = False

    with tempfile.TemporaryDirectory() as tmp:
        video = Path(tmp) / "clip.mp4"
        video.write_bytes(b"not really a video")
        sidecar = video.with_suffix(".json")
        sidecar.write_text('{"title": "T", "description": "D", "tags": []}', encoding="utf-8")
        Args.file = str(video)

        saved = publishers.get_publisher
        publishers.get_publisher = lambda cfg, platform: FakePublisher()
        try:
            code = runmod.cmd_upload(_Cfg({"upload": {"privacy": "public"}}), Args())
        finally:
            publishers.get_publisher = saved

        data = json.loads(sidecar.read_text(encoding="utf-8"))

    assert code == 0, code
    assert data["video_id"] == "vid42", data
    assert data["privacy"] == "private", data  # the flag beats the config default
    assert data["url"].endswith("/vid42"), data
    assert data["uploaded_at"], data
    return "the sidecar keeps the video id, url, privacy and time"


def check_clip_starts():
    step = 0.5
    series = []
    for i in range(int(180 / step)):
        t = i * step
        loud = any(abs(t - centre) <= 7 for centre in (40.0, 130.0))
        series.append((t, -6.0 if loud else -55.0))

    starts = clip.pick_starts(series, 180.0, 3, 20.0, 30.0)
    assert len(starts) == 3, starts
    assert starts == sorted(starts), starts
    assert all(0 <= s <= 150 for s in starts), starts
    gaps = [round(b - a, 2) for a, b in zip(starts, starts[1:])]
    assert all(g >= 26.9 for g in gaps), gaps
    assert any(abs(s - 33) <= 15 for s in starts), starts
    assert any(abs(s - 123) <= 15 for s in starts), starts

    # A clip longer than the source is clamped, never negative.
    assert clip.pick_starts([], 10.0, 1, 5.0, 10.0) == [0.0]
    assert clip.pick_starts([], 0.0, 3, 20.0, 60.0) == []
    # Silence still yields non-overlapping clips.
    quiet = clip.pick_starts([(i * 0.5, -90.0) for i in range(240)], 120.0, 4, 20.0, 30.0)
    assert len(quiet) >= 3, quiet
    assert all(0 <= s <= 90 for s in quiet), quiet
    return "loud moments win, clips never overlap or run past the end"


def check_clip_facecam():
    assert clip.parse_facecam("", 1280, 720) is None
    assert clip.parse_facecam("40:900:400:400", 1280, 720) == (40, 320, 400, 400)
    assert clip.parse_facecam("0,0,5000,5000", 1280, 720) == (0, 0, 1280, 720)
    for bad in ("1:2:3", "a:b:c:d", "1:2:0:5"):
        try:
            clip.parse_facecam(bad, 1280, 720)
            raise AssertionError(f"expected ValueError for {bad!r}")
        except ValueError:
            pass
    return "boxes clamp inside the frame, malformed ones are rejected"


def check_clip_layouts():
    split = clip.layout_filter("split", 1080, 1920, 30, (0, 0, 400, 400))
    assert "vstack=inputs=2" in split and split.endswith("[vout]"), split
    assert "crop=400:400:0:0" in split, split
    assert "scale=1080:864" in split, split  # 45% of 1920 by default

    narrow = clip.layout_filter("split", 1080, 1920, 30, (0, 0, 400, 400), 0.4)
    assert "scale=1080:768" in narrow, narrow

    # With a looping b-roll the source is only used for the facecam pane.
    with_bottom = clip.layout_filter("split", 1080, 1920, 30, (0, 0, 400, 400), 0.45, 1)
    assert "[1:v]" in with_bottom and "vstack" in with_bottom, with_bottom
    assert "[0:v]split" not in with_bottom, with_bottom

    pad = clip.layout_filter("pad", 1080, 1920, 30, None)
    assert "boxblur" in pad and "overlay=" in pad and pad.endswith("[vout]"), pad

    crop = clip.layout_filter("crop", 1080, 1920, 30, None)
    assert "scale=1080:1920:force_original_aspect_ratio=increase" in crop, crop
    assert "crop=1080:1920" in crop and crop.endswith("[vout]"), crop

    try:
        clip.layout_filter("split", 1080, 1920, 30, None)
        raise AssertionError("expected ValueError without a facecam box")
    except ValueError:
        pass
    return "45/55 split, ratio honoured, b-roll pane from input 1, split needs a box"


def check_split_geometry():
    assert clip.split_heights(1920, 0.45) == (864, 1056)
    assert clip.split_heights(1920, 0.40) == (768, 1152)
    for ratio in (0.25, 0.33, 0.47, 0.5, 0.75):
        cam, main = clip.split_heights(1920, ratio)
        assert cam + main == 1920, (ratio, cam, main)
        assert cam % 2 == 0 and main % 2 == 0, (ratio, cam, main)
    # ratios outside the sane range are clamped, never negative
    assert clip.split_heights(1920, 0.05)[0] == 480
    assert clip.split_heights(1920, 0.95)[0] == 1440

    # head-safe margin
    assert clip.expand_box((100, 100, 200, 200), 1000, 1000, 0.10) == (80, 80, 240, 240)
    assert clip.expand_box((0, 0, 100, 100), 1000, 1000, 0.10) == (0, 0, 110, 110)
    x, y, w, h = clip.expand_box((900, 600, 100, 100), 1000, 720, 0.10)
    assert (x, y, w, h) == (890, 590, 110, 120), (x, y, w, h)
    assert x + w <= 1000 and y + h <= 720, (x, y, w, h)
    return "even pane heights, clamped ratios, margin never leaves the frame"


def check_card_layout():
    assert clip.style_settings(_Cfg({})) == "card"
    assert clip.style_settings(_Cfg({"layout": {"style": "plain"}})) == "plain"
    assert clip.style_settings(_Cfg({"layout": {"style": "reel"}})) == "reel"
    assert clip.style_settings(_Cfg({"layout": {"style": "card"}}), "plain") == "plain"
    try:
        clip.style_settings(_Cfg({"layout": {"style": "fancy"}}))
        raise AssertionError("expected an unknown style to be refused")
    except ValueError as exc:
        assert "card" in str(exc) and "reel" in str(exc) and "plain" in str(exc), exc

    opts = clip.card_settings(_Cfg({}), 1080, 1920, 0.35)
    assert opts["cam_h"] == 672 and opts["main_h"] == 1248, opts
    assert opts["card_h"] == 550, opts  # 82% of the 672px pane, even
    assert opts["max_w"] == 810, opts  # 75% of 1080, even
    assert opts["radius"] == 14 and opts["blur"] == 30, opts

    custom = clip.card_settings(
        _Cfg(
            {
                "layout": {
                    "card_height": 0.5,
                    "card_max_width": 0.5,
                    "card_radius": 8,
                    "blur": 12,
                }
            }
        ),
        1080,
        1920,
        0.35,
    )
    assert custom["card_h"] == 336 and custom["max_w"] == 540, custom
    assert custom["radius"] == 8 and custom["blur"] == 12, custom

    card = clip.layout_filter("split", 1080, 1920, 30, (0, 0, 400, 400), 0.35, style="card")
    assert "vstack=inputs=2" in card and card.endswith("[vout]"), card
    assert "scale=1080:672" in card, card  # top pane: 35%
    assert "scale=1080:1248" in card, card  # bottom pane: 65%
    assert "crop=1080:1248" in card, card  # the game fills the full width
    assert "boxblur=30:2" in card, card  # heavily blurred facecam background
    assert "eq=brightness=" in card, card  # slightly darkened
    assert "min(810,550*iw/ih)" in card, card  # aspect-fit card, no stretch
    assert "geq=" in card and "a='" in card and "pow(" in card, card  # rounded corners
    assert "colorchannelmixer=aa=0.45" in card, card  # soft shadow
    assert "overlay=(W-w)/2:(H-h)/2+6" in card, card
    assert "[1:v]" not in card, card

    with_bottom = clip.layout_filter(
        "split", 1080, 1920, 30, (0, 0, 400, 400), 0.35, 1, style="card"
    )
    assert "[1:v]" in with_bottom, with_bottom
    assert "[0:v]split=2[cambg][camcard]" in with_bottom, with_bottom

    # plain is still the old solid split with no card effects.
    plain = clip.layout_filter("split", 1080, 1920, 30, (0, 0, 400, 400), 0.35)
    assert "boxblur" not in plain and "geq" not in plain and "overlay" not in plain, plain
    return "card: 35/65 panes, blurred/dark bg, aspect-fit rounded card + shadow"


def check_layout_preview():
    from . import clip

    calls = []

    def fake_ffmpeg(args, cwd=None):
        calls.append(list(args))
        Path(args[-1]).write_bytes(b"png")

    saved = clip.ffmpeg
    clip.ffmpeg = fake_ffmpeg
    try:
        with tempfile.TemporaryDirectory() as tmp:
            dest = clip.save_layout_preview(
                Path(tmp) / "clip1.mp4", Path(tmp) / "out", at=1.25
            )
            assert dest.name == "layout_preview.png", dest
            assert dest.parent.name == "out", dest
            assert dest.exists(), dest
    finally:
        clip.ffmpeg = saved

    args = calls[0]
    assert "-frames:v" in args and args[args.index("-frames:v") + 1] == "1", args
    assert args[args.index("-ss") + 1] == "1.250", args
    assert args[-1].endswith("layout_preview.png"), args

    # The preview is taken inside the first caption, not on a blank frame 0.
    assert clip.preview_timestamp([], 30.0) == 0.0
    assert abs(clip.preview_timestamp([{"word": "x", "start": 2.0, "end": 2.4}], 30.0) - 2.2) < 1e-9
    assert abs(clip.preview_timestamp([{"word": "x", "start": 2.0, "end": 2.4}], 0.3) - 0.25) < 1e-9
    return "out/layout_preview.png is taken inside the first caption (at the new position)"


def check_style_flag():
    import contextlib
    import io

    import run as runmod

    from . import clip

    captured = []
    saved = clip.clip_video
    clip.clip_video = lambda *args, **kwargs: captured.append(kwargs) or [{"file": "x.mp4"}]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text("{}", encoding="utf-8")
            source = Path(tmp) / "x.mp4"
            source.write_bytes(b"x")
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                plain = runmod.main(
                    [
                        "--config", str(cfg_path), "clip",
                        "--file", str(source), "--channel", "stream-test",
                        "--style", "plain",
                    ]
                )
                defaulted = runmod.main(
                    [
                        "--config", str(cfg_path), "clip",
                        "--file", str(source), "--channel", "stream-test",
                    ]
                )
                reel = runmod.main(
                    [
                        "--config", str(cfg_path), "clip",
                        "--file", str(source), "--channel", "stream-test",
                        "--style", "reel",
                    ]
                )
    finally:
        clip.clip_video = saved

    assert plain == 0 and defaulted == 0 and reel == 0, (plain, defaulted, reel)
    assert captured[0]["style"] == "plain", captured[0]
    assert captured[1]["style"] is None, captured[1]
    assert captured[2]["style"] == "reel", captured[2]
    return "clip --style card|reel|plain is passed through; omitted means use config"


def check_facecam_scoring():
    try:
        import numpy as np
    except ImportError:
        return "skipped (numpy not installed)"

    h, w = 90, 160
    persistent = np.full((h, w), 1.0, dtype=np.float32)
    bw, bh = 48, 36
    x0, y0 = w - bw, h - bh
    persistent[y0, x0:w] = 50.0  # top edge of the overlay
    persistent[y0:h, x0] = 50.0  # left edge of the overlay

    best = clip.score_facecam(persistent)
    assert best["corner"] == "br", best
    assert abs(best["box"][0] - x0) <= 2 and abs(best["box"][1] - y0) <= 2, best
    assert best["score"] >= clip.MIN_SCORE, best
    # A real overlay is a crisp line: much stronger than the pixels beside it.
    assert best["peak"] >= clip.MIN_PEAK, best
    assert clip.accept_candidate(best["score"], best["peak"], best["runner_up"]), best

    # Featureless frame: no edges at all, refused on every signal.
    flat = clip.score_facecam(np.full((h, w), 1.0, dtype=np.float32))
    assert flat["score"] < clip.MIN_SCORE, flat
    assert flat["peak"] < clip.MIN_PEAK, flat
    assert not clip.accept_candidate(flat["score"], flat["peak"], flat["runner_up"]), flat

    # A regular pattern of edges (a HUD, a grid, testsrc2) clears the raw-contrast
    # bar but has no crisp corner border - the peak test is what refuses it.
    busy = np.full((h, w), 1.0, dtype=np.float32)
    busy[:, ::4] = 50.0
    busy_best = clip.score_facecam(busy)
    assert busy_best["score"] >= clip.MIN_SCORE, busy_best
    assert busy_best["peak"] < clip.MIN_PEAK, busy_best
    assert not clip.accept_candidate(
        busy_best["score"], busy_best["peak"], busy_best["runner_up"]
    ), busy_best

    # All three bars are required, and the winner must beat the runner-up.
    assert clip.accept_candidate(27.1, 20.0, 7.0)
    assert not clip.accept_candidate(7.1, 1.05, 3.0)  # high score, no crisp edge
    assert not clip.accept_candidate(3.0, 3.0, 2.9)  # no clear winner
    assert not clip.accept_candidate(1.9, 9.0, 0.0)  # weak border
    return "crisp corner border wins; flat and patterned frames are refused by score+peak"


def check_clip_meta_fallback():
    cfg = _Cfg({"llm": {"provider": "gemini", "model": "x"}})
    meta = clip.build_meta(Path("my_stream_2026.mp4"), 2, None, cfg, 30.0)
    assert meta["title"].startswith("my stream 2026"), meta["title"]
    assert meta["title"].endswith("clip 2"), meta["title"]
    assert "#Shorts" in meta["description"], meta["description"]
    assert meta["tags"], meta
    return "no transcript -> honest title from the filename"


def check_sources_lookup():
    cfg = _Cfg(
        {
            "allowed_sources": {
                "@Aansh.ai": {
                    "facecam": "40:40:400:400",
                    "campaign": "Whop",
                    "notes": "credit me",
                    "url": "https://youtube.com/@aansh.ai",
                },
                "ezsnippet": {},
            }
        }
    )
    got = sources.resolve(cfg, "aansh_ai")
    assert got.facecam == "40:40:400:400", got
    assert got.campaign == "Whop" and got.notes == "credit me", got
    assert got.credit == "@Aansh.ai", got.credit  # one @, not two
    assert got.url == "https://youtube.com/@aansh.ai", got.url

    # URLs, @, case, dots and spaces all resolve to the same channel.
    for variant in ("@aansh.ai", "AANSH.AI", "https://youtube.com/@aansh.ai", "aansh ai"):
        assert sources.resolve(cfg, variant).name == "@Aansh.ai", variant

    bare = sources.resolve(cfg, "EZSnippet")
    assert bare.facecam == "" and bare.credit == "@ezsnippet" and bare.url == "", bare
    return "handles, URLs, case and spacing all match one allow-list entry"


def check_sources_unknown():
    empty = _Cfg({"allowed_sources": {}})
    source = sources.resolve(empty, "anyone")
    assert source.name == "anyone", source
    assert source.credit == "@anyone", source

    cfg = _Cfg({"allowed_sources": {"allowed-guy": {"credit": "@guy", "url": "https://x"}}})
    assert sources.resolve(cfg, "allowed-guy").credit == "@guy"
    unknown = sources.resolve(cfg, "somebody-else")
    assert unknown.name == "somebody-else", unknown
    assert unknown.credit == "@somebody-else", unknown
    assert sources.resolve(cfg, "").credit == "", "an own file has nobody to credit"
    return "channels are optional metadata; unknown channels get a default credit"


def check_upload_templates():
    from . import templates

    cfg = _Cfg(
        {
            "upload": {
                "templates": [
                    {
                        "name": "A",
                        "platform": "youtube",
                        "privacy": "public",
                        "title_prefix": "[X] ",
                        "description_suffix": " #Shorts",
                        "tags": ["new"],
                    }
                ]
            }
        }
    )
    loaded = templates.load(cfg)
    assert loaded[0]["name"] == "A", loaded
    found = templates.find(cfg, "a")
    assert found is not None and found["privacy"] == "public", found
    assert templates.find(cfg, "missing") is None

    applied = templates.apply(
        {"title": "T", "description": "D", "tags": ["old"]}, found
    )
    assert applied["title"] == "[X] T", applied
    assert applied["description"].endswith("#Shorts"), applied
    assert applied["tags"][0] == "new" and "old" in applied["tags"], applied

    default = templates.load(_Cfg({}))[0]
    assert default["name"] == "YouTube Private" and default["privacy"] == "private"
    return "templates load, match names case-insensitively, and apply text/tag overrides"


def check_clip_window():
    assert clip.fit_window(0, 30, 90, 20, 60) == (0, 30)
    assert clip.fit_window(80, 30, 90, 20, 60) == (60, 30)  # start pulled back
    assert clip.fit_window(0, 10, 90, 20, 60) == (0, 20)  # too short -> min
    assert clip.fit_window(0, 90, 90, 20, 60) == (0, 60)  # too long -> max
    assert clip.fit_window(0, 30, 25, 20, 60) == (0, 25)  # whole short file
    try:
        clip.fit_window(0, 30, 15, 20, 60)
        raise AssertionError("expected ValueError for a 15s source")
    except ValueError as exc:
        assert "minimum clip is 20s" in str(exc), exc
    return "every window obeys 20-60s, short sources are refused"


def check_transcribe_probe():
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return "skipped (faster-whisper not installed)"
    if not clip.model_cached():
        return "skipped (the base whisper model is not downloaded yet)"
    assert clip.PROBE_WAV.exists(), clip.PROBE_WAV
    ok, detail = clip.transcription_probe(local_files_only=True)
    assert ok, detail
    return f"real transcription of the test wav: {detail}"


def check_sentence_snap():
    words = [
        {"word": "So", "start": 0.0, "end": 0.2},
        {"word": "here", "start": 0.2, "end": 0.4},
        {"word": "is", "start": 0.4, "end": 0.5},
        {"word": "the", "start": 0.5, "end": 0.6},
        {"word": "thing.", "start": 0.6, "end": 0.9},
        {"word": "Nobody", "start": 1.2, "end": 1.6},
        {"word": "tells", "start": 1.6, "end": 1.9},
        {"word": "you", "start": 1.9, "end": 2.1},
        {"word": "this.", "start": 2.1, "end": 2.5},
        {"word": "Your", "start": 3.0, "end": 3.3},
        {"word": "brain", "start": 3.3, "end": 3.6},
    ]
    starts = clip.sentence_starts(words)
    assert starts == [0.0, 1.2, 3.0], starts

    # A start just after a full stop snaps back to that sentence, not mid-sentence.
    assert clip.snap_to_sentence(1.0, words, 90, 20) == (1.2, True)
    assert clip.snap_to_sentence(2.0, words, 90, 20) == (1.2, True)
    assert clip.snap_to_sentence(0.4, words, 90, 20) == (0.0, True)
    # Too far from any boundary: leave it alone rather than jump across the video.
    assert clip.snap_to_sentence(30.0, words, 90, 20) == (30.0, False)
    # A boundary with less than a full clip left after it is not usable.
    late = [{"word": "End.", "start": 85.0, "end": 85.4}]
    assert clip.snap_to_sentence(84.0, late, 90, 20) == (84.0, False)
    # No words at all (silent source): unchanged.
    assert clip.snap_to_sentence(5.0, [], 90, 20) == (5.0, False)
    return "starts land on sentence starts, never inside a sentence, never shortens a clip"


def check_hook():
    words = [
        {"word": "Your", "start": 0.0, "end": 0.3},
        {"word": "brain", "start": 0.3, "end": 0.6},
        {"word": "asks", "start": 0.6, "end": 0.9},
        {"word": "for", "start": 0.9, "end": 1.0},
        {"word": "a", "start": 1.0, "end": 1.1},
        {"word": "reward.", "start": 1.1, "end": 1.4},
    ]
    cfg = _llm_cfg(hook={"enabled": True})
    real_available, real_json = llm.available, llm.chat_json
    prompts = []

    def boom(*args, **kwargs):
        raise RuntimeError("503 Service Unavailable")

    try:
        llm.available = lambda _cfg: True

        # Three options: the first is invented, the second is grounded, the third
        # is never reached. "Up to 5 words" is allowed.
        def three_options(*args, **kwargs):
            prompts.append(args[0])
            return {
                "hooks": [
                    "Scientists proved this shocking trick",
                    "Your brain asks for reward",
                    "Your brain asks for a reward",
                ]
            }

        llm.chat_json = three_options
        assert clip.build_hook(words, cfg) == "Your brain asks for reward"

        # A shorter grounded option is accepted (up to 5 words).
        llm.chat_json = lambda *a, **k: {"hooks": ["Your brain asks"]}
        assert clip.build_hook(words, cfg) == "Your brain asks"

        # Only invented options: fall back to the first five spoken words.
        llm.chat_json = lambda *a, **k: {"hooks": ["Scientists proved this shocking trick"]}
        assert clip.build_hook(words, cfg) == "Your brain asks for a"

        # The old single-hook shape still works.
        llm.chat_json = lambda *a, **k: {"hook": "Your brain asks for reward"}
        assert clip.build_hook(words, cfg) == "Your brain asks for reward"

        # LLM down, or no LLM at all: still a hook, taken from the transcript.
        llm.chat_json = boom
        assert clip.build_hook(words, cfg) == "Your brain asks for a"
        llm.available = lambda _cfg: False
        llm.chat_json = lambda *a, **k: {"hooks": []}
        assert clip.build_hook(words, cfg) == "Your brain asks for a"

        # Nothing said, or the hook turned off: no hook.
        assert clip.build_hook([], cfg) == ""
        assert clip.build_hook(words, _llm_cfg(hook={"enabled": False})) == ""
    finally:
        llm.available, llm.chat_json = real_available, real_json

    assert prompts, prompts
    assert "3 different hook options" in prompts[0], prompts[0]
    assert "at most 5" in prompts[0], prompts[0]
    assert "Roman" in prompts[0], prompts[0]
    assert "never translate to English" in prompts[0], prompts[0]

    assert clip.transcript_hook("") == ""
    assert clip.transcript_hook("one two three four five six") == "one two three four five"
    assert clip.transcript_hook("one two.") == "one two"

    assert clip.hook_grounded("Your brain asks for a reward", "your brain asks for a reward")
    assert clip.hook_grounded("Your brain ASKS", "your brain asks for a reward")
    assert not clip.hook_grounded("Lose ten pounds fast", "your brain asks for a reward")

    # "ten" and "10" are the same claim, and "buying" is an inflection of "buy".
    # Both were rejected before: a real hook kept getting dropped in a live run.
    spoken = "Wait 10 minutes before you buy anything. The urge disappears."
    assert clip.hook_grounded("Wait ten minutes before buying", spoken)
    assert clip.hook_grounded("wait 10 minutes before you buy", spoken)
    assert clip.hook_grounded("the urge disappears in minutes", spoken)
    # Inflections only - a different word that merely starts the same is not grounded.
    assert not clip.hook_grounded("wait ten minutes before buyer remorse", spoken)
    assert not clip.hook_grounded("scientists proved you lose 100 pounds", spoken)

    # A one-word overshoot is trimmed from a stopword edge, never from a claim.
    assert clip.trim_to_hook_words("Your brain is wired to spend") == "brain is wired to spend"
    assert clip.trim_to_hook_words("  wait   ten  minutes before  buying  ") == "wait ten minutes before buying"
    # Nothing droppable on either edge: left alone so the caller can reject it.
    assert clip.trim_to_hook_words("scientists proved this shocking trick") == "scientists proved this shocking trick"
    # A hook is an on-screen caption, so a trailing full stop the model adds is dropped.
    assert clip.trim_to_hook_words("brain is wired to spend.") == "brain is wired to spend"
    assert clip.trim_to_hook_words("Wait ten minutes before buying.") == "Wait ten minutes before buying"
    return "3 options, first grounded wins, transcript fallback, never empty when there is speech"


def check_hook_credit_ass():
    cfg = _Cfg(
        {
            "video": {"width": 1080, "height": 1920},
            "caption": {"size": 88, "outline": 8, "margin_v": 420},
            "hook": {"enabled": True, "size": 72, "seconds": 2.0},
            "credit": {"size": 34, "margin_v": 320, "outline": 3},
        }
    )
    words = [
        {"word": "Nobody", "start": 0.0, "end": 0.3},
        {"word": "tells", "start": 0.3, "end": 0.6},
    ]
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "subs.ass"
        captions.build_ass(
            words,
            out,
            cfg,
            seam=864.0,
            hook="Your brain asks",
            credit="credit @stream-test",
            duration=30.0,
        )
        text = out.read_text(encoding="utf-8")
        bare = Path(tmp) / "credit-only.ass"
        captions.build_ass([], bare, cfg, seam=864.0, credit="@x", duration=20.0)
        bare_text = bare.read_text(encoding="utf-8")

    # The hook is a rounded box (a \p1 drawing with bezier corners) plus its text.
    assert "\\p1" in text and " b " in text, text
    assert "Style: HookBox," in text and "Style: Hook," in text, text
    hook_line = next(line for line in text.splitlines() if ",Hook," in line)
    assert "0:00:00.00,0:00:02.00" in hook_line, hook_line  # first 2s only
    assert "\\an5\\pos(540," in hook_line, hook_line
    assert "Your brain asks" in hook_line, hook_line

    # The credit runs the whole clip and stays above the bottom 300px.
    credit_line = next(line for line in text.splitlines() if ",Credit," in line)
    assert "0:00:00.00,0:00:30.00" in credit_line, credit_line
    assert "credit @stream-test" in credit_line, credit_line
    assert "\\an2\\pos(540,1600)" in credit_line, credit_line

    # Geometry: under the phone UI, above the eye-line, inside the frame.
    box = captions.hook_box(1080, 1920, 864.0, "Your brain asks", 72, cfg)
    assert box["y"] >= captions.HOOK_MIN_TOP, box
    assert box["y"] + box["h"] <= int(864 * 0.35), box
    assert box["x"] >= 0 and box["x"] + box["w"] <= 1080, box
    long_box = captions.hook_box(1080, 1920, 864.0, "THIS HOOK IS ABSURDLY LONG", 72, cfg)
    assert long_box["size"] < 72, long_box
    assert long_box["x"] >= 0 and long_box["x"] + long_box["w"] <= 1080, long_box

    # A credit-only file burns the credit and no karaoke lines.
    assert "credit @x" in bare_text, bare_text
    assert "\\kf" not in bare_text, bare_text
    return "hook: rounded box for 2s above the eye-line; credit: whole clip, 320px above the bottom"


def check_clip_credit_meta():
    cfg = _Cfg({"llm": {"provider": "gemini", "model": "x"}})
    url = "https://youtube.com/@stream-test"
    meta = clip.build_meta(
        Path("vod.mp4"),
        1,
        None,
        cfg,
        30.0,
        credit="@stream-test",
        source_url=url,
        hook="Your brain asks",
    )
    assert meta["description"].startswith(f"Clip from @stream-test - {url}"), meta["description"]
    assert "#Shorts" in meta["description"], meta["description"]
    assert meta["credit"] == "@stream-test", meta
    assert meta["source_url"] == url, meta
    assert meta["hook"] == "Your brain asks", meta

    # No url configured: never invent one, just leave the link off.
    no_url = clip.build_meta(Path("vod.mp4"), 1, None, cfg, 30.0, credit="@stream-test")
    assert "Clip from @stream-test" in no_url["description"], no_url["description"]
    assert " - " not in no_url["description"], no_url["description"]
    return "description carries the credit and source url; sidecar records credit, url and hook"


def _fake_words(duration: float, step: float = 0.4, sentence: int = 9) -> list[dict]:
    """A synthetic transcript: one word every `step`s, a full stop every `sentence` words."""
    words: list[dict] = []
    when = 0.0
    index = 0
    while when < duration - step:
        index += 1
        text = f"word{index}" + ("." if index % sentence == 0 else "")
        words.append({"word": text, "start": round(when, 3), "end": round(when + step * 0.8, 3)})
        when += step
    return words


def _flat_series(duration: float, value: float = -30.0) -> list[tuple[float, float]]:
    return [(float(t), value) for t in range(0, int(duration) + 1)]


def check_moment_timestamps():
    parse = clip.parse_timestamp
    assert parse(83) == 83.0
    assert parse("83.5") == 83.5
    assert parse("1:23") == 83.0
    assert parse("01:02:03") == 3723.0
    assert parse("83s") == 83.0
    assert parse("1m23s") == 83.0
    assert parse("1,5") == 1.5
    assert parse(True) is None
    assert parse("soon") is None
    assert parse(None) is None
    assert parse("") is None
    assert parse("1:2:3:4") is None

    duration = 120.0
    good = clip.validate_moment(
        {"start": "0:10", "end": "0:40", "reason": "  a   reason ", "hook": "a b c d e"}, duration
    )
    assert good and good["start"] == 10.0 and good["end"] == 40.0, good
    assert good["length"] == 30.0 and good["reason"] == "a reason", good

    bad = [
        {"start": -5, "end": 30},  # before the video
        {"start": 100, "end": 130},  # past the end
        {"start": 40, "end": 30},  # backwards
        {"start": 0, "end": 0},  # empty
        {"start": 0, "end": 10},  # too short
        {"start": 0, "end": 90},  # too long
        {"start": "soon", "end": "later"},  # not timestamps
        "10-40",  # not an object
        None,
    ]
    for raw in bad:
        assert clip.validate_moment(raw, duration) is None, raw
    # A lenient --min/--max on the command line cannot widen the 20-60s rule.
    assert clip.validate_moment({"start": 0, "end": 12}, duration, 5, 120) is None
    return "seconds/clock forms parse; out-of-range, backwards and non-20-60s moments are dropped"


def check_moment_planning():
    duration = 240.0
    words = _fake_words(duration)
    series = _flat_series(duration)
    answer = {
        "moments": [
            {"start": "0:20", "end": "0:55", "reason": "strongest", "hook": "one two three four five"},
            {"start": "-0:05", "end": "0:30", "reason": "before the video", "hook": "bad"},
            {"start": "0:70", "end": "0:105", "reason": "second", "hook": "second hook here now"},
            {"start": "0:40", "end": "0:30", "reason": "backwards", "hook": "bad"},
            {"start": "0:120", "end": "0:150", "reason": "third", "hook": "third hook here now"},
            {"start": "0:160", "end": "0:170", "reason": "too short", "hook": "bad"},
            {"start": "0:180", "end": "0:280", "reason": "too long", "hook": "bad"},
            {"start": "0:210", "end": "0:240", "reason": "fourth", "hook": "fourth hook here now"},
            {"start": "soon", "end": "later", "reason": "garbage", "hook": "bad"},
        ]
    }
    prompts: list[str] = []
    saved_available, saved_chat = llm.available, llm.chat_json
    llm.available = lambda cfg: True
    llm.chat_json = lambda prompt, cfg, max_tokens=8000: prompts.append(prompt) or answer
    try:
        moments = clip.plan_moments(words, series, duration, 3, 20.0, 60.0, _Cfg({}))
        all_of_them = clip.plan_moments(words, series, duration, 10, 20.0, 60.0, _Cfg({}))
    finally:
        llm.available, llm.chat_json = saved_available, saved_chat

    assert prompts and clip.MOMENT_PROMPT in prompts[0], prompts[:1]
    assert "[0:00:00]" in prompts[0], "the transcript must carry absolute timestamps"
    assert len(moments) == 3, [m["reason"] for m in moments]
    assert len(all_of_them) == 4, [m["reason"] for m in all_of_them]
    assert "fourth" not in [m["reason"] for m in moments], "top clips_per_video only"
    assert all(m["reason"] in {"strongest", "second", "third", "fourth"} for m in all_of_them)
    scores = [m["score"] for m in moments]
    assert scores == sorted(scores, reverse=True), scores
    starts = clip.sentence_starts(words)
    for moment in all_of_them:
        assert 20.0 - 0.05 <= moment["length"] <= 60.0 + 0.05, moment
        assert moment["start"] in starts, (moment["start"], "not a sentence boundary")
        assert moment["llm"] is not None and 0.0 <= moment["score"] <= 1.0, moment
        assert moment["loudness"] == 0.5 and moment["chat"] is None, moment
    for earlier, later in zip(all_of_them, all_of_them[1:]):
        assert earlier["end"] + 1.0 <= later["start"] or later["end"] + 1.0 <= earlier["start"], (
            earlier["start"],
            later["start"],
        )
    return "validated, snapped to sentences, de-overlapped; 9 answers -> 4 usable -> top 3"


def check_moment_fallback():
    duration = 240.0
    words = _fake_words(duration)
    series = _flat_series(duration)
    saved_available, saved_chat = llm.available, llm.chat_json
    llm.available = lambda cfg: True
    try:
        def boom(prompt, cfg, max_tokens=8000):
            raise llm.LLMUnavailable("429 busy", 429)

        llm.chat_json = boom
        assert clip.plan_moments(words, series, duration, 3, 20.0, 60.0, _Cfg({})) == []
        llm.chat_json = lambda prompt, cfg, max_tokens=8000: {"moments": [{"start": "x"}]}
        assert clip.plan_moments(words, series, duration, 3, 20.0, 60.0, _Cfg({})) == []
        llm.chat_json = lambda prompt, cfg, max_tokens=8000: {"unexpected": True}
        assert clip.plan_moments(words, series, duration, 3, 20.0, 60.0, _Cfg({})) == []
        llm.available = lambda cfg: False
        assert clip.plan_moments(words, series, duration, 3, 20.0, 60.0, _Cfg({})) == []
    finally:
        llm.available, llm.chat_json = saved_available, saved_chat

    fallback = clip.loudness_moments(series, duration, 3, 20.0, 60.0)
    assert len(fallback) == 3, fallback
    for moment in fallback:
        assert 20.0 - 0.05 <= moment["length"] <= 60.0 + 0.05, moment
        assert moment["llm"] is None and moment["reason"], moment
        assert moment["start"] >= 0.0 and moment["end"] <= duration + 0.05, moment
    return "LLM errors/garbage/no-LLM -> []; loudness picker still yields 3 legal moments"


def check_livechat_parse():
    import shutil

    from . import livechat

    def action(offset: float, renderer: str, weight_text: str = "") -> dict:
        item = {renderer: {}}
        return {
            "replayChatItemAction": {
                "videoOffsetTimeMsec": str(int(offset * 1000)),
                "actions": [{"addChatItemAction": {"item": item}}],
            }
        }

    data = [
        action(10, "liveChatTextMessageRenderer"),
        action(100, "liveChatTextMessageRenderer"),
        action(100.5, "liveChatPaidMessageRenderer"),
        action(101, "liveChatMembershipItemRenderer"),
        action(102, "liveChatTextMessageRenderer"),
        action(103, "liveChatTextMessageRenderer"),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "vod.mp4"
        source.write_bytes(b"x")
        (Path(tmp) / "vod.live_chat.json").write_text(
            json.dumps(data), encoding="utf-8"
        )
        scores = livechat.spikes(source, 200.0, _Cfg({}))
        assert scores, "expected chat spikes"
        assert all(0.0 <= score <= 1.0 for _, score in scores), scores
        peak_time, peak = max(scores, key=lambda item: item[1])
        assert peak == 1.0 and abs(peak_time - 100.0) <= 15.0, (peak_time, peak)

        # A section download shifts chat offsets back to its own timebase.
        (Path(tmp) / "vod.chat_offset.json").write_text(
            json.dumps({"offset": 95.0}), encoding="utf-8"
        )
        shifted = livechat.spikes(source, 200.0, _Cfg({}))
        shifted_peak, _ = max(shifted, key=lambda item: item[1])
        assert abs(shifted_peak - 5.0) <= 15.0, shifted_peak
        shutil.rmtree(tmp, ignore_errors=True)
    return "chat replay offsets and paid/membership weights become 0..1 spikes"


def check_livechat_json_lines():
    from . import livechat

    def line(second):
        item = {"liveChatTextMessageRenderer": {"message": "a\u2028b"}}
        return json.dumps(
            {"replayChatItemAction": {
                "videoOffsetTimeMsec": str(second * 1000),
                "actions": [{"addChatItemAction": {"item": item}}],
            }},
            ensure_ascii=False,
        )

    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "vod.mp4"
        source.write_bytes(b"x")
        # What yt-dlp really writes: one action per line. The last one is cut off.
        rows = [line(s) for s in (10, 100, 101, 102, 103)] + [line(104)[:40]]
        (Path(tmp) / "vod.live_chat.json").write_text("\n".join(rows) + "\n", encoding="utf-8")
        scores = livechat.spikes(source, 200.0, _Cfg({}))
    assert scores, "a JSON Lines replay must be read"
    assert abs(max(scores, key=lambda item: item[1])[0] - 100.0) <= 15.0, scores
    return "yt-dlp's one-action-per-line replay is read; a cut-off line is skipped"


def check_fill_moments():
    def pick(start, length, score):
        return {"start": float(start), "end": float(start + length), "length": float(length),
                "llm": 0.9, "score": score, "reason": "picked", "hook": ""}

    def distinct(moments, duration):
        ordered = sorted(moments, key=lambda m: m["start"])
        assert ordered[0]["start"] >= 0 and ordered[-1]["end"] <= duration + 0.01, ordered
        assert all(b["start"] >= a["end"] - 0.05 for a, b in zip(ordered, ordered[1:])), ordered

    series = _flat_series(600.0)
    # Every one of these crosses a 60s slot edge; they used to be thrown away.
    picks = [pick(s, 45, 0.9 - i / 100) for i, s in enumerate((40, 110, 170, 290, 350, 400, 470, 530))]
    filled = clip.fill_moments(picks, series, 600.0, 10, 20.0, 60.0)
    assert len(filled) == 10, len(filled)
    assert sum(m["reason"] == "picked" for m in filled) == 8, filled
    distinct(filled, 600.0)

    # No picks at all: one clip from each equal section.
    filled = clip.fill_moments([], series, 600.0, 5, 20.0, 60.0)
    assert len(filled) == 5 and all(m.get("bounds") for m in filled), filled
    distinct(filled, 600.0)

    # No room left for the missing clip: the weakest pick goes, the best stays.
    picks = [pick(15, 45, 0.9), pick(75, 45, 0.5)]
    filled = clip.fill_moments(picks, series, 130.0, 3, 20.0, 60.0)
    assert len(filled) == 3 and picks[0] in filled and picks[1] not in filled, filled
    distinct(filled, 130.0)

    # Short sources: a pick that is only too long is shortened, not refused.
    short = clip.validate_moment({"start": 0, "end": 30}, 50.0, 10.0, 16.7)
    assert short and short["length"] == 16.7, short
    assert "20-30 second short" in clip._moment_prompt("x", 20.0, 30.0)
    return "picked moments survive wherever they are; only the free time is filled"


def check_live_window():
    from . import livestream

    base = "https://x.test/live/"
    text = (
        "#EXTM3U\n#EXT-X-PROGRAM-DATE-TIME:2026-01-01T00:00:00.000+00:00\n"
        + "".join(f"#EXTINF:5.0,\nseg{i}.ts\n" for i in range(100))
    )
    _, rows = livestream.parse_playlist(text, base)
    zero = rows[0]["start"]
    assert len(rows) == 100 and rows[-1]["end"] == zero + 500, rows[-1]
    assert rows[2]["url"] == base + "seg2.ts", rows[2]

    # YouTube's live audio has no acodec at all; only "none" means silent.
    def fmt(number, height, vcodec, acodec):
        return {"format_id": number, "height": height, "vcodec": vcodec, "acodec": acodec,
                "url": base + number, "protocol": "m3u8_native"}

    meta = {"formats": [fmt("233", None, "none", None), fmt("234", None, "none", None),
                        fmt("270", 1080, "avc1", "none"), fmt("232", 720, "avc1", "none")]}
    assert [f["format_id"] for f in livestream.pick_formats(meta)] == ["270", "234"]
    assert [f["format_id"] for f in livestream.pick_formats(meta, 720)] == ["232", "234"]

    saved = livestream._get
    livestream._get = lambda url, headers: types.SimpleNamespace(text=text, content=b"")
    try:
        livestream.save_window(meta, zero - 9000, zero - 8910, Path("never.mp4"))
        raise AssertionError("a moment older than the rewind window must be refused")
    except livestream.LiveError as exc:
        assert "rewound" in str(exc), exc
    finally:
        livestream._get = saved
    return "pieces are timed by the wall clock, audio is found, too-old moments are refused"


def check_livehunt_joins_midway():
    from . import livehunt

    # A steady chat, first seen two hours into the stream, is not a spike ...
    steady = [(7200.0 + second, 1.0) for second in range(0, 300)]
    assert livehunt.detect(steady) == [], livehunt.detect(steady)
    # ... but a real burst after the join still is.
    burst = sorted(steady + [(7400.0 + i / 10, 1.0) for i in range(90)])
    found = livehunt.detect(burst)
    assert len(found) == 1 and abs(found[0]["time_seconds"] - 7405.0) < 1, found
    return "joining a running stream does not invent a spike"


def check_livehunt_clips_running_stream():
    from . import fetch, livehunt, livestream

    windows, clipped = [], []
    meta = {"id": "abcdefghijk", "is_live": True, "release_timestamp": 1000.0, "channel": "c"}
    saved = (fetch._dump_metadata, livestream.save_window, clip.clip_video)

    def save_window(meta, start, end, dest):
        windows.append((start, end))
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"x")
        return end - start

    fetch._dump_metadata = lambda url, timeout=120, cookies_from_browser="": meta
    livestream.save_window = save_window
    clip.clip_video = lambda path, cfg, **kw: clipped.append(kw) or [{"file": "x"}]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            made = livehunt._clip_all(
                _queue_cfg(tmp), "https://youtu.be/abcdefghijk", "", [{"time_seconds": 500.0}]
            )
    finally:
        fetch._dump_metadata, livestream.save_window, clip.clip_video = saved
    assert made == 1 and windows == [(1470.0, 1560.0)], (made, windows)
    assert clipped[0]["source_url"] == "https://youtu.be/abcdefghijk", clipped
    return "a spike is clipped while the stream is still running"


def check_make_upload_is_counted():
    from unittest.mock import patch

    from . import make as makemod
    from . import render, state, tts

    script_data = {"title": "T", "description": "D", "tags": [], "words": 1, "source": "llm",
                   "scenes": [{"text": "hi", "visual": "v"}]}
    with tempfile.TemporaryDirectory() as tmp:
        cfg = _queue_cfg(tmp, publish={"youtube": {"daily_limit": 1}})
        cfg.data["paths"]["assets"] = tmp
        with patch.object(state, "STATE_FILE", Path(tmp) / "state.json"), \
                patch.object(makemod.scriptmod, "build", return_value=script_data), \
                patch.object(tts, "synth", return_value=([], 1.0, False)), \
                patch.object(tts, "pad_tail", return_value=1.0), \
                patch.object(visuals, "fetch", return_value=None), \
                patch.object(makemod, "ffprobe_duration", return_value=1.0), \
                patch.multiple(render, scene_clip=lambda *a: None, concat=lambda *a: None,
                               assemble_voice=lambda *a: None, pick_music=lambda cfg: None,
                               mux=lambda *a, **k: None), \
                patch.object(captions, "build_ass", return_value=None), \
                patch.object(upload, "upload", return_value="vid1") as sent:
            first = makemod.make("one", cfg, do_upload=True)
            second = makemod.make("two", cfg, do_upload=True)
            counted = state.uploads_today("youtube")
        sidecar = json.loads(Path(first["file"]).with_suffix(".json").read_text(encoding="utf-8"))
    assert counted == 1 and sent.call_count == 1, (counted, sent.call_count)
    assert sidecar["video_id"] == "vid1" and sidecar["url"].endswith("/vid1"), sidecar
    assert "daily limit" in second["upload_error"], second
    assert "video_id" not in state.without_upload(sidecar)
    return "make --upload counts towards the daily limit and is recorded in the sidecar"


def check_download_reuse_and_cleanup():
    import os

    from . import cleanup, fetch

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cfg = _Cfg({"paths": {"out": str(root / "out"), "work": str(root / "work")}})
        folder = root / "work" / "downloads"
        folder.mkdir(parents=True)
        (root / "out").mkdir()
        for name in ("used", "unused", "fresh"):
            video = folder / f"{name}-Title.mp4"
            video.write_bytes(b"x")
            video.with_suffix(".fetch.json").write_text('{"channel": "c", "start": null}', encoding="utf-8")
            if name != "fresh":
                os.utime(video, (1, 1))
        (root / "out" / "a.json").write_text(
            json.dumps({"source": str(folder / "used-Title.mp4")}), encoding="utf-8"
        )
        assert fetch.find_download(folder, "used")["file"].endswith("used-Title.mp4")
        assert fetch.find_download(folder, "use") is None, "only the whole id may match"
        assert [p.name for p in cleanup.unused_downloads(cfg)] == ["unused-Title.mp4"]
        (root / "out" / "b.json").write_text("{broken", encoding="utf-8")
        try:
            cleanup.unused_downloads(cfg)
            raise AssertionError("an unreadable sidecar must stop the cleanup")
        except cleanup.CleanupError:
            pass
    return "a finished download is reused; cleanup lists only old files no clip uses"


def check_before_you_post():
    """The before-you-post check stops what can't be posted and asks about everything that needs a person."""
    from . import precheck

    meta = {"title": "Big win", "description": "Nice #shorts #gta", "channel": "Some Creator", "credit": "@Some Creator",
            "source_url": "https://youtu.be/x", "transcript": " ".join(["word"] * 60), "duration": 30}
    talk = [-20.0] * 60

    def levels(items):
        return {item["id"]: item["level"] for item in items}

    items = precheck.run(meta, title="Big win", description=meta["description"], duration=30, size=(1080, 1920),
                         levels=talk, permissions={})
    found = levels(items)
    assert found["permission"] == "warn" and found["credit"] == "warn" and found["reuse"] == "warn", found
    assert found["length"] == "ok" and found["title"] == "ok" and found["music"] == "ok", found
    assert precheck.summary(items)["stops"] == 0
    with tempfile.TemporaryDirectory() as tmp:
        store = Path(tmp) / "permissions.json"
        precheck.save_permission(store, "@Some  Creator", "yes")
        assert precheck.load_permissions(store)["somecreator"]["answer"] == "yes"
        credited = precheck.add_credit(meta["description"], meta)
        items = precheck.run({**meta, "cover_file": "c.jpg"}, title="Big win", description=credited, duration=30,
                             size=(1080, 1920), levels=talk, permissions=precheck.load_permissions(store))
        found = levels(items)
        assert found["permission"] == "ok" and found["credit"] == "ok" and found["reuse"] == "ok", found
        precheck.save_permission(store, "", "own", clip="a.mp4")
        assert precheck.load_permissions(store)["clip:a.mp4"]["answer"] == "own"
        try:
            precheck.save_permission(store, "", "yes")
            raise AssertionError("a permission needs a channel or a clip")
        except ValueError:
            pass
    long = precheck.run({**meta, "silent_scenes": [2]}, title="", description="#a " * 70, duration=200,
                        size=(1920, 1080), levels=talk, permissions={})
    found = levels(long)
    assert found["length"] == "stop" and found["title"] == "stop" and found["blocked"] == "stop", found
    assert found["shape"] == "warn" and found["hashtags"] == "warn", found
    assert precheck.summary(long)["text"].startswith("Fix 3 things"), precheck.summary(long)
    named = levels(precheck.run(meta, title="20261116-231247 clip3", description="", duration=30, size=None,
                                levels=talk, permissions={}))
    assert named["title"] == "warn" and named["hashtags"] == "tip", named
    quiet_talk = {**meta, "transcript": "hey"}
    assert precheck.music_guess(quiet_talk, [-18.0] * 60, 30)[0], "loud sound with almost no talking looks like music"
    assert precheck.music_guess({**meta, "title": "Best song remix"}, talk, 30)[0]
    assert not precheck.music_guess(meta, [-18.0, -50.0] * 30, 30)[0]
    unknown = levels(precheck.run({**meta, "channel": "unknown", "source_url": ""}, title="Big win",
                                  description="x", duration=30, size=None, levels=talk, permissions={}))
    assert unknown["permission"] == "warn" and "credit" not in unknown, unknown
    mine = levels(precheck.run({**meta, "channel": "", "source_url": ""}, title="Big win", description="x", duration=30,
                               size=None, levels=talk, permissions={}, uploaded_by_you=True))
    assert mine["permission"] == "ok" and "reuse" not in mine, mine
    return "too long, no title and blocked videos stop; permission is saved per channel or clip; music is guessed"


def check_free_up_space():
    """The storage page counts clips per original, never offers kept files, and clears only temporary files."""
    import os

    from . import cleanup

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cfg = _Cfg({"paths": {"out": str(root / "out"), "work": str(root / "work")}})
        work, out = root / "work", root / "out"
        for folder in ("downloads", "studio-batches/abc/downloads", "old", "cache", "edit-frames/x", "scans",
                       "20261101-120000-clip-demo", "20991231-235959-clip-new"):
            (work / folder).mkdir(parents=True)
        out.mkdir()
        used = work / "downloads" / "AAAAAAAAAAA-Big video.mp4"
        used.write_bytes(b"x" * 300)
        spare = work / "studio-batches" / "abc" / "downloads" / "BBBBBBBBBBB-Spare.webm"
        spare.write_bytes(b"x" * 200)
        fresh = work / "old" / "fresh.mp4"
        fresh.write_bytes(b"x" * 100)
        (work / "downloads" / "AAAAAAAAAAA-Big video.fetch.json").write_text("{}", encoding="utf-8")
        for video in (used, spare):
            os.utime(video, (1, 1))
        (out / "a.json").write_text(json.dumps({"source": str(used)}), encoding="utf-8")
        (out / "b.json").write_text(json.dumps({"source": str(used)}), encoding="utf-8")
        found = {item["id"]: item for item in cleanup.originals(cfg)}
        assert set(found) == {"downloads/AAAAAAAAAAA-Big video.mp4", "studio-batches/abc/downloads/BBBBBBBBBBB-Spare.webm",
                              "old/fresh.mp4"}, found.keys()
        big = found["downloads/AAAAAAAAAAA-Big video.mp4"]
        assert (big["title"], big["clips"], big["bytes"], big["recent"]) == ("Big video", 2, 300, False), big
        assert found["old/fresh.mp4"]["recent"], "a video touched just now is marked in use"
        (work / "cache" / "transcript-1.json").write_text("{}", encoding="utf-8")
        (work / "scans" / "s.json").write_text("{}", encoding="utf-8")
        (work / "edit-frames" / "x" / "f.jpg").write_bytes(b"x" * 50)
        (work / "check.png").write_bytes(b"x" * 25)
        (work / "20261101-120000-clip-demo" / "seg.wav").write_bytes(b"x" * 10)
        os.utime(work / "20261101-120000-clip-demo", (1, 1))
        (work / "20991231-235959-clip-new" / "seg.wav").write_bytes(b"x")
        assert cleanup.temp_bytes(cfg) == 85, cleanup.temp_bytes(cfg)
        assert cleanup.clear_temp(cfg) == 85
        assert not (work / "20261101-120000-clip-demo").exists() and (work / "20991231-235959-clip-new").exists()
        assert (work / "cache" / "transcript-1.json").exists() and (work / "scans" / "s.json").exists(), "kept files"
        assert used.exists() and spare.exists(), "clearing temporary files never deletes videos"
    return "originals are counted per clip; temporary files are cleared; transcripts, scans and videos are kept"


def _auto_cfg(tmp, **auto_settings):
    cfg = _queue_cfg(tmp, publish={"youtube": {"daily_limit": 6}})
    cfg.data["auto"] = {"channels_file": str(Path(tmp) / "channels.txt"), "live": False, **auto_settings}
    cfg.data["studio"] = {"youtube_account": str(Path(tmp) / "account.json")}
    return cfg


def check_auto_channels():
    from . import auto

    home = "https://www.youtube.com/"
    for text in ("@Some.Name", "Some.Name", home + "@Some.Name/streams?x=1", "youtube.com/@Some.Name/"):
        assert auto.channel_url(text) == home + "@Some.Name", text
    for text in (home + "watch?v=abcdefghijk", "https://example.com/@name", ""):
        try:
            auto.channel_url(text)
            raise AssertionError(f"{text!r} is not a channel")
        except auto.AutoError:
            pass
    with tempfile.TemporaryDirectory() as tmp:
        cfg = _auto_cfg(tmp)
        auto.add_channel(cfg, "@one")
        auto.add_channel(cfg, "@ONE")
        auto.add_channel(cfg, "@two")
        assert auto.read_channels(cfg) == [home + "@one", home + "@two"]
        assert auto.remove_channel(cfg, "@one") and not auto.remove_channel(cfg, "@one")
        assert auto.read_channels(cfg) == [home + "@two"]
        assert (Path(tmp) / "channels.txt").read_text(encoding="utf-8").startswith("# Channels")
    return "channel links are normalised; the list is edited without losing its comments"


def check_auto_discovers_new():
    from . import auto

    def row(name, status=None, duration=900):
        return {"id": name, "title": name, "duration": duration, "live_status": status}

    with tempfile.TemporaryDirectory() as tmp:
        memory = auto.Memory(_auto_cfg(tmp))
        new = lambda: {v for v, e in memory.videos.items() if e["status"] == "new"}  # noqa: E731
        see = lambda *tabs: auto.discover(memory, "https://x/@c", list(tabs), auto.DEFAULTS)  # noqa: E731
        live = see([row("tiny", duration=30), row("v2"), row("v1")], [row("l1", "is_live"), row("s1", "was_live")])
        assert live == ["l1"] and new() == {"v2"}, (live, memory.videos)
        # v3 is new, v0 only moved into view, and the stream has finished.
        live = see([row("v3"), row("v2"), row("v1"), row("v0")], [row("l1", "was_live"), row("s1", "was_live")])
        assert live == [] and new() == {"v3", "v2", "l1"}, (live, memory.videos)
    return "a new channel starts with one video; later only new ones and finished streams"


def check_auto_run():
    from unittest.mock import patch

    from . import auto, fetch, state, studio_publish

    sent = []

    def publish(cfg, platform, body, action="publish"):
        if action == "status":
            return {"pending": False}
        if len(sent) == 1 and not down:
            down.append(1)
            raise ConnectionError("offline")
        sent.append(body)
        return {"studio_url": "u"}

    down: list = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cfg = _auto_cfg(tmp)
        auto.add_channel(cfg, "@one")

        def clip_video(path, cfg, channel="", count=0, source_url=""):
            made = []
            for number in range(count):
                video = root / f"c{number}.mp4"
                video.write_bytes(b"x")
                video.with_suffix(".json").write_text('{"title": "T", "duration": 20}', encoding="utf-8")
                made.append({"file": str(video)})
            return made

        info = {"file": str(root / "src.mp4"), "channel": "c", "fetched_at": "2000-01-01T00:00:00+00:00"}
        rows = {"videos": [{"id": "v1", "title": "v1", "duration": 900}], "streams": []}
        with patch.object(state, "STATE_FILE", root / "state.json"), \
                patch.object(auto, "list_tab", side_effect=lambda url, tab, cookies="": rows[tab]), \
                patch.object(fetch, "fetch", return_value=info), \
                patch.object(clip, "clip_video", side_effect=clip_video) as clipped, \
                patch.object(studio_publish, "publish", side_effect=publish):
            first = auto.run(cfg)
            assert first["made"] == 3 and first["waiting"] == 3, first
            assert "not connected" in first["problems"][0], first
            (root / "account.json").write_text('{"id": "a"}', encoding="utf-8")
            second = auto.run(cfg)
            assert second["uploaded"] == 1 and second["waiting"] == 2, second
            assert "could not be reached" in second["problems"][0], second
            third = auto.run(cfg)
            fourth = auto.run(cfg)
        assert third["uploaded"] == 2 and third["waiting"] == 0, third
        assert fourth["made"] == fourth["uploaded"] == 0 and clipped.call_count == 1, fourth
        assert {body["privacy"] for body in sent} == {"private"} and len(sent) == 3, sent
        assert not auto.Memory(cfg).downloads, "a download that was already there is never tidied up"

        with auto.single_run(cfg):
            try:
                auto.run(cfg)
                raise AssertionError("two runs at once must be refused")
            except auto.AutoError:
                pass
    return "each video is clipped once; clips upload as private and survive an outage"


def check_clip_editor():
    """The editor refuses bad edits, and its frames, stickers and sounds are real files."""
    import tempfile

    from . import editor

    good = {"start": 10, "end": 40, "layout": "full", "caption_style": "fire", "frame": "neon", "frame_color": "#ff2bd6",
            "stickers": [{"emoji": "1f525", "x": 2, "y": -1, "size": 9, "from": 5, "to": 99}, {"emoji": "../../x"}],
            "sounds": [{"sound": "boom", "at": 500}, {"sound": "nope"}]}
    edit = editor.clean(good, editor.MAX_LENGTH, 600)
    assert (edit["start"], edit["end"]) == (10, 40), edit
    assert edit["stickers"] == [{"emoji": "1f525", "x": 1.0, "y": 0.0, "size": 0.6, "from": 5.0, "to": 30.0}], edit["stickers"]
    assert edit["sounds"] == [{"sound": "boom", "at": 29.9, "volume": 0.6}], edit["sounds"]
    for bad, words in (({**good, "end": 11}, "at least 3"), ({**good, "end": 400}, "3 minutes"),
                       ({**good, "start": 590, "end": 700}, "outside"), ({**good, "layout": "split"}, "facecam"),
                       ({**good, "layout": "spin"}, "layout")):
        try:
            editor.clean(bad, editor.MAX_LENGTH, 600)
        except editor.EditError as exc:
            assert words in str(exc), (words, str(exc))
        else:
            raise AssertionError(f"accepted a bad edit: {bad}")
    look = editor.look(edit)
    assert look["caption"]["spoken_color"] == "&H00006AFF", look["caption"]
    assert editor.sticker_names() and len(editor.sticker_names()) >= 40, "the sticker pack is missing"
    with tempfile.TemporaryDirectory() as folder:
        for name in editor.FRAMES:
            if name in ("none", "custom"):
                continue
            image = editor.frame_image(name, "#2f8bff")
            assert image.size == (1080, 1920) and image.mode == "RGBA", name
            alpha = image.getchannel("A")
            assert alpha.getpixel((540, 960)) < 60, f"{name} covers the middle of the video"
        import shutil

        if shutil.which("ffmpeg"):  # the sounds are made by ffmpeg; CI has none
            sound = editor.sound_file("pop", Path(folder))
            assert sound.stat().st_size > 10_000, sound
        boxes = editor.sticker_overlays(edit)
        assert boxes[0]["w"] == 648 and boxes[0]["x"] == 1080 - 324, boxes
    return "bad trims, layouts and stickers are refused; 11 frames keep the middle clear; sounds are made"


def check_cover_maker():
    """Every cover style draws a full-size picture; odd input is cleaned; uploads find the saved cover."""
    import json as _json
    import tempfile

    from PIL import Image

    from . import cover, studio_publish

    spec = cover.clean({"text": "  Wait #shorts for 🔥 the end  ", "style": "nope", "zoom": 9, "at": -3, "size": 0.1,
                        "highlight": 99, "emoji": "../../x", "picture": "clean", "place": "side"}, 20.0, False)
    assert spec["text"] == "Wait for the end", spec["text"]
    assert (spec["style"], spec["place"], spec["picture"], spec["emoji"]) == ("punch", "top", "clip", ""), spec
    assert (spec["zoom"], spec["at"], spec["size"], spec["highlight"]) == (1.6, 0.0, 0.7, 3), spec
    try:
        cover.clean("x", 20.0, True)  # type: ignore[arg-type]
    except cover.CoverError:
        pass
    else:
        raise AssertionError("accepted a cover that is not a dict")
    meta = {"title": "Bar me lagi shart bani sabse bada scandal #shorts", "hook": "He did not expect this", "duration": 40}
    ideas = cover.suggestions(meta)
    assert ideas[0] == "He did not expect this" and "Bar me lagi shart" in ideas and len(ideas) <= 10, ideas
    assert cover.default(meta, True)["text"] == "He did not expect this"
    picture = Image.new("RGB", (720, 1280), (40, 90, 140))
    for style in cover.STYLES:
        for place in cover.PLACES:
            image = cover.render(picture, {**spec, "style": style, "place": place,
                                           "text": "A really long headline that has to wrap onto several lines"})
            assert image.size == (1080, 1920) and image.mode == "RGB", style
            colours = image.resize((54, 96)).getcolors(54 * 96)
            assert colours is None or len(colours) > 3, f"{style} drew no headline"
    plain = cover.render(picture, {**spec, "text": ""})
    assert plain.getpixel((540, 960))[2] > 100, "a cover with no headline keeps the picture"
    hindi = cover.render(picture, {**spec, "text": "यह देखो"})
    assert hindi.size == (1080, 1920)
    with tempfile.TemporaryDirectory() as folder:
        clip = Path(folder) / "clip.mp4"
        clip.write_bytes(b"x")
        assert studio_publish.saved_cover(clip) is None
        made = Path(folder) / "made.jpg"
        plain.save(made)
        clip.with_suffix(".json").write_text(_json.dumps({"cover_file": str(made)}), encoding="utf-8")
        assert studio_publish.saved_cover(clip) == made
        made.unlink()
        assert studio_publish.saved_cover(clip) is None, "a deleted cover falls back to a frame"
    return f"{len(cover.STYLES)} styles x {len(cover.PLACES)} places draw; odd input cleaned; uploads use the saved cover"


def check_heat_moments():
    """The heat graph blends the lanes it has and explains each moment."""
    from . import heat, scan

    duration = 600.0
    messages = [(float(t), 1.0) for t in range(0, 600, 20)] + [(300.0 + i * 0.2, 1.0) for i in range(80)]
    words = [{"word": w, "start": 100.0 + i * 0.4, "end": 100.3 + i * 0.4}
             for i, w in enumerate(["wow", "insane", "bro", "wow"] * 5)]
    series = [(t * 0.5, -40.0 + (25.0 if 440 <= t * 0.5 < 450 else 0.0)) for t in range(1200)]
    heatmap = [{"start_time": t, "end_time": t + 6, "value": 1.0 if t in (0, 498) else 0.2} for t in range(0, 600, 6)]
    comments = [{"text": "5:01 the chat went crazy", "like_count": 40}, {"text": "lol at 05:02", "like_count": 0},
                {"text": "no time here"}, {"text": "1:99 is not a time"}]
    report = heat.build(duration, heatmap=heatmap, messages=messages, comments=comments, series=series, words=words)
    assert len(report["heat"]) == 480 and max(report["heat"]) == 100, report["heat"][:5]
    assert set(report["lanes"]) == set(heat.LANES), report["lanes"].keys()
    first = report["moments"][0]
    assert first["start"] <= 300 <= first["end"], first
    assert any("Chat" in r and "busier" in r for r in first["reasons"]), first["reasons"]
    assert any("comments point here" in r for r in first["reasons"]), first["reasons"]
    found = [m for m in report["moments"] if m["start"] <= 101 <= m["end"]]
    assert found and any("Streamer reacts" in r for r in found[0]["reasons"]), report["moments"]
    assert not any(m["end"] <= 30 for m in report["moments"][:3]), "the replay spike at 0:00 is discounted"
    peaks = [m["peak"] for m in report["moments"]]
    assert all(abs(a - b) >= 30 for i, a in enumerate(peaks) for b in peaks[i + 1:]), peaks
    assert report["signals"]["comments"]["detail"] == "2 timestamps", report["signals"]["comments"]
    empty = heat.build(120.0)
    assert empty["moments"] == [] and not any(v["ok"] for v in empty["signals"].values())
    assert heat.scan_id(Path("x.mp4"), "QQV-0OUGxGs") == "QQV-0OUGxGs"
    assert heat.valid_id("QQV-0OUGxGs") and not heat.valid_id("../x") and not heat.valid_id("")
    assert scan.parse_custom("12:30-13:10") == (750.0, 790.0)
    for bad in ("13:10-12:30", "1:00-1:01", "0:00-4:00", "soon"):
        try:
            scan.parse_custom(bad)
            raise AssertionError(f"{bad} must be refused")
        except ValueError:
            pass


def check_auto_youtube():
    from unittest.mock import patch

    from . import auto, studio_publish

    class RefreshError(Exception):
        pass

    with tempfile.TemporaryDirectory() as tmp:
        cfg = _auto_cfg(tmp)
        assert auto.youtube_state(cfg).startswith("NOT connected"), "no account file"
        path = studio_publish.account_path(cfg, "youtube")
        path.write_text(json.dumps({"id": "UC1", "name": "RRK Shorts", "credentials": {}}), encoding="utf-8")
        with patch.object(studio_publish, "youtube_credentials", return_value=object()):
            assert auto.youtube_state(cfg) == "connected (RRK Shorts)"
        with patch.object(studio_publish, "youtube_credentials", side_effect=RefreshError("invalid_grant")):
            assert "EXPIRED" in auto.youtube_state(cfg) and "7" in auto.youtube_state(cfg)
        with patch.object(studio_publish, "youtube_credentials", side_effect=OSError("offline")):
            assert "could not check" in auto.youtube_state(cfg)
        with patch.object(studio_publish, "connect", side_effect=TimeoutError("browser closed")):
            try:
                auto.connect_youtube(cfg)
                raise AssertionError("a failed sign-in must be reported")
            except auto.AutoError as exc:
                assert "7" in str(exc)
        with patch("builtins.input", side_effect=["7", "0"]), patch.object(auto, "show_status"), \
                patch.object(auto, "connect_youtube") as connect:
            auto.menu(cfg)
        assert connect.call_count == 1, "menu option 7 connects YouTube"
        reason = auto._upload_problem(cfg, {}, RefreshError("invalid_grant"), {})
        assert "Settings" in reason, reason
    return "status shows connected / expired / offline; menu 7 and a failed sign-in are handled"


def check_auto_links():
    from unittest.mock import patch

    from . import auto, fetch, state

    watch = "https://www.youtube.com/watch?v=abcdefghijk"
    for text in (watch + "&list=PL1&t=5s", "https://youtu.be/abcdefghijk?si=x", "youtube.com/shorts/abcdefghijk"):
        assert auto.read_link(text) == ("abcdefghijk", watch), text
    assert auto.read_link("https://example.com/v/1")[1] == "https://example.com/v/1"
    for text in ("hello", "--exec x", "https://www.youtube.com/@name", "file:///c:/x", "https://a.b/ --x"):
        try:
            auto.read_link(text)
            raise AssertionError(f"{text!r} is not a video link")
        except auto.AutoError:
            pass

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cfg = _auto_cfg(tmp, max_age_days=0, videos_per_run=0)
        info = {"file": str(root / "src.mp4"), "channel": "c", "fetched_at": "2000-01-01T00:00:00+00:00"}
        metas = {"title": "T", "duration": 900}
        with patch.object(state, "STATE_FILE", root / "state.json"), \
                patch.object(fetch, "_dump_metadata", return_value=metas), \
                patch.object(fetch, "fetch", side_effect=[fetch.FetchError("private video"), info]) as got, \
                patch.object(clip, "clip_video", return_value=[{"file": str(root / "c.mp4")}]) as clipped:
            auto.add_link(cfg, watch)
            failed = auto.run(cfg, links_only=True)
            assert failed["made"] == 0 and "private video" in failed["problems"][0], failed
            # Kept, so the next run tries again - and only until it worked.
            assert auto.run(cfg)["made"] == 1
            auto.add_link(cfg, "https://youtu.be/abcdefghijk")
            assert auto.run(cfg)["made"] == 0 and got.call_count == 2 and clipped.call_count == 1
            # A video sent from the app needs no download.
            (auto.uploads_dir(cfg) / "1a2b-My game.mp4").write_bytes(b"x")
            auto.add_file(cfg, "1a2b-My game.mp4")
            assert auto.run(cfg, links_only=True)["made"] == 1 and got.call_count == 2
            assert auto.Memory(cfg).videos["upload:1a2b-My game.mp4"]["title"] == "My game"
            for bad in ("../account.json", "missing.mp4"):
                try:
                    auto.add_file(cfg, bad)
                    raise AssertionError(bad)
                except auto.AutoError:
                    pass
            # The limit is covered by clips that still wait: the link is kept.
            memory = auto.Memory(cfg)
            memory.add_clips(["x.mp4"] * 6)
            memory.save()
            auto.add_link(cfg, "https://youtu.be/bbbbbbbbbbb")
            full = auto.run(cfg, links_only=True)
        assert full["made"] == 0 and "wait" in full["problems"][0], full
        assert auto.Memory(cfg).videos["bbbbbbbbbbb"]["status"] == "new"
    return "a pasted link is clipped once, retried after a failure, and never lost"


def check_vidiq():
    from unittest.mock import patch

    from . import vidiq

    calls: list = []
    schema = {"properties": {"keyword": {}, "mode": {}, "title": {}, "description": {}}}
    tools = [{"name": n, "inputSchema": schema} for n in (vidiq.KEYWORDS, vidiq.TITLES)]
    answers = {
        vidiq.KEYWORDS: {"keyword": "gta 6", "overallScore": 50,
                         "relatedKeywords": [{"keyword": "GTA 6 Police", "overallScore": 80}]},
        vidiq.TITLES: {"titles": [{"title": "I Won $1,000,000", "score": 99},
                                  {"title": "The Police <Never> Saw It", "score": 70},
                                  {"title": "Police Chase", "score": 40}]},
    }

    class Reply:
        ok, status_code = True, 200

        def __init__(self, body, stream=False):
            text = json.dumps(body)
            # Titles come as an event stream, the rest as plain JSON: both are allowed.
            self.headers = {"Content-Type": "text/event-stream" if stream else "application/json"}
            self.content = (f"event: message\r\ndata: {text}\r\n\r\n" if stream else text).encode()

    def post(self, url, json=None, timeout=None, allow_redirects=True):
        assert url == vidiq.ENDPOINT and self.headers["Authorization"] == "Bearer test-key-123", url
        method, name = json["method"], (json.get("params") or {}).get("name")
        if method.startswith("notifications/"):
            return Reply({})
        result = {"initialize": {"protocolVersion": "2025-06-18"}, "tools/list": {"tools": tools}}.get(method)
        if method == "tools/call":
            calls.append(name)
            if refuse:
                refused = Reply({})
                refused.ok, refused.status_code = False, 401
                return refused
            result = {"content": [{"type": "text", "text": dumps(answers[name])}]}
        return Reply({"jsonrpc": "2.0", "id": json["id"], "result": result}, name == vidiq.TITLES)

    dumps, refuse = json.dumps, []
    draft = {"title": "Draft", "description": "Draft text. #Shorts", "tags": ["a"], "keyword": "gta 6"}
    final = {"true_titles": [2, 3], "description": "A chase. #x", "hashtags": ["#GTA6", "gta 6", "shorts"],
             "tags": ["GTA 6 Police", "gta 6 police", "chase"]}
    words = [{"word": "police", "start": 0.0, "end": 1.0}]
    cfg = _Cfg({})
    build = lambda: clip.build_meta(Path("v.mp4"), 1, words, cfg, 30.0, credit="@c")  # noqa: E731
    with patch.dict(os.environ, {vidiq.KEY_NAME: "test-key-123"}), \
            patch.object(vidiq, "_off", ""), \
            patch.object(vidiq.requests.Session, "post", post), \
            patch.object(llm, "available", return_value=True), \
            patch.object(llm, "chat_json", side_effect=lambda p, c, max_tokens=0: final if "true_titles" in p else draft):
        meta = build()
        # The best score is not true for the clip, so the best true one wins.
        assert meta["title"] == "The Police Never Saw It", meta
        assert meta["seo"]["title_score"] == 70 and meta["tags"] == ["gta 6 police", "chase"], meta
        assert meta["description"].startswith("A chase.") and "#GTA6" in meta["description"], meta
        assert "#Shorts" in meta["description"] and "Clip from @c" in meta["description"], meta
        refuse.append(1)
        calls.clear()
        for _ in range(2):
            assert build()["title"] == "Draft"
        assert len(calls) == 1, "a refused key must not be tried again for every clip"
    with patch.dict(os.environ, {vidiq.KEY_NAME: ""}):
        assert vidiq.improve(draft, "x", "y", cfg) == {}
    with tempfile.TemporaryDirectory() as tmp:
        env = Path(tmp) / ".env"
        env.write_text("A=1\nVIDIQ_API_KEY=old\n", encoding="utf-8")
        refuse.clear()
        with patch.dict(os.environ, {}), patch.object(vidiq.requests.Session, "post", post):
            vidiq.connect("test-key-123", env)
        assert env.read_text(encoding="utf-8") == "A=1\nVIDIQ_API_KEY=test-key-123\n"
    return "the best true vidIQ title is used; without vidIQ the draft stays"


def check_chat_moments():
    spikes = [(50.0, 0.2), (100.0, 1.0)]
    series = [(float(t), -30.0) for t in range(0, 201)]
    moments = clip.chat_moments(
        spikes, series, 200.0, 1, 20.0, 60.0, transcript=None
    )
    assert moments, "expected a chat-centred moment"
    moment = moments[0]
    assert moment["start"] == 85.0 and moment["end"] == 115.0, moment
    assert moment["chat"] == 1.0 and moment["llm"] == 0.55, moment
    return "the strongest chat peak becomes a 30s candidate window"


def check_fetch_chat_args():
    from . import fetch

    args = fetch.build_chat_args(
        "https://youtu.be/abc", "C:/tmp/base.%(ext)s", "chrome"
    )
    assert "--skip-download" in args and "--write-subs" in args, args
    assert args[args.index("--sub-langs") + 1] == "live_chat", args
    assert args[args.index("--cookies-from-browser") + 1] == "chrome", args
    assert args[-1] == "https://youtu.be/abc", args
    return "fetch asks yt-dlp for the live_chat subtitle replay only"


def check_moment_chat_stub():
    assert clip.chat_spikes(Path("vod.mp4"), 300.0) == []
    assert clip.spike_score(0.0, 30.0, None) is None
    assert clip.spike_score(0.0, 30.0, []) is None
    spikes = [(10.0, 1.0), (20.0, 0.0)]
    assert clip.spike_score(0.0, 30.0, spikes) == 0.5
    assert clip.spike_score(40.0, 50.0, spikes) == 0.0
    # No chat: the weights renormalise over LLM + loudness (0.55 / 0.30).
    assert clip.combined_score(1.0, 0.0) == round(clip.LLM_WEIGHT / (clip.LLM_WEIGHT + clip.LOUDNESS_WEIGHT), 4)
    assert clip.combined_score(0.0, 1.0) == round(clip.LOUDNESS_WEIGHT / (clip.LLM_WEIGHT + clip.LOUDNESS_WEIGHT), 4)
    # With chat the three weights already add up to one.
    assert clip.combined_score(1.0, 1.0, 1.0) == 1.0
    assert clip.combined_score(0.0, 0.0, 1.0) == clip.CHAT_WEIGHT
    assert clip.combined_score(0.0, 0.0, 0.0) == 0.0
    assert 0.0 <= clip.combined_score(0.7, 0.2, 0.9) <= 1.0
    return "chat stub returns []; combined_score already accepts a chat signal and renormalises"


def check_transcript_windows():
    words = _fake_words(120.0)
    lines = clip.transcript_lines(words)
    assert lines[0].startswith("[0:00:00] word1"), lines[0]
    assert all(line.startswith("[") and "]" in line for line in lines), lines[:2]
    windows = clip.transcript_windows(words, window_words=60, max_windows=50)
    assert len(windows) > 1, windows
    assert all(len(window.split()) <= 120 for window in windows), [len(w.split()) for w in windows]
    # Every line lands in exactly one window: nothing dropped, nothing duplicated.
    assert sum(len(window.splitlines()) for window in windows) == len(lines)
    capped = clip.transcript_windows(words, window_words=60, max_windows=1)
    assert len(capped) == 1, capped
    return "timestamped lines split into context-sized windows; max_windows caps the work"


def check_transcript_cache():
    words = _fake_words(30.0)
    cfg = _Cfg({"transcribe": {"language": "auto"}, "captions": {"script": "roman"}})
    with tempfile.TemporaryDirectory() as tmp:
        cache_dir = Path(tmp)
        source = cache_dir / "vod.mp4"
        source.write_bytes(b"not really a video")
        path = clip.transcript_cache_path(source, cache_dir, cfg)
        assert not path.exists()
        clip.save_transcript(path, source, 30.0, words)
        assert clip.load_transcript(path) == words
        # A different file must not reuse the same cache entry.
        other = cache_dir / "other.mp4"
        other.write_bytes(b"different bytes")
        assert clip.transcript_cache_path(other, cache_dir, cfg) != path
        # Whisper settings are part of the key, so an old English-style
        # transcript cannot be reused after changing language/prompt/script.
        hi = _Cfg({"transcribe": {"language": "hi"}, "captions": {"script": "roman"}})
        original = _Cfg({"captions": {"script": "original"}})
        prompted = _Cfg(
            {"transcribe": {"language": "auto", "initial_prompt": "a different prompt"}}
        )
        medium = _Cfg({"transcribe": {"clip_model": "medium"}, "captions": {"script": "roman"}})
        keys = {
            clip.transcript_cache_path(source, cache_dir, variant)
            for variant in (cfg, hi, original, prompted, medium)
        }
        assert len(keys) == 5, keys
        assert clip.transcript_cache_path(source, cache_dir, cfg) == path
        # Both model names are in the key: the full-pass model and the caption model.
        saved_model = clip.WHISPER_MODEL
        clip.WHISPER_MODEL = "medium"
        try:
            full_model_changed = clip.transcript_cache_path(source, cache_dir, cfg)
        finally:
            clip.WHISPER_MODEL = saved_model
        assert full_model_changed != path
        # A stale format or junk is ignored rather than trusted.
        path.write_text(json.dumps({"version": 999, "words": words}), encoding="utf-8")
        assert clip.load_transcript(path) is None
        path.write_text("{not json", encoding="utf-8")
        assert clip.load_transcript(path) is None
        # With a cache hit, transcribe_full never extracts audio or runs whisper.
        clip.save_transcript(path, source, 30.0, words)
        calls: list[str] = []
        saved_extract = clip._extract_audio

        def fail_extract(*args, **kwargs):
            calls.append("extract")
            raise AssertionError("the cache was not used")

        clip._extract_audio = fail_extract
        try:
            again = clip.transcribe_full(source, cache_dir, 30.0, cfg)
        finally:
            clip._extract_audio = saved_extract
        assert again == words, again
        assert not calls, calls
    return "cache keys by file and by language/initial_prompt/script; a hit skips ffmpeg + whisper"


def check_transcribe_settings():
    from . import captions

    language, prompt, script = clip.transcribe_settings(_Cfg({}))
    assert language is None, language  # "auto" means let Whisper detect it
    assert prompt == clip.DEFAULT_INITIAL_PROMPT, prompt
    assert "Hinglish" in prompt, prompt
    assert script == "roman", script

    for code in ("hi", "ur", "en"):
        lang, _, _ = clip.transcribe_settings(_Cfg({"transcribe": {"language": code}}))
        assert lang == code, (code, lang)
    assert clip.transcribe_settings(_Cfg({"transcribe": {"language": "HI"}}))[0] == "hi"

    try:
        clip.transcribe_settings(_Cfg({"transcribe": {"language": "fr"}}))
        raise AssertionError("expected an unknown language to be refused")
    except ValueError as exc:
        assert "auto" in str(exc) and "hi" in str(exc), exc
    try:
        clip.transcribe_settings(_Cfg({"captions": {"script": "latin"}}))
        raise AssertionError("expected an unknown script to be refused")
    except ValueError as exc:
        assert "roman" in str(exc) and "original" in str(exc), exc

    # The old boolean still means enabled, and the script still defaults to roman.
    assert captions.enabled(_Cfg({"captions": True})) is True
    assert captions.enabled(_Cfg({"captions": False})) is False
    assert captions.enabled(_Cfg({"captions": {"enabled": False}})) is False
    assert clip.transcribe_settings(_Cfg({"captions": True}))[2] == "roman"
    assert clip.transcribe_settings(_Cfg({"captions": {"script": "ORIGINAL"}}))[2] == "original"
    return "language auto/hi/ur/en and script roman/original validate; defaults are safe"


def check_translit():
    from . import translit

    cases = {
        "नमस्ते": "namaste",
        "क्या": "kya",
        "है": "hai",
        "भाई": "bhai",
        "नहीं": "nahin",
        "बात।": "baat.",
        "کیا": "kya",
        "ہے": "hai",
        "نہیں": "nahi",
        "میں": "main",
    }
    for source, expected in cases.items():
        assert translit.to_roman(source) == expected, (source, translit.to_roman(source))
    assert translit.to_roman("stream ka schedule kya hai?") == "stream ka schedule kya hai?"
    assert translit.apply_script("नमस्ते", "original") == "नमस्ते"
    assert translit.apply_script("नमस्ते", "roman") == "namaste"
    assert translit.apply_script("schedule", "roman") == "schedule"
    assert translit.script_of("नमस्ते") == "devanagari"
    assert translit.script_of("کیا") == "arabic"
    assert translit.script_of("schedule") == "latin"
    # Romanising twice is a no-op (the render path applies it defensively).
    assert translit.to_roman(translit.to_roman("नमस्ते दोस्तों")) == "namaste doston"
    return "Devanagari and Urdu become Roman; Latin text and punctuation are untouched"


def check_transcribe_mocked_whisper():
    from . import clip

    class Word:
        def __init__(self, word, start, end):
            self.word, self.start, self.end = word, start, end

    class Segment:
        def __init__(self, words):
            self.words = words

    class FakeModel:
        def __init__(self):
            self.calls = []

        def transcribe(self, audio, **kwargs):
            self.calls.append(kwargs)
            return [Segment([Word("नमस्ते", 0.0, 0.5), Word("दोस्तों", 0.5, 1.0)])], None

    model = FakeModel()
    loaded = []

    def fake_whisper(local_files_only=False, model_name=None):
        loaded.append(model_name)
        return model

    saved_whisper, saved_read = clip._whisper, clip._read_wav
    clip._whisper = fake_whisper
    clip._read_wav = lambda media: None
    try:
        roman = clip.transcribe(
            Path("x.wav"),
            cfg=_Cfg({"transcribe": {"language": "hi"}, "captions": {"script": "roman"}}),
        )
        auto = clip.transcribe(Path("x.wav"), cfg=_Cfg({}))
        original = clip.transcribe(
            Path("x.wav"),
            cfg=_Cfg({"transcribe": {"language": "ur"}, "captions": {"script": "original"}}),
        )
        clip_words = clip.transcribe(
            Path("x.wav"),
            cfg=_Cfg({"transcribe": {"clip_model": "small"}}),
            clip_pass=True,
        )
        medium_words = clip.transcribe(
            Path("x.wav"),
            cfg=_Cfg({"transcribe": {"clip_model": "medium"}}),
            clip_pass=True,
        )
        full_with_clip_cfg = clip.transcribe(
            Path("x.wav"), cfg=_Cfg({"transcribe": {"clip_model": "medium"}})
        )
    finally:
        clip._whisper, clip._read_wav = saved_whisper, saved_read

    assert [w["word"] for w in roman] == ["namaste", "doston"], roman
    assert [w["word"] for w in auto] == ["namaste", "doston"], auto
    assert [w["word"] for w in original] == ["नमस्ते", "दोस्तों"], original
    assert [w["word"] for w in clip_words] == ["namaste", "doston"], clip_words
    assert [w["word"] for w in medium_words] == ["namaste", "doston"], medium_words
    assert [w["word"] for w in full_with_clip_cfg] == ["namaste", "doston"], full_with_clip_cfg

    # Full pass keeps the base model; the caption pass uses clip_model.
    assert loaded == [
        clip.WHISPER_MODEL,
        clip.WHISPER_MODEL,
        clip.WHISPER_MODEL,
        "small",
        "medium",
        clip.WHISPER_MODEL,
    ], loaded

    first, second, third, clip_call, medium_call, full_call = model.calls
    assert first["task"] == "transcribe", first
    assert all("translate" not in str(value).lower() for value in first.values()), first
    assert first["language"] == "hi", first
    assert first["initial_prompt"] and "Hinglish" in first["initial_prompt"], first
    assert first["beam_size"] == 1 and first["condition_on_previous_text"] is True, first
    assert second["language"] is None, second  # config default "auto"
    assert third["language"] == "ur", third
    assert third["task"] == "transcribe", third
    assert third["initial_prompt"], third

    # The per-clip caption pass: the better model and settings.
    for call in (clip_call, medium_call):
        assert call["task"] == "transcribe", call
        assert call["beam_size"] == 5, call
        assert call["vad_filter"] is True, call
        assert call["condition_on_previous_text"] is False, call
    assert full_call["beam_size"] == 1, full_call
    assert full_call["condition_on_previous_text"] is True, full_call

    try:
        clip.clip_model(_Cfg({"transcribe": {"clip_model": "large"}}))
        raise AssertionError("expected an unknown clip model to be refused")
    except ValueError as exc:
        assert "base" in str(exc) and "medium" in str(exc), exc
    return "full pass keeps base/beam 1; caption pass uses clip_model with beam 5 and no context"


def check_clip_prompt_language():
    from . import clip, llm

    prompts = []
    replies = [
        {"hook": "bhai stream ka schedule kya"},
        {
            "title": "Bhai stream ka schedule",
            "description": "Ye scene dekho.\n\n#a #b #c\n\n#Shorts",
            "tags": ["stream"],
        },
    ]
    saved_available, saved_json = llm.available, llm.chat_json
    llm.available = lambda cfg: True

    def chat_json(prompt, cfg, max_tokens=8000):
        prompts.append(prompt)
        return replies[len(prompts) - 1]

    llm.chat_json = chat_json
    cfg = _Cfg(
        {
            "hook": {"enabled": True},
            "llm": {"provider": "gemini", "model": "x"},
            "captions": {"script": "roman"},
        }
    )
    words = [
        {"word": w, "start": i * 0.4, "end": i * 0.4 + 0.3}
        for i, w in enumerate("bhai stream ka schedule kya hai".split())
    ]
    try:
        hook = clip.build_hook(words, cfg)
        meta = clip.build_meta(Path("vod.mp4"), 1, words, cfg, 30.0)
    finally:
        llm.available, llm.chat_json = saved_available, saved_json

    # The model's own language survives; nothing is rewritten into English.
    assert hook == "bhai stream ka schedule kya", hook
    assert meta["title"] == "Bhai stream ka schedule", meta["title"]
    assert "Ye scene dekho" in meta["description"], meta["description"]

    assert len(prompts) == 2, prompts
    for prompt in prompts:
        lowered = prompt.lower()
        assert "never translate to english" in lowered, prompt
        assert "language and style" in lowered, prompt
        assert "do not" in lowered and ("invent" in lowered or "claim" in lowered), prompt
    moment = clip.MOMENT_PROMPT.lower()
    assert "never translate to english" in moment, clip.MOMENT_PROMPT
    assert "same language and style" in moment, clip.MOMENT_PROMPT
    return "moments/hook/title/description prompts forbid translation and invented claims"


def check_caption_script_font():
    from . import captions

    def cfg(script):
        return _Cfg(
            {
                "video": {"width": 1080, "height": 1920},
                "words_per_caption": 4,
                "caption": {
                    "font": "Arial Black",
                    "font_devanagari": "Nirmala UI",
                    "font_arabic": "Urdu Typesetting",
                    "size": 88,
                },
                "captions": {"script": script},
            }
        )

    with tempfile.TemporaryDirectory() as tmp:
        dev = Path(tmp) / "dev.ass"
        captions.build_ass(
            [{"word": "नमस्ते", "start": 0.0, "end": 0.4}], dev, cfg("original")
        )
        dev_text = dev.read_text(encoding="utf-8")
        roman = Path(tmp) / "roman.ass"
        captions.build_ass(
            [{"word": "नमस्ते", "start": 0.0, "end": 0.4}], roman, cfg("roman")
        )
        roman_text = roman.read_text(encoding="utf-8")
        urdu = Path(tmp) / "urdu.ass"
        captions.build_ass(
            [{"word": "کیا", "start": 0.0, "end": 0.4}], urdu, cfg("original")
        )
        urdu_text = urdu.read_text(encoding="utf-8")

    assert "Style: Cap,Nirmala UI," in dev_text, dev_text
    assert "नमस्ते" in dev_text, dev_text
    assert "Style: Cap,Arial Black," in roman_text, roman_text
    assert "namaste" in roman_text and "नमस्ते" not in roman_text, roman_text
    assert "Style: Cap,Urdu Typesetting," in urdu_text, urdu_text
    return "original keeps its script with a capable font; roman converts back to Arial Black"


def check_caption_fill_gaps():
    from . import captions

    words = [
        {"word": "one", "start": 0.0, "end": 0.4},
        {"word": "two", "start": 0.5, "end": 0.9},
        # 0.9s gap: a new caption line, but under 1.2s, so the old line holds.
        {"word": "three", "start": 1.8, "end": 2.2},
        {"word": "four", "start": 2.3, "end": 2.7},
        # 2.0s gap: too long to hold the previous line.
        {"word": "five", "start": 4.7, "end": 5.1},
    ]

    def cfg(fill):
        return _Cfg(
            {
                "video": {"width": 1080, "height": 1920},
                "words_per_caption": 2,
                "captions": {"fill_gaps": fill},
            }
        )

    def ends(text):
        return [
            line.split(",")[2]
            for line in text.splitlines()
            if line.startswith("Dialogue: 0,")
        ]

    with tempfile.TemporaryDirectory() as tmp:
        on = Path(tmp) / "on.ass"
        captions.build_ass(words, on, cfg(True))
        on_ends = ends(on.read_text(encoding="utf-8"))
        off = Path(tmp) / "off.ass"
        captions.build_ass(words, off, cfg(False))
        off_ends = ends(off.read_text(encoding="utf-8"))

    assert on_ends[0] == "0:00:01.80", on_ends  # held until the next word starts
    assert off_ends[0] == "0:00:01.08", off_ends  # previous behaviour: end + 0.18
    assert on_ends[1] == "0:00:02.88", on_ends  # 2.0s gap is not filled
    assert off_ends[1] == "0:00:02.88", off_ends
    return "pauses under 1.2s hold the previous caption; longer pauses do not"


def check_caption_coverage():
    from . import captions

    words = [
        {"word": "a", "start": 0.0, "end": 1.0},
        {"word": "b", "start": 1.0, "end": 2.0},
    ]
    cfg = _Cfg(
        {
            "video": {"width": 1080, "height": 1920},
            "words_per_caption": 4,
            "captions": {"fill_gaps": True},
        }
    )
    with tempfile.TemporaryDirectory() as tmp:
        full = Path(tmp) / "full.ass"
        captions.build_ass(words, full, cfg)
        assert abs(captions.caption_coverage(full, words) - 100.0) < 0.01

        half = Path(tmp) / "half.ass"
        half.write_text(
            "\n".join(
                [
                    "[Script Info]",
                    "ScriptType: v4.00+",
                    "[Events]",
                    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
                    "Dialogue: 0,0:00:00.00,0:00:01.00,Cap,,0,0,0,,a",
                ]
            ),
            encoding="utf-8",
        )
        assert abs(captions.caption_coverage(half, words) - 50.0) < 0.01

        assert captions.caption_coverage(None, []) == 100.0
        assert captions.caption_coverage(Path(tmp) / "missing.ass", words) == 0.0
    return "coverage is the overlap of captions with speech; missing captions are reported"


def check_game_filter():
    import contextlib
    import io

    from . import clip

    source = Path("source.mp4")
    moments = [
        {"start": 0.0, "length": 20.0, "end": 20.0},
        {"start": 100.0, "length": 20.0, "end": 120.0},
        {"start": 200.0, "length": 20.0, "end": 220.0},
    ]
    cfg = _Cfg({"moments": {"require_game": True}, "llm": {"provider": "gemini", "model": "x"}})

    frames = []
    calls = []

    def fake_ffmpeg(args):
        calls.append(list(args))
        out = Path(args[-1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"jpg")
        frames.append(out)

    # moment 1: 3/3 game; moment 2: 1/3; moment 3: 2/3.
    votes = iter([True, True, True, False, False, True, True, True, False])

    def fake_json(prompt, cfg, max_tokens=8000, images=None):
        assert "game" in prompt.lower(), prompt
        assert images and Path(images[0]).exists(), images
        return {"game": next(votes)}

    saved_ffmpeg = clip.ffmpeg
    saved_available, saved_json = clip.llm.available, clip.llm.chat_json
    clip.ffmpeg = fake_ffmpeg
    clip.llm.available = lambda cfg: True
    clip.llm.chat_json = fake_json
    text = io.StringIO()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stdout(text), contextlib.redirect_stderr(text):
                kept = clip.filter_game_moments(moments, source, cfg, Path(tmp))
            first_calls = list(calls)
            # require_game false: the check is skipped entirely.
            calls.clear()
            off = _Cfg({"moments": {"require_game": False}})
            assert clip.filter_game_moments(moments, source, off, Path(tmp)) is moments
            assert not calls, calls
    finally:
        clip.ffmpeg = saved_ffmpeg
        clip.llm.available, clip.llm.chat_json = saved_available, saved_json

    assert [m["start"] for m in kept] == [0.0, 200.0], kept
    assert len(first_calls) == 9, len(first_calls)  # 3 frames per moment
    for call in first_calls:
        assert "scale=512:-2" in " ".join(call), call
    logged = text.getvalue()
    assert logged.count("kept") == 2, logged
    assert logged.count("dropped") == 1, logged
    assert "game footage 3/3" in logged, logged
    assert "game footage 1/3" in logged, logged

    # No LLM: do not block, keep everything, warn.
    saved_available = clip.llm.available
    clip.llm.available = lambda cfg: False
    text = io.StringIO()
    try:
        with contextlib.redirect_stdout(text), contextlib.redirect_stderr(text):
            assert clip.filter_game_moments(moments, source, cfg, Path(".")) == moments
    finally:
        clip.llm.available = saved_available
    assert "game check skipped" in text.getvalue(), text.getvalue()
    return "3 frames at 20/50/80%, majority vote drops non-game moments, no model never blocks"


def check_clip_hook_flag():
    import contextlib
    import io

    import run as runmod

    from . import clip

    captured = []
    saved = clip.clip_video
    clip.clip_video = lambda *args, **kwargs: captured.append(kwargs) or [{"file": "x.mp4"}]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text("{}", encoding="utf-8")
            source = Path(tmp) / "x.mp4"
            source.write_bytes(b"x")
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                forced = runmod.main(
                    [
                        "--config", str(cfg_path), "clip",
                        "--file", str(source), "--channel", "stream-test",
                        "--hook", "forced hook here",
                    ]
                )
                defaulted = runmod.main(
                    [
                        "--config", str(cfg_path), "clip",
                        "--file", str(source), "--channel", "stream-test",
                    ]
                )
    finally:
        clip.clip_video = saved

    assert forced == 0 and defaulted == 0, (forced, defaulted)
    assert captured[0]["forced_hook"] == "forced hook here", captured[0]
    assert captured[1]["forced_hook"] == "", captured[1]
    return "clip --hook is passed through as forced_hook and defaults to empty"


def check_clip_relative_paths():
    import contextlib
    import io
    import os

    import run as runmod

    from . import clip

    captured = []
    saved = clip.clip_video
    clip.clip_video = lambda *args, **kwargs: captured.append((args, kwargs)) or [
        {"file": "x.mp4"}
    ]
    cwd = os.getcwd()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            expected_file = root / "input.mp4"
            expected_bottom = root / "bottom.mp4"
            expected_file.write_bytes(b"x")
            expected_bottom.write_bytes(b"x")
            (root / "config.json").write_text("{}", encoding="utf-8")
            os.chdir(root)
            try:
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    code = runmod.main(
                        [
                            "--config", "config.json", "clip",
                            "--file", "input.mp4", "--channel", "stream-test",
                            "--bottom", "bottom.mp4", "--layout", "split",
                        ]
                    )
            finally:
                os.chdir(cwd)
    finally:
        os.chdir(cwd)
        clip.clip_video = saved

    assert code == 0, code
    args, kwargs = captured[0]
    assert Path(args[0]) == expected_file, args[0]
    assert Path(kwargs["bottom"]) == expected_bottom, kwargs["bottom"]
    assert Path(args[0]).is_absolute(), args[0]
    assert Path(kwargs["bottom"]).is_absolute(), kwargs["bottom"]
    return "relative --file and --bottom are absolute before clip_video runs"


def check_look_template_save_list_show():
    import contextlib
    import io

    import run as runmod

    from . import templates

    data = {
        "layout": {"style": "card", "split_ratio": 0.40},
        "split_ratio": 0.50,
        "captions": {"enabled": True, "position": "bottom", "script": "roman"},
        "hook": {"enabled": False},
        "watermark": {"enabled": True, "text": "RRK"},
        "bottom": "",
        "sfx": {"enabled": True},
        "music_volume": 0.25,
    }
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        cfg = _Cfg(data, root=tmp)
        path = templates.save(cfg, "my-look", folder=folder)
        assert path.name == "my-look.json", path
        assert path.exists(), path

        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["name"] == "my-look", saved
        assert saved["layout"] == {"style": "card", "split_ratio": 0.40}, saved["layout"]
        assert saved["captions"]["position"] == "bottom", saved
        assert saved["hook"] == {"enabled": False}, saved
        assert saved["sfx"] == {"enabled": True}, saved
        assert saved["music_volume"] == 0.25, saved
        # Only look settings are stored.
        assert "voice" not in saved and "allowed_sources" not in saved, saved

        assert templates.list_names(folder) == ["my-look"], templates.list_names(folder)
        look = templates.load_look("my-look", folder=folder)
        assert look["layout"]["style"] == "card", look

        # The CLI actions read and write the real templates/ folder; point it
        # at the temp dir so the checks stay offline and repeatable.
        saved_dir = templates.look_dir
        templates.look_dir = lambda: folder
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                code = runmod.cmd_template(cfg, type("A", (), {"action": "list", "name": ""})())
            assert code == 0, code
            assert "my-look" in out.getvalue(), out.getvalue()

            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                code = runmod.cmd_template(
                    cfg, type("A", (), {"action": "show", "name": "my-look"})()
                )
            assert code == 0, code
            assert json.loads(out.getvalue())["music_volume"] == 0.25, out.getvalue()
        finally:
            templates.look_dir = saved_dir
    return "template save/list/show writes and reads only the look settings"


def check_look_template_clip_one_run():
    import contextlib
    import io

    import run as runmod

    from . import clip, templates

    data = {
        "layout": {"style": "plain", "split_ratio": 0.35},
        "split_ratio": 0.45,
        "captions": {"enabled": True, "position": "seam", "script": "roman"},
        "hook": {"enabled": True},
        "watermark": {"enabled": False},
        "sfx": {"enabled": False},
        "music_volume": 0.1,
    }
    captured = []

    def fake_clip(source, cfg, **kwargs):
        captured.append(
            (
                str(cfg("layout.style", "")),
                cfg("hook.enabled", None),
                cfg("captions.position", ""),
                cfg("music_volume", None),
            )
        )
        return [{"file": "out.mp4"}]

    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        cfg = _Cfg(data, root=tmp)
        # The saved look deliberately differs from config: that is what proves
        # the template is applied instead of the file.
        (folder / "quiet.json").write_text(
            json.dumps(
                {
                    "name": "quiet",
                    "layout": {"style": "card"},
                    "hook": {"enabled": False},
                    "captions": {"enabled": False, "position": "bottom"},
                    "music_volume": 0.0,
                }
            ),
            encoding="utf-8",
        )

        saved_dir, saved_clip = templates.look_dir, clip.clip_video
        templates.look_dir = lambda: folder
        clip.clip_video = fake_clip
        args = type(
            "A",
            (),
            {
                "file": str(Path(tmp) / "in.mp4"),
                "channel": "",
                "count": 0,
                "min_len": 20.0,
                "max_len": 60.0,
                "layout": "auto",
                "facecam": "",
                "split_ratio": None,
                "bottom": "",
                "captions": "auto",
                "keep_work": False,
                "hook": "",
                "style": None,
                "no_game_check": False,
                "lut": "",
                "template": "quiet",
            },
        )()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                code = runmod.cmd_clip(cfg, args)
        finally:
            templates.look_dir, clip.clip_video = saved_dir, saved_clip

        assert code == 0, code
        assert captured == [("card", False, "bottom", 0.0)], captured
        # config.json itself is untouched: the original cfg still sees its own values.
        assert cfg("hook.enabled") is True, cfg("hook.enabled")
        assert cfg("layout.style") == "plain", cfg("layout.style")
        assert cfg("music_volume") == 0.1, cfg("music_volume")
    return "clip --template applies the saved look for that run; config is unchanged"


def check_look_template_ignores_other_keys():
    import contextlib
    import io

    from . import templates

    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "mixed.json").write_text(
            json.dumps(
                {
                    "name": "mixed",
                    "layout": {"style": "card"},
                    "hook": {"enabled": True},
                    "voice": "en-US-AndrewMultilingualNeural",
                    "allowed_sources": {"someone": {}},
                    "llm": {"model": "x"},
                }
            ),
            encoding="utf-8",
        )
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            look = templates.load_look("mixed", folder=folder)
        assert set(look) == {"layout", "hook"}, look
        text = err.getvalue()
        for key in ("voice", "allowed_sources", "llm"):
            assert key in text, (key, text)
    return "unknown template keys are dropped with a warning"


def check_look_template_bad_names():
    from . import templates

    for bad in ("../evil", "a/b", "a\\b", "with space", "dot.name", "", "x" * 65):
        assert not templates.valid_name(bad), bad
        try:
            templates.load_look(bad, folder=Path("."))
            raise AssertionError(f"expected {bad!r} to be refused")
        except templates.LookError as exc:
            assert "name" in str(exc).lower(), (bad, exc)
    for good in ("card2", "my-look", "my_look", "A1", "x"):
        assert templates.valid_name(good), good

    with tempfile.TemporaryDirectory() as tmp:
        try:
            templates.save(_Cfg({}), "../escape", folder=Path(tmp))
            raise AssertionError("expected a traversal save to be refused")
        except templates.LookError as exc:
            assert "name" in str(exc).lower(), exc
        assert not (Path(tmp).parent / "escape.json").exists()
    return "names are letters/numbers/dash/underscore; path characters are refused"


def check_render_absolute_inputs():
    from . import clip

    calls = []

    def fake_ffmpeg(args, cwd=None):
        calls.append((list(args), cwd))
        Path(args[-1]).write_bytes(b"x")

    saved = clip.ffmpeg
    clip.ffmpeg = fake_ffmpeg
    try:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            work.mkdir()
            out = Path(tmp) / "out.mp4"
            clip.render_clip(
                source=Path("relative-input.mp4"),
                out=out,
                start=0.0,
                length=1.0,
                chain="[0:v]null[vout]",
                cwd=work,
                bottom=Path("relative-bottom.mp4"),
                has_audio=False,
            )
            assert out.exists(), out
    finally:
        clip.ffmpeg = saved

    assert len(calls) == 1, calls
    args, cwd = calls[0]
    inputs = [args[index + 1] for index, token in enumerate(args) if token == "-i"]
    assert len(inputs) == 2, inputs
    assert all(Path(path).is_absolute() for path in inputs), inputs
    assert Path(inputs[0]).name == "relative-input.mp4", inputs[0]
    assert Path(inputs[1]).name == "relative-bottom.mp4", inputs[1]
    assert Path(cwd).name == "work", cwd
    return "render_clip hands ffmpeg absolute input paths even for relative sources"


def check_lut_grading():
    import shutil

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        luts = root / "assets" / "openshot" / "luts" / "cinematic"
        luts.mkdir(parents=True)
        lut = luts / "bold.cube"
        lut.write_text("LUT_3D_SIZE 2\n", encoding="utf-8")
        cfg = _Cfg({"paths": {"assets": "assets"}}, root=root)

        assert clip.resolve_lut(cfg, "") is None
        assert clip.resolve_lut(cfg, "bold") == lut.resolve()
        assert clip.resolve_lut(cfg, "bold.cube") == lut.resolve()
        assert clip.resolve_lut(cfg, str(lut)) == lut.resolve()
        try:
            clip.resolve_lut(cfg, "missing")
            raise AssertionError("expected a missing LUT to be refused")
        except FileNotFoundError:
            pass

        work = root / "work"
        work.mkdir()
        rendered = []
        saved_ffmpeg = clip.ffmpeg

        def fake_ffmpeg(args, cwd=None):
            rendered.append((list(args), cwd))
            Path(args[-1]).write_bytes(b"x")

        clip.ffmpeg = fake_ffmpeg
        try:
            clip.render_clip(
                source=root / "source.mp4",
                out=root / "out.mp4",
                start=0,
                length=5,
                chain="scale=1:1,setsar=1[vout]",
                cwd=work,
                has_audio=False,
                lut=lut,
            )
        finally:
            clip.ffmpeg = saved_ffmpeg

        graph = rendered[0][0][rendered[0][0].index("-filter_complex") + 1]
        assert "lut3d=file=lut3d.cube" in graph, graph
        assert (work / "lut3d.cube").read_text(encoding="utf-8") == "LUT_3D_SIZE 2\n"
        shutil.rmtree(tmp, ignore_errors=True)
    return "LUT names resolve under assets/openshot/luts and render as lut3d"


def check_trim_clip():
    import shutil

    from . import trim

    with tempfile.TemporaryDirectory() as tmp:
        clip = Path(tmp) / "clip.mp4"
        clip.write_bytes(b"x")
        sidecar = clip.with_suffix(".json")
        sidecar.write_text(
            json.dumps({"title": "T", "start": 10.0, "duration": 30.0, "file": str(clip)}),
            encoding="utf-8",
        )

        calls = []
        saved_probe, saved_ffmpeg = trim.ffprobe_duration, trim.ffmpeg
        trim.ffprobe_duration = lambda path: 30.0

        def fake_ffmpeg(args, cwd=None):
            calls.append(list(args))
            Path(args[-1]).write_bytes(b"trimmed")

        trim.ffmpeg = fake_ffmpeg
        try:
            out = trim.trim_clip(clip, "5", "15")
        finally:
            trim.ffprobe_duration, trim.ffmpeg = saved_probe, saved_ffmpeg

        assert out.name == "clip-trimmed.mp4", out
        data = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
        assert data["duration"] == 10.0, data
        assert data["start"] == 15.0, data
        assert Path(data["trimmed_from"]).resolve() == clip.resolve(), data
        args = calls[0]
        assert args[args.index("-ss") + 1] == "5.000", args
        assert args[args.index("-t") + 1] == "10.000", args
        shutil.rmtree(tmp, ignore_errors=True)
    return "trim writes a new clip and shifts the sidecar start/duration"


def check_menu_preview_trim():
    import builtins
    import subprocess

    import menu

    clip = Path("clip1.mp4")
    calls = []
    previews = []

    def fake_run(args):
        calls.append(list(args))
        return subprocess.CompletedProcess(
            args, 0, json.dumps({"file": "clip1-trimmed.mp4", "duration": 5}), ""
        )

    saved = (
        menu.out_clips,
        menu.preview_file,
        menu.run_live,
        builtins.input,
    )
    menu.out_clips = lambda: [clip]
    menu.preview_file = lambda path: previews.append(str(path))
    menu.run_live = fake_run

    answers = iter(["1", "p"])
    builtins.input = lambda prompt="": next(answers)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            menu.action_preview_trim()
    finally:
        builtins.input = saved[3]

    assert previews == [str(clip)], previews

    calls.clear()
    previews.clear()
    answers = iter(["1", "t", "2", "8", "N"])
    builtins.input = lambda prompt="": next(answers)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            menu.action_preview_trim()
    finally:
        (
            menu.out_clips,
            menu.preview_file,
            menu.run_live,
            builtins.input,
        ) = saved

    assert calls == [["trim", "--file", str(clip), "--start", "2", "--end", "8"]], calls
    return "the menu can preview a clip and trim it with a start/end"


def check_rerender_id_lookup():
    import shutil

    from . import rerender

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        stems = ["20260101-120000-stream-clip1", "20260101-120001-stream-clip2"]
        for stem in stems:
            (out / f"{stem}.mp4").write_bytes(b"x")
            (out / f"{stem}.json").write_text("{}", encoding="utf-8")

        cfg = _Cfg({"paths": {"out": tmp}}, root=tmp)

        # Full stem, unique prefix, and a .mp4 suffix all resolve to the same clip.
        # The two stems differ at the seconds digit, so "20260101-120000" is unique
        # while "20260101-12000" is not.
        for given in (stems[0], "20260101-120000", "20260101-120000-stream-clip1.mp4", "clip1"):
            sidecar, video = rerender.find_clip(cfg, out, given)
            assert video.stem == stems[0], (given, video.stem)
            assert sidecar.stem == stems[0], (given, sidecar.stem)

        # "clip" matches both: ambiguous, and the message must list them.
        try:
            rerender.find_clip(cfg, out, "clip")
            raise AssertionError("expected ambiguity")
        except rerender.RerenderError as exc:
            text = str(exc)
            assert "ambiguous" in text, text
            for stem in stems:
                assert stem in text, (stem, text)

        # Nothing matches: say so and show what is available.
        try:
            rerender.find_clip(cfg, out, "nope")
            raise AssertionError("expected a miss")
        except rerender.RerenderError as exc:
            assert "no clip matches" in str(exc), exc

        # A video with no sidecar cannot be rerendered.
        (out / "orphan.mp4").write_bytes(b"x")
        try:
            rerender.find_clip(cfg, out, "orphan")
            raise AssertionError("expected a missing-sidecar error")
        except rerender.RerenderError as exc:
            assert "no sidecar" in str(exc), exc

        # `versioned_path` never returns a path that already exists.
        video = out / f"{stems[0]}.mp4"
        assert rerender.versioned_path(video).name == f"{stems[0]}-v2.mp4"
        (out / f"{stems[0]}-v2.mp4").write_bytes(b"x")
        assert rerender.versioned_path(video).name == f"{stems[0]}-v3.mp4"
        shutil.rmtree(tmp, ignore_errors=True)
    return "full stem, prefix and suffix resolve; ambiguous and missing ids list the matches"


def check_rerender_missing_fields():
    import shutil

    from . import rerender

    full = {
        "source": "C:/x.mp4",
        "start": 1.0,
        "duration": 30.0,
        "channel": "stream-test",
        "layout": "split",
        "facecam": "0:0:100:100",
        "split_ratio": 0.45,
        "hook": "a hook",
        "credit": "@stream-test",
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "clip.json"
        path.write_text(json.dumps(full), encoding="utf-8")
        assert rerender.load_sidecar(path) == full

        # An old sidecar (no rerender fields) is refused, and the message names each
        # missing field rather than failing later inside ffmpeg.
        old = {k: v for k, v in full.items() if k in ("file", "duration", "source", "start", "hook", "credit")}
        path.write_text(json.dumps(old), encoding="utf-8")
        try:
            rerender.load_sidecar(path)
            raise AssertionError("expected a missing-fields error")
        except rerender.RerenderError as exc:
            text = str(exc)
            assert "missing" in text, text
            for field in ("channel", "layout", "facecam", "split_ratio"):
                assert field in text, (field, text)
            assert "Run `run.py clip` again" in text, text

        # Broken JSON is a message, not a traceback.
        path.write_text("{not json", encoding="utf-8")
        try:
            rerender.load_sidecar(path)
            raise AssertionError("expected a read error")
        except rerender.RerenderError as exc:
            assert "could not read" in str(exc), exc
        shutil.rmtree(tmp, ignore_errors=True)
    return "old sidecars are refused by name; broken JSON is a message, not a traceback"


def check_rerender_style():
    import shutil

    from . import rerender

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        source = out / "source.mp4"
        source.write_bytes(b"x")
        stem = "20260101-120000-source-clip1"
        meta = {
            "source": str(source),
            "start": 0.0,
            "duration": 25.0,
            "channel": "stream-test",
            "layout": "split",
            "facecam": "0:0:100:100",
            "split_ratio": 0.45,
            "hook": "a hook",
            "credit": "@stream-test",
            "captions": True,
            "style": "card",
            "title": "T",
            "description": "D",
            "source_url": "https://youtube.com/@stream-test",
        }
        (out / f"{stem}.mp4").write_bytes(b"x")
        (out / f"{stem}.json").write_text(json.dumps(meta), encoding="utf-8")
        cfg = _Cfg(
            {
                "paths": {"out": tmp, "work": tmp},
                "allowed_sources": {"stream-test": {"credit": "@stream-test"}},
            },
            root=tmp,
        )

        saved_probe, saved_render = clip.probe, clip.render_clip
        rendered = []
        clip.probe = lambda path: {
            "width": 1280, "height": 720, "duration": 60.0, "has_audio": True
        }

        def fake_render(**kwargs):
            rendered.append(kwargs)
            Path(kwargs["out"]).write_bytes(b"x")

        clip.render_clip = fake_render
        try:
            new = rerender.rerender(cfg, stem, style="reel")
        finally:
            clip.probe, clip.render_clip = saved_probe, saved_render

        assert new["style"] == "reel" and new["layout"] == "crop", new
        assert "vstack" not in rendered[0]["chain"], rendered[0]["chain"]
        assert "crop=1080:1920" in rendered[0]["chain"], rendered[0]["chain"]
        shutil.rmtree(tmp, ignore_errors=True)
    return "rerender --style reel converts an existing clip to full-screen"


def _template_sidecar(tmp: str, stem: str = "20260101-120000-stream-clip1") -> dict:
    """A split clip whose sidecar differs from the saved template on purpose."""
    meta = {
        "file": str(Path(tmp) / f"{stem}.mp4"),
        "duration": 25.0,
        "source": str(Path(tmp) / "source.mp4"),
        "start": 0.0,
        "channel": "stream-test",
        "credit": "@stream-test",
        "layout": "split",
        "facecam": "0:0:320:240",
        "split_ratio": 0.45,
        "hook": "the sidecar hook",
        "captions": True,
        "style": "plain",
        "title": "T",
        "description": "D",
        "source_url": "https://youtube.com/@stream-test",
    }
    (Path(tmp) / f"{stem}.mp4").write_bytes(b"x")
    (Path(tmp) / "source.mp4").write_bytes(b"x")
    (Path(tmp) / f"{stem}.json").write_text(json.dumps(meta), encoding="utf-8")
    return meta


def check_rerender_template_applies():
    import shutil

    from . import clip, rerender, templates

    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "looks"
        folder.mkdir()
        _template_sidecar(tmp)
        cfg = _Cfg(
            {
                "paths": {"out": tmp, "work": tmp},
                "video": {"width": 1080, "height": 1920, "fps": 30},
                "allowed_sources": {"stream-test": {"credit": "@stream-test"}},
            },
            root=tmp,
        )
        (folder / "card-look.json").write_text(
            json.dumps(
                {
                    "name": "card-look",
                    "layout": {"style": "card", "split_ratio": 0.55},
                    "hook": {"enabled": False},
                    "captions": {"enabled": False},
                }
            ),
            encoding="utf-8",
        )

        saved = (templates.look_dir, clip.probe, clip.render_clip)
        rendered = []
        clip.probe = lambda path: {
            "width": 1280, "height": 720, "duration": 60.0, "has_audio": True
        }

        def fake_render(**kwargs):
            rendered.append(kwargs)
            Path(kwargs["out"]).write_bytes(b"x")

        clip.render_clip = fake_render
        templates.look_dir = lambda: folder
        try:
            new = rerender.rerender(cfg, "20260101-120000-stream-clip1", template="card-look")
        finally:
            templates.look_dir, clip.probe, clip.render_clip = saved

        # The template's look is what got rendered...
        assert new["style"] == "card", new
        assert new["split_ratio"] == 0.55, new
        assert new["captions"] is False, new
        assert new["hook"] == "", new
        assert "crop=1080:1248" not in rendered[0]["chain"], rendered[0]["chain"][:200]

        # ...but config.json and the original sidecar are untouched.
        assert cfg("video.width") == 1080, cfg("video.width")
        assert cfg("layout.style", None) is None, "config must not be edited by a template"
        original = json.loads(
            (Path(tmp) / "20260101-120000-stream-clip1.json").read_text(encoding="utf-8")
        )
        assert original["style"] == "plain", original
        assert original["split_ratio"] == 0.45, original
        shutil.rmtree(tmp, ignore_errors=True)
    return "rerender --template applies the saved look for that run; config is untouched"


def check_rerender_template_flags_win():
    import shutil

    from . import clip, rerender, templates

    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "looks"
        folder.mkdir()
        _template_sidecar(tmp)
        cfg = _Cfg(
            {
                "paths": {"out": tmp, "work": tmp},
                "video": {"width": 1080, "height": 1920, "fps": 30},
                "allowed_sources": {"stream-test": {"credit": "@stream-test"}},
            },
            root=tmp,
        )
        (folder / "card-look.json").write_text(
            json.dumps(
                {
                    "name": "card-look",
                    "layout": {"style": "card", "split_ratio": 0.55},
                    "hook": {"enabled": False},
                    "captions": {"enabled": False},
                }
            ),
            encoding="utf-8",
        )

        saved = (templates.look_dir, clip.probe, clip.render_clip)
        rendered = []
        clip.probe = lambda path: {
            "width": 1280, "height": 720, "duration": 60.0, "has_audio": True
        }

        def fake_render(**kwargs):
            rendered.append(kwargs)
            Path(kwargs["out"]).write_bytes(b"x")

        clip.render_clip = fake_render
        templates.look_dir = lambda: folder
        try:
            new = rerender.rerender(
                cfg,
                "20260101-120000-stream-clip1",
                template="card-look",
                style="reel",
                split_ratio=0.35,
                captions_on=True,
            )
        finally:
            templates.look_dir, clip.probe, clip.render_clip = saved

        # Every explicit flag beat the template.
        assert new["style"] == "reel", new
        assert new["layout"] == "crop", new
        assert new["split_ratio"] == 0.35, new
        assert new["captions"] is True, new
        shutil.rmtree(tmp, ignore_errors=True)
    return "explicit rerender flags win over the template"


def check_hook_box_inside_frame():
    from . import captions

    cfg = _Cfg(
        {
            "video": {"width": 1080, "height": 1920},
            "hook": {
                "y": 170, "size": 72, "pad_x": 38, "pad_y": 24,
                "max_width_ratio": 0.86, "max_bottom_ratio": 0.35,
            },
        }
    )
    frames = [(1080, 1920), (1080, 1280), (720, 1280), (240, 1920)]
    texts = [
        "WATCH THIS",
        "THIS IS WHY BANKS HATE HIM",
        "NOBODY TOLD ME THIS ABOUT MONEY",
        "A" * 60,
    ]
    for w, h in frames:
        for seam in (None, h * 0.35, h * 0.45, h * 0.55):
            for card_top in (None, 61.0, 78.0, 95.0, 17.0, 0.0):
                for text in texts:
                    box = captions.hook_box(w, h, seam, text, 72, cfg, card_top)
                    assert box["y"] >= captions.HOOK_EDGE_MARGIN, (w, h, seam, box)
                    assert box["y"] + box["h"] <= h, (w, h, seam, card_top, box)
                    assert box["x"] >= 0, (w, box)
                    assert box["x"] + box["w"] <= w, (w, h, box)

    # Card layout, default config: the blurred strip above the card is too thin
    # for a hook box, so it sits below the phone-UI floor at the card's top edge
    # instead of being pushed off the frame or onto the face.
    card = captions.hook_box(1080, 1920, 864.0, "THIS IS WHY BANKS HATE HIM", 72, cfg, 78.0)
    assert card["y"] >= captions.HOOK_MIN_TOP, card
    assert card["y"] >= 78, card
    assert card["y"] + card["h"] <= 864, card

    # A short frame cannot honour the phone-UI floor and still fit the box:
    # the 60px edge margin becomes the floor, and the box stays inside.
    short = captions.hook_box(1080, 260, 130.0, "WATCH THIS", 72, cfg)
    assert short["y"] >= captions.HOOK_EDGE_MARGIN, short
    assert short["y"] + short["h"] <= 260, short

    # When the strip is deep enough, the hook uses it (above the card).
    roomy = captions.hook_box(1080, 1920, 864.0, "THIS IS WHY BANKS HATE HIM", 72, cfg, 600.0)
    assert roomy["y"] + roomy["h"] <= 600, roomy
    assert roomy["y"] >= captions.HOOK_MIN_TOP, roomy
    return "the hook box is never outside the frame and keeps 60px from the top"


def check_rerender_no_network():
    import shutil

    from . import rerender

    # Everything that would reach the network, the LLM, or re-transcribe is stubbed
    # to blow up. `render_clip` is stubbed separately to a no-op recorder: encoding
    # is expected, but it must not actually run inside a selftest.
    forbidden = []

    def boom(*args, **kwargs):
        forbidden.append(args)
        raise AssertionError("rerender must not call this")

    rendered = []

    def fake_render(**kwargs):
        """Record the call and create the output file, as a real encode would."""
        rendered.append(kwargs)
        Path(kwargs["out"]).write_bytes(b"x")

    saved = {
        "chat_json": llm.chat_json,
        "chat": llm.chat,
        "plan_moments": clip.plan_moments,
        "transcribe_full": clip.transcribe_full,
        "build_hook": clip.build_hook,
        "build_meta": clip.build_meta,
        "render_clip": clip.render_clip,
        "probe": clip.probe,
    }
    try:
        llm.chat_json = boom
        llm.chat = boom
        clip.plan_moments = boom
        clip.transcribe_full = boom
        clip.build_hook = boom
        clip.build_meta = boom
        clip.render_clip = fake_render
        clip.probe = lambda path: {
            "width": 1280, "height": 720, "duration": 360.0, "has_audio": True
        }

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            source = out / "source.mp4"
            source.write_bytes(b"x")
            stem = "20260101-120000-source-clip1"
            meta = {
                "source": str(source),
                "start": 0.0,
                "duration": 25.0,
                "channel": "stream-test",
                "layout": "crop",
                "facecam": "",
                "split_ratio": 0.45,
                "hook": "brain is wired to spend",
                "credit": "@stream-test",
                "captions": True,
            }
            (out / f"{stem}.mp4").write_bytes(b"x")
            (out / f"{stem}.json").write_text(json.dumps(meta), encoding="utf-8")
            cfg = _Cfg(
                {
                    "allowed_sources": {"stream-test": {"credit": "@stream-test"}},
                    "split_ratio": 0.45,
                    "paths": {"out": tmp, "work": tmp},
                },
                root=tmp,
            )

            before = (out / f"{stem}.json").read_text(encoding="utf-8")
            meta_out = rerender.rerender(cfg, stem)

            assert not forbidden, forbidden
            # Encoded exactly once, at the same window as the original.
            assert len(rendered) == 1, rendered
            assert rendered[0]["start"] == 0.0 and rendered[0]["length"] == 25.0, rendered
            # The hook and the metadata were carried over, not regenerated.
            assert meta_out["hook"] == "brain is wired to spend", meta_out["hook"]
            assert meta_out["metadata_reused"] is True, meta_out
            # A new version is written next to the original, with its own sidecar.
            assert Path(meta_out["file"]).name.endswith("-v2.mp4"), meta_out["file"]
            assert Path(meta_out["file"]).with_suffix(".json").exists()
            # The original is untouched.
            assert (out / f"{stem}.json").read_text(encoding="utf-8") == before
            assert (out / f"{stem}.mp4").exists()
            shutil.rmtree(tmp, ignore_errors=True)
    finally:
        llm.chat_json = saved["chat_json"]
        llm.chat = saved["chat"]
        clip.plan_moments = saved["plan_moments"]
        clip.transcribe_full = saved["transcribe_full"]
        clip.build_hook = saved["build_hook"]
        clip.build_meta = saved["build_meta"]
        clip.render_clip = saved["render_clip"]
        clip.probe = saved["probe"]
    return "no LLM, no moment picking, no transcription; original untouched, new -v2 written"


def _queue_cfg(tmp: str, **extra) -> _Cfg:
    """A config with optional channel metadata for the remaining checks."""
    data = {
        "paths": {"out": tmp, "work": tmp},
        "allowed_sources": {
            "stream-test": {
                "credit": "@stream-test",
                "url": "https://youtube.com/@stream-test",
            }
        },
        "publish": {"youtube": {"privacy": "private", "daily_limit": 6}},
    }
    for key, value in extra.items():
        data[key] = value
    return _Cfg(data, root=tmp)


def _queue_clip(tmp: Path, stem: str = "20260101-120000-stream-clip1", **over) -> tuple[Path, dict]:
    """Write a clip + sidecar that passes the publish checks."""
    video = tmp / f"{stem}.mp4"
    video.write_bytes(b"x")
    meta = {
        "title": "A clip title",
        "description": "Something happens.\n\nClip from @stream-test - https://youtube.com/@stream-test",
        "tags": ["a"],
        "file": str(video),
        "duration": 25.0,
        "source": str(tmp / "source.mp4"),
        "start": 0.0,
        "channel": "stream-test",
        "credit": "@stream-test",
        "source_url": "https://youtube.com/@stream-test",
        "layout": "crop",
        "facecam": "",
        "split_ratio": 0.45,
        "hook": "a hook",
        "captions": True,
    }
    meta.update(over)
    video.with_suffix(".json").write_text(json.dumps(meta), encoding="utf-8")
    return video, meta


def check_publish_quota_guard():
    import shutil

    from . import state
    from publishers import get_publisher

    with tempfile.TemporaryDirectory() as tmp:
        saved = state.STATE_FILE
        state.STATE_FILE = Path(tmp) / "state.json"
        try:
            cfg = _queue_cfg(tmp, publish={"youtube": {"privacy": "private", "daily_limit": 2}})
            publisher = get_publisher(cfg, "youtube")

            ok, detail = publisher.quota_ok()
            assert ok, detail
            assert "0/2" in detail, detail

            state.record_upload("youtube", "a", "https://y/a", "private")
            state.record_upload("youtube", "b", "https://y/b", "private")
            assert state.uploads_today("youtube") == 2, state.uploads_today("youtube")

            ok, detail = publisher.quota_ok()
            assert not ok, "the guard must trip at the limit"
            assert "2/2" in detail, detail
            assert "1600" in detail or "6 uploads" in detail, detail

            # A dry run is refused too: a green dry run that the real call would
            # fail is worse than no dry run.
            video, meta = _queue_clip(Path(tmp), stem="quota-clip1")
            try:
                publisher.publish(meta, dry_run=True)
                raise AssertionError("the quota must be enforced for a dry run too")
            except RuntimeError as exc:
                assert "daily limit" in str(exc), exc

            # Uploads on another platform do not count against youtube.
            state.record_upload("instagram", "c", "https://i/c", "private")
            assert state.uploads_today("youtube") == 2, state.uploads_today("youtube")
        finally:
            state.STATE_FILE = saved
        shutil.rmtree(tmp, ignore_errors=True)
    return "0/2 -> trips at 2/2, dry runs are refused too, other platforms do not count"


def check_publish_mocked_api():
    import shutil

    from . import state
    from publishers import get_publisher

    calls = []
    with tempfile.TemporaryDirectory() as tmp:
        saved = state.STATE_FILE
        state.STATE_FILE = Path(tmp) / "state.json"
        try:
            cfg = _queue_cfg(tmp)
            video, meta = _queue_clip(Path(tmp))
            publisher = get_publisher(cfg, "youtube")

            from pipeline import upload as uploadmod

            saved_upload = uploadmod.upload
            uploadmod.upload = lambda path, m, c, p: calls.append((Path(path).name, p)) or "mockid123"
            try:
                result = publisher.publish(meta, dry_run=False, privacy="private")
            finally:
                uploadmod.upload = saved_upload

            # The API call happened exactly once, with the clip and the privacy.
            assert calls == [(video.name, "private")], calls
            assert result.video_id == "mockid123", result
            assert result.url == "https://youtube.com/shorts/mockid123", result
            assert result.privacy == "private", result
            # ...and the upload was recorded, so the quota guard can see it.
            assert state.uploads_today("youtube") == 1, state.uploads_today("youtube")

            # A dry run never touches the API.
            calls.clear()
            saved_upload = uploadmod.upload
            uploadmod.upload = lambda *a, **k: calls.append(a) or "should-not-happen"
            try:
                dry = publisher.publish(meta, dry_run=True)
            finally:
                uploadmod.upload = saved_upload
            assert not calls, calls
            assert dry.dry_run is True and dry.video_id == "", dry
            assert state.uploads_today("youtube") == 1, "a dry run must not count"
        finally:
            state.STATE_FILE = saved
        shutil.rmtree(tmp, ignore_errors=True)
    return "the YouTube call is mocked and made once; a dry run never calls it"


def check_instagram_reel():
    from unittest.mock import Mock, patch
    from publishers import instagram

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "clip.mp4"
        path.write_bytes(b"synthetic media")
        account = {"id": "101", "name": "@test", "token": "synthetic"}
        responses = [{"id": "123"}, {"status_code": "FINISHED"}, {"id": "456"}, {"permalink": "https://example.test/reel"}]
        upload_response = Mock(ok=True)
        upload_response.json.return_value = {"success": True}
        reserve = Mock()
        with patch.object(instagram, "graph", side_effect=responses) as graph, patch.object(instagram.requests, "post", return_value=upload_response) as transfer:
            result = instagram.send_reel(account, {"file": str(path), "title": "Test"}, reserve)
        assert result.video_id == "456" and result.url.endswith("/reel")
        assert graph.call_args_list[2].args[1] == "101/media_publish"
        assert transfer.call_args.kwargs["headers"]["file_size"] == str(path.stat().st_size)
        reserve.assert_called_once()
    return "local file uploaded, processed and published with the returned container ID"


def check_studio_publication():
    from unittest.mock import patch
    from . import studio_publish as studio
    from publishers.base import PublishResult

    with tempfile.TemporaryDirectory() as tmp:
        cfg = _Cfg({}, Path(tmp))
        cfg.dir("paths.work", "work").mkdir()
        for platform in ("youtube", "instagram"):
            studio.save_account(studio.account_path(cfg, platform), {"id": "test", "name": "test"})
        path = Path(tmp) / "clip.mp4"
        path.write_bytes(b"media")
        path.with_suffix(".json").write_text("{}", encoding="utf-8")
        body = {"account_id": "test", "file": str(path), "title": "Title", "description": "Desc",
                "tags": ["test"], "privacy": "private", "cover_seconds": 1.2}
        def reel(account, meta, reserve):
            reserve()
            return PublishResult(platform="instagram", video_id="ig", url="https://example.test/ig", privacy="public")
        with patch.object(studio, "youtube_credentials", return_value=object()), patch.object(studio.upload, "upload", return_value="yt") as yt, patch.object(studio.instagram, "send_reel", side_effect=reel) as ig, patch.object(studio.state, "record_upload"), patch("googleapiclient.discovery.build"), patch.object(studio, "apply_cover", return_value="Cover applied."), patch("publishers.base.Publisher.quota_ok", return_value=(True, "ok")):
            for platform in ("youtube", "instagram"):
                result = studio.publish(cfg, platform, body)
                assert studio.publish(cfg, platform, body) == result
                assert studio.publish(cfg, platform, body, "status")["receipt"] == result
            assert yt.call_count == ig.call_count == 1
    return "both destinations return a durable receipt and retries do not repost"


def check_fetch_url_mismatch():
    import shutil

    from . import fetch

    good = {"uploader": "stream-test", "channel": "stream-test", "title": "ok", "duration": 600}
    other = {"uploader": "somebody-else", "channel": "somebody-else", "title": "not mine", "duration": 600}

    # Exact and loosely-normalised names match; a different uploader never does.
    assert fetch.uploader_matches("stream-test", good)
    assert fetch.uploader_matches("Stream.Test", {"uploader": "stream test"})
    assert fetch.uploader_matches("stream-test", {"channel_id": "stream_test"})
    assert not fetch.uploader_matches("stream-test", other)
    assert not fetch.uploader_matches("", good)

    # End to end: a link belonging to another channel is refused before download.
    with tempfile.TemporaryDirectory() as tmp:
        cfg = _queue_cfg(tmp)
        saved_dump, saved_download = fetch._dump_metadata, fetch._download
        downloaded = []
        fetch._dump_metadata = lambda url, timeout=120, cookies_from_browser="": other
        fetch._download = lambda url, dest, height=1080, section=None, cookies_from_browser="": (
            downloaded.append(url) or Path(tmp) / "x.mp4"
        )
        try:
            fetch.fetch(cfg, "stream-test", "https://youtu.be/somebodyelse")
            raise AssertionError("expected a mismatch refusal")
        except fetch.FetchError as exc:
            text = str(exc)
            assert "belongs to" in text, text
            assert "somebody-else" in text, text
            assert "not mine" in text, text
        finally:
            fetch._dump_metadata, fetch._download = saved_dump, saved_download
        # The mismatch must be caught before a single byte is downloaded.
        assert not downloaded, downloaded
        shutil.rmtree(tmp, ignore_errors=True)
    return "a link from another channel is refused from metadata, before downloading"


def check_fetch_link_only():
    import shutil

    from . import fetch

    meta = {
        "uploader": "somebody-else",
        "channel": "somebody-else",
        "channel_id": "UCsomebody",
        "title": "a video",
        "duration": 60,
    }
    with tempfile.TemporaryDirectory() as tmp:
        cfg = _queue_cfg(tmp)

        def fake_download(url, dest, height=1080, section=None, cookies_from_browser=""):
            dest = Path(dest)
            dest.mkdir(parents=True, exist_ok=True)
            out = dest / "somebody-download.mp4"
            out.write_bytes(b"x")
            return out

        saved_dump, saved_dl = fetch._dump_metadata, fetch._download
        fetch._dump_metadata = lambda url, timeout=120, cookies_from_browser="": meta
        fetch._download = fake_download
        try:
            info = fetch.fetch(cfg, "", "https://youtu.be/abc")
        finally:
            fetch._dump_metadata, fetch._download = saved_dump, saved_dl

        assert info["channel"] == "somebody-else", info
        assert info["file"].endswith("somebody-download.mp4"), info
        shutil.rmtree(tmp, ignore_errors=True)
    return "a link-only fetch derives the channel from the video metadata"


def check_fetch_live_and_length():
    from . import fetch

    # A stream that is still running has no end to clip.
    try:
        fetch.check_live({"is_live": True})
        raise AssertionError("expected a live refusal")
    except fetch.FetchError as exc:
        assert "live stream" in str(exc), exc
        assert "VOD" in str(exc), exc

    try:
        fetch.check_live({"live_status": "is_live"})
        raise AssertionError("expected a live_status refusal")
    except fetch.FetchError as exc:
        assert "still live" in str(exc), exc

    # A finished stream (was_live) is fine: that is a VOD.
    fetch.check_live({"live_status": "was_live"})
    fetch.check_live({"duration": 100})

    # Nothing longer than the cap, and the message quotes both numbers.
    try:
        fetch.check_length({"duration": 5 * 3600}, 4.0)
        raise AssertionError("expected a length refusal")
    except fetch.FetchError as exc:
        text = str(exc)
        assert "5.0 hours" in text, text
        assert "4 hours" in text, text

    # Exactly at the limit is allowed; a live stream with no duration is not
    # rejected by the length check (the live check handles it).
    fetch.check_length({"duration": 4 * 3600}, 4.0)
    fetch.check_length({"duration": None}, 4.0)
    return "a running stream and an over-long video are refused with clear numbers"


def check_fetch_metadata_saved():
    import shutil

    from . import fetch

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cfg = _queue_cfg(tmp)
        meta = {
            "uploader": "stream-test",
            "channel": "stream-test",
            "channel_id": "UC123",
            "title": "A test video",
            "duration": 600,
            "width": 1920,
            "height": 1080,
        }

        def fake_download(
            url: str,
            dest_dir: Path,
            max_height: int = 1080,
            section=None,
            cookies_from_browser: str = "",
        ) -> Path:
            dest_dir.mkdir(parents=True, exist_ok=True)
            out = dest_dir / "abc123-A test video.mp4"
            out.write_bytes(b"x")
            return out

        saved_dump, saved_dl = fetch._dump_metadata, fetch._download
        fetch._dump_metadata = lambda url, timeout=120, cookies_from_browser="": meta
        fetch._download = fake_download
        try:
            info = fetch.fetch(cfg, "stream-test", "https://youtu.be/abc123")
        finally:
            fetch._dump_metadata, fetch._download = saved_dump, saved_dl

        for key in ("file", "url", "title", "channel", "duration", "fetched_at"):
            assert key in info, (key, info)
        assert info["title"] == "A test video", info
        assert info["channel"] == "stream-test", info
        assert info["url"] == "https://youtu.be/abc123", info
        assert info["duration"] == 600, info

        # The metadata is written next to the video, so provenance survives.
        sidecar = Path(info["file"]).with_suffix(".fetch.json")
        saved = json.loads(sidecar.read_text(encoding="utf-8"))
        assert saved["url"] == "https://youtu.be/abc123", saved
        assert saved["title"] == "A test video", saved
        assert saved["fetched_at"], saved
        shutil.rmtree(tmp, ignore_errors=True)
    return "metadata (title, channel, url, duration) is returned and saved beside the video"


def check_fetch_format_cap():
    from . import fetch

    # 1080p is the ceiling in the format selector, so a 4K source is not pulled.
    selector = fetch._format_selector(1080)
    assert "height<=1080" in selector, selector
    assert "height<=2160" not in selector, selector
    # mp4/m4a are preferred, but a non-mp4 fallback is still allowed.
    assert "ext=mp4" in selector and "ext=m4a" in selector, selector
    return "the download is capped at 1080p and prefers mp4"


def check_fetch_channel_id():
    import shutil

    from . import fetch, sources

    good_id = "UCuAXFkgsw1L7xaCfnd5JJOw"
    other_id = "UCxxxxxxxxxxxxxxxxxxxxxx"

    meta_ok = {"uploader": "stream-test", "channel": "stream-test", "channel_id": good_id}
    meta_bad = {"uploader": "stream-test", "channel": "stream-test", "channel_id": other_id}

    # With an id recorded, the id decides - and it is matched exactly.
    assert fetch.uploader_matches("stream-test", meta_ok, good_id)
    assert not fetch.uploader_matches("stream-test", meta_bad, good_id)
    # The same name, a different id: refused even though the display name matches.
    assert not fetch.uploader_matches("stream-test", meta_bad, good_id)
    # An id is opaque: no case folding or punctuation stripping.
    assert not fetch.uploader_matches("stream-test", {"channel_id": good_id.lower()}, good_id)
    # A missing id on the video side never matches a recorded one.
    assert not fetch.uploader_matches("stream-test", {"uploader": "stream-test"}, good_id)

    # Without an id, the old name match still works (and the caller warns).
    assert fetch.uploader_matches("stream-test", meta_ok)
    assert fetch.uploader_matches("@Stream.Test", {"uploader": "stream test"})
    assert not fetch.uploader_matches("stream-test", {"uploader": "somebody-else"})

    # The allow-list entry carries channel_id through.
    cfg = _Cfg(
        {
            "allowed_sources": {
                "stream-test": {
                    "credit": "@stream-test",
                    "url": "https://youtube.com/@stream-test",
                    "permission_type": "campaign",
                    "proof": "https://example.test/terms",
                    "channel_id": good_id,
                }
            }
        }
    )
    loaded = sources.load(cfg)["streamtest"]
    assert loaded.channel_id == good_id, loaded

    # End to end with an id recorded: a video from another channel is refused by id.
    with tempfile.TemporaryDirectory() as tmp:
        qcfg = _queue_cfg(tmp)
        qcfg.data["allowed_sources"]["stream-test"]["channel_id"] = good_id
        saved_dump, saved_dl = fetch._dump_metadata, fetch._download
        downloaded = []
        fetch._dump_metadata = lambda url, timeout=120, cookies_from_browser="": meta_bad
        fetch._download = lambda url, dest, height=1080, section=None, cookies_from_browser="": (
            downloaded.append(url) or Path(tmp) / "x.mp4"
        )
        try:
            fetch.fetch(qcfg, "stream-test", "https://youtu.be/other")
            raise AssertionError("expected an id-mismatch refusal")
        except fetch.FetchError as exc:
            text = str(exc)
            assert other_id in text, text
            assert good_id in text, text
            assert "channel id" in text, text
        finally:
            fetch._dump_metadata, fetch._download = saved_dump, saved_dl
        assert not downloaded, "an id mismatch must be caught before downloading"
        shutil.rmtree(tmp, ignore_errors=True)
    return "a recorded channel_id is matched exactly; a name match still works without one"


def check_fetch_range_parsing():
    from . import fetch

    assert fetch.parse_timecode("00:01:30") == 90.0
    assert fetch.parse_timecode("1:30") == 90.0
    assert fetch.parse_timecode("42") == 42.0
    for bad in ("", "aa:bb", "00:99:00", "00:00:99", "-5"):
        try:
            fetch.parse_timecode(bad)
            raise AssertionError(f"expected a refusal for {bad!r}")
        except fetch.FetchError:
            pass

    assert fetch.parse_range(None, None, 600) is None
    assert fetch.parse_range("00:00:10", "00:00:40", 600) == (10.0, 40.0)
    for start, end, duration in (
        ("00:00:10", None, 600),
        ("00:00:40", "00:00:10", 600),
        ("00:00:10", "00:20:00", 600),
    ):
        try:
            fetch.parse_range(start, end, duration)
            raise AssertionError(f"expected a refusal for {start!r}-{end!r}")
        except fetch.FetchError:
            pass
    return "timecodes parse; backwards, partial and past-the-end ranges are refused"


def check_fetch_range_args():
    from . import fetch

    args = fetch.build_download_args("https://youtu.be/abc", "%(id)s.%(ext)s", 1080, (10, 40))
    assert "--download-sections" in args, args
    assert args[args.index("--download-sections") + 1] == "*00:00:10-00:00:40", args
    assert "--force-keyframes-at-cuts" in args, args
    assert "height<=1080" in " ".join(args), args

    plain = fetch.build_download_args("https://youtu.be/abc", "%(id)s.%(ext)s", 1080, None)
    assert "--download-sections" not in plain, plain
    assert "--force-keyframes-at-cuts" not in plain, plain
    return "a range downloads only that section, keeps 1080p, and is absent without one"


def check_fetch_range_end_to_end():
    import shutil

    from . import fetch

    meta = {"uploader": "stream-test", "channel": "stream-test", "title": "long", "duration": 5 * 3600}
    with tempfile.TemporaryDirectory() as tmp:
        cfg = _queue_cfg(tmp)
        seen = []

        def fake_download(url, dest, height=1080, section=None, cookies_from_browser=""):
            seen.append(section)
            dest = Path(dest)
            dest.mkdir(parents=True, exist_ok=True)
            out = dest / "abc-range.mp4"
            out.write_bytes(b"x")
            return out

        saved_dump, saved_dl = fetch._dump_metadata, fetch._download
        fetch._dump_metadata = lambda url, timeout=120, cookies_from_browser="": meta
        fetch._download = fake_download
        try:
            # 5 hours is over the 4h cap, but the 30s range is what is downloaded.
            info = fetch.fetch(
                cfg, "stream-test", "https://youtu.be/abc", start="00:00:10", end="00:00:40"
            )
            assert seen == [(10.0, 40.0)], seen
            assert info["duration"] == 30.0, info
            assert info["range_seconds"] == 30.0, info
            assert info["source_duration"] == 5 * 3600, info

            # Without a range the same video is refused by the whole-video cap.
            try:
                fetch.fetch(cfg, "stream-test", "https://youtu.be/abc")
                raise AssertionError("expected the whole-video cap to refuse")
            except fetch.FetchError as exc:
                assert "hours" in str(exc), exc
        finally:
            fetch._dump_metadata, fetch._download = saved_dump, saved_dl
        shutil.rmtree(tmp, ignore_errors=True)
    return "the length cap applies to the requested range, not the whole video"


def check_fetch_range_filename():
    import os
    import time

    from . import fetch

    class Done:
        returncode = 0
        stdout = ""
        stderr = ""

    calls = []
    ticks = 0

    def fake_run(args, timeout=None):
        nonlocal ticks
        calls.append(list(args))
        template = args[args.index("-o") + 1]
        name = (
            template.replace("%(id)s", "vid")
            .replace("%(title).60s", "title")
            .replace("%(ext)s", "mp4")
        )
        out = Path(name)
        out.write_bytes(b"x")
        # Strictly increasing mtime across every write, so "newest .mp4" is
        # deterministic even after `calls` is cleared between phases.
        ticks += 1
        stamp = time.time() + ticks
        os.utime(out, (stamp, stamp))
        return Done()

    saved = fetch._run
    fetch._run = fake_run
    try:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            first = fetch._download("https://youtu.be/abc", dest, section=(7200.0, 7500.0))
            second = fetch._download("https://youtu.be/abc", dest, section=(7500.0, 7800.0))
            whole = fetch._download("https://youtu.be/abc", dest)

            assert first.name == "vid-title-02h00m00-02h05m00.mp4", first.name
            assert second.name == "vid-title-02h05m00-02h10m00.mp4", second.name
            assert first != second and first.exists() and second.exists(), (first, second)
            assert whole.name == "vid-title.mp4", whole.name

            assert len(calls) == 3, calls
            for call in calls:
                assert "--force-overwrites" in call, call
            first_template = calls[0][calls[0].index("-o") + 1]
            assert first_template.endswith("-02h00m00-02h05m00.%(ext)s"), first_template
            plain_template = calls[2][calls[2].index("-o") + 1]
            assert plain_template.endswith("-%(title).60s.%(ext)s"), plain_template

            # Re-downloading the same range must run yt-dlp, not be skipped
            # just because that file already exists.
            calls.clear()
            again = fetch._download("https://youtu.be/abc", dest, section=(7200.0, 7500.0))
            assert calls, "download was skipped because the file already existed"
            assert again.name == first.name, (again.name, first.name)
    finally:
        fetch._run = saved
    return "the range is in the file name (02h00m00-02h05m00) and existing files never skip it"


def check_fetch_cookies():
    import shutil

    from . import fetch

    # Only the four accepted browser names reach yt-dlp; blank means off.
    assert fetch.cookies_setting(_Cfg({})) == ""
    assert fetch.cookies_setting(_Cfg({"fetch": {"cookies_from_browser": "  "}})) == ""
    assert fetch.cookies_setting(_Cfg({"fetch": {"cookies_from_browser": "Firefox"}})) == "firefox"
    for browser in ("firefox", "chrome", "edge", "brave"):
        cfg_one = _Cfg({"fetch": {"cookies_from_browser": browser}})
        assert fetch.cookies_setting(cfg_one) == browser
    try:
        fetch.cookies_setting(_Cfg({"fetch": {"cookies_from_browser": "netscape"}}))
        raise AssertionError("expected an unknown browser to be refused")
    except fetch.FetchError as exc:
        for browser in ("firefox", "chrome", "edge", "brave"):
            assert browser in str(exc), exc

    # An optional profile rides along as browser:profile and must be a name,
    # never a path or a ':' list.
    profiled = _Cfg({"fetch": {"cookies_from_browser": "firefox", "browser_profile": " Work "}})
    assert fetch.cookies_setting(profiled) == "firefox:Work"
    for bad_profile in ("../x", "a:b", "a/b", "a\\b", "a\nb"):
        bad = _Cfg(
            {"fetch": {"cookies_from_browser": "firefox", "browser_profile": bad_profile}}
        )
        try:
            fetch.cookies_setting(bad)
            raise AssertionError(f"expected profile {bad_profile!r} to be refused")
        except fetch.FetchError:
            pass

    # The CLI value wins for one run, including an explicit empty value (off).
    assert fetch.cookies_setting(profiled, "chrome") == "chrome:Work"
    assert fetch.cookies_setting(profiled, "") == ""

    # An unset / whitespace-only config adds exactly nothing to the command line.
    assert fetch._cookie_args("") == []
    assert fetch._cookie_args("   ") == []
    plain = fetch.build_download_args("https://youtu.be/abc", "%(id)s.%(ext)s", 1080)
    assert "--cookies-from-browser" not in plain, plain

    # When set, only the browser name is handed to yt-dlp, as a separate argv
    # pair (the cookie jar itself is never read or logged by this module).
    assert fetch._cookie_args("firefox") == ["--cookies-from-browser", "firefox"]
    args = fetch.build_download_args("https://youtu.be/abc", "%(id)s.%(ext)s", 1080, None, "edge")
    assert args[args.index("--cookies-from-browser") + 1] == "edge", args
    assert args[-1] == "https://youtu.be/abc", args
    assert "chrome" not in args, args

    # The metadata lookup gets the same flag; without it, nothing changes.
    class Done:
        returncode = 0
        stdout = '{"title": "t"}\n'
        stderr = ""

    seen = []
    saved_run, saved_have = fetch._run, fetch.have_ytdlp
    fetch.have_ytdlp = lambda: (True, "test")
    fetch._run = lambda argv, timeout=None: seen.append(list(argv)) or Done()
    try:
        fetch._dump_metadata("https://youtu.be/abc", cookies_from_browser="chrome")
        fetch._dump_metadata("https://youtu.be/abc")
    finally:
        fetch._run, fetch.have_ytdlp = saved_run, saved_have
    assert seen[0][seen[0].index("--cookies-from-browser") + 1] == "chrome", seen[0]
    assert "--cookies-from-browser" not in seen[1], seen[1]

    # fetch() reads fetch.cookies_from_browser and passes it to both steps;
    # an empty value leaves both calls exactly as before.
    fake_meta = {"uploader": "stream-test", "channel": "stream-test", "duration": 60, "title": "t"}
    with tempfile.TemporaryDirectory() as tmp:
        passed = {}

        def fake_dump(url, timeout=120, cookies_from_browser=""):
            passed["metadata"] = cookies_from_browser
            return fake_meta

        def fake_download(url, dest, height=1080, section=None, cookies_from_browser=""):
            passed["download"] = cookies_from_browser
            dest = Path(dest)
            dest.mkdir(parents=True, exist_ok=True)
            out = dest / "abc.mp4"
            out.write_bytes(b"x")
            return out

        saved_dump, saved_dl = fetch._dump_metadata, fetch._download
        fetch._dump_metadata, fetch._download = fake_dump, fake_download
        try:
            on = _queue_cfg(tmp, fetch={"cookies_from_browser": "firefox"})
            fetch.fetch(on, "stream-test", "https://youtu.be/abc")
            assert passed == {"metadata": "firefox", "download": "firefox"}, passed

            # The one-run override wins over config, and '' switches cookies off.
            passed.clear()
            fetch.fetch(on, "stream-test", "https://youtu.be/abc", cookies_from_browser="chrome")
            assert passed == {"metadata": "chrome", "download": "chrome"}, passed
            passed.clear()
            fetch.fetch(on, "stream-test", "https://youtu.be/abc", cookies_from_browser="")
            assert passed == {"metadata": "", "download": ""}, passed

            # The optional profile is carried through to both steps.
            passed.clear()
            with_profile = _queue_cfg(
                tmp, fetch={"cookies_from_browser": "firefox", "browser_profile": "Work"}
            )
            fetch.fetch(with_profile, "stream-test", "https://youtu.be/abc")
            assert passed == {"metadata": "firefox:Work", "download": "firefox:Work"}, passed

            passed.clear()
            off = _queue_cfg(tmp)
            fetch.fetch(off, "stream-test", "https://youtu.be/abc")
            assert passed == {"metadata": "", "download": ""}, passed
        finally:
            fetch._dump_metadata, fetch._download = saved_dump, saved_dl
        shutil.rmtree(tmp, ignore_errors=True)
    return "cookies_from_browser reaches metadata + download only when configured; empty is a no-op"


def check_fetch_cookies_cli():
    import run as runmod

    from . import fetch

    captured = []
    saved = fetch.fetch

    def fake_fetch(cfg, channel, url, **kwargs):
        captured.append(kwargs)
        return {"file": "x.mp4"}

    fetch.fetch = fake_fetch
    try:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text(
                json.dumps({"fetch": {"cookies_from_browser": "firefox"}}), encoding="utf-8"
            )
            with_flag = runmod.main(
                [
                    "--config", str(cfg_path), "fetch",
                    "--channel", "stream-test", "--url", "https://youtu.be/abc",
                    "--cookies-from-browser", "chrome",
                ]
            )
            without_flag = runmod.main(
                [
                    "--config", str(cfg_path), "fetch",
                    "--channel", "stream-test", "--url", "https://youtu.be/abc",
                ]
            )
    finally:
        fetch.fetch = saved

    assert with_flag == 0 and without_flag == 0, (with_flag, without_flag)
    assert captured[0]["cookies_from_browser"] == "chrome", captured[0]
    # Without the flag, None is passed so fetch() falls back to config.
    assert captured[1]["cookies_from_browser"] is None, captured[1]
    return "fetch --cookies-from-browser reaches fetch() and overrides config for one run"


def check_fetch_cookie_security():
    import shutil

    from . import fetch

    secret = "SESSION=super-secret-cookie-value"
    store = "C:\\Users\\someone\\AppData\\Local\\Google\\Chrome\\User Data\\Default\\Cookies"

    class Failed:
        returncode = 1
        stdout = f"trace {secret}\n"
        stderr = f"ERROR: Failed to decrypt with DPAPI for {store}\n"

    def failing_run(argv, timeout=None):
        return Failed()

    forbidden = (secret, "super-secret", store, "AppData", "User Data")

    def assert_clean(message: str) -> None:
        for text in forbidden:
            assert text not in message, (text, message)

    # Metadata step: yt-dlp's own text (cookie value + store path) never reaches
    # the message, and the message still names the browser and an alternative.
    saved_run, saved_have = fetch._run, fetch.have_ytdlp
    fetch.have_ytdlp = lambda: (True, "test")
    fetch._run = failing_run
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                fetch._dump_metadata("https://youtu.be/abc", cookies_from_browser="chrome")
                raise AssertionError("expected a cookie-extraction refusal")
            except fetch.FetchError as exc:
                metadata_message = str(exc)
    finally:
        fetch._run, fetch.have_ytdlp = saved_run, saved_have
    assert "chrome" in metadata_message, metadata_message
    assert "another browser" in metadata_message, metadata_message
    assert_clean(metadata_message)
    assert secret not in out.getvalue() + err.getvalue()

    # Download step: the same rule applies.
    with tempfile.TemporaryDirectory() as tmp:
        saved_run = fetch._run
        fetch._run = failing_run
        download_message = ""
        quiet = io.StringIO()
        try:
            with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
                try:
                    fetch._download(
                        "https://youtu.be/abc", Path(tmp), cookies_from_browser="chrome"
                    )
                    raise AssertionError("expected a cookie-extraction refusal")
                except fetch.FetchError as exc:
                    download_message = str(exc)
        finally:
            fetch._run = saved_run
        assert "chrome" in download_message, download_message
        assert "another browser" in download_message, download_message
        assert_clean(download_message)
        assert secret not in quiet.getvalue()
        shutil.rmtree(tmp, ignore_errors=True)

    # The original symptom gets a safe, actionable hint too.
    class BotCheck:
        returncode = 1
        stdout = ""
        stderr = "ERROR: [youtube] abc: Sign in to confirm you're not a bot.\n"

    saved_run, saved_have = fetch._run, fetch.have_ytdlp
    fetch.have_ytdlp = lambda: (True, "test")
    fetch._run = lambda argv, timeout=None: BotCheck()
    try:
        try:
            fetch._dump_metadata("https://youtu.be/abc", cookies_from_browser="edge")
            raise AssertionError("expected the bot check to be refused")
        except fetch.FetchError as exc:
            bot_message = str(exc)
    finally:
        fetch._run, fetch.have_ytdlp = saved_run, saved_have
    assert "edge" in bot_message and "another browser" in bot_message, bot_message
    return "cookie failures name the browser, suggest another, and never echo cookie data or paths"


def check_watermark_geometry():
    import shutil

    from . import watermark

    def overlaps(a, b):
        return (
            min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])
        )

    with tempfile.TemporaryDirectory() as tmp:
        cfg = _queue_cfg(
            tmp,
            watermark={"enabled": True, "text": "MY CHANNEL", "size": 40, "opacity": 0.5,
                       "position": "top-right"},
        )
        w, h, seam = 1080, 1920, 864.0
        bands = watermark.reserved_bands(
            w, h, cfg, seam=seam, hook_on=True, caption_on=True, credit_on=True
        )
        assert bands, "expected the hook/caption/credit bands"

        spot = watermark.spot_for(
            cfg, w, h, seam=seam, hook_on=True, caption_on=True, credit_on=True
        )
        assert spot.clear, "the requested corner should be moved clear of every band"
        assert spot.position == "top-right", f"top-right should win, got {spot.position}"
        assert spot.y > watermark.MARGIN, "the top-right box should slide below the hook band"
        rect = (spot.x, spot.y, spot.x + spot.w, spot.y + spot.h)
        assert 0 <= spot.x and 0 <= spot.y and spot.x + spot.w <= w and spot.y + spot.h <= h, spot
        assert not any(overlaps(rect, band) for band in bands), (rect, bands)

        # Every supported position still lands inside the frame.
        for position in watermark.POSITIONS:
            placed = watermark.place(w, h, 200, 40, position, [], margin=watermark.MARGIN)
            assert 0 <= placed.x and 0 <= placed.y, (position, placed)
            assert placed.x + placed.w <= w and placed.y + placed.h <= h, (position, placed)

        assert watermark.alpha(0.6) == "&H66", watermark.alpha(0.6)
        shutil.rmtree(tmp, ignore_errors=True)
    return "the watermark clears the hook/caption/credit bands and never leaves the frame"


def check_watermark_settings():
    import shutil

    from . import watermark

    with tempfile.TemporaryDirectory() as tmp:
        cfg = _queue_cfg(tmp)
        assert watermark.settings(cfg).enabled is False

        empty = _queue_cfg(tmp, watermark={"enabled": True, "text": "", "image": ""})
        assert watermark.settings(empty).enabled is False, "an empty watermark must be a no-op"

        bad_path = _queue_cfg(tmp, watermark={"enabled": True, "image": "../secret.png"})
        assert watermark.settings(bad_path).image is None, "traversal must be refused"

        clamped = _queue_cfg(
            tmp,
            watermark={"enabled": True, "text": "x", "opacity": 5, "size": 1,
                       "position": "middle"},
        )
        conf = watermark.settings(clamped)
        assert conf.opacity == 1.0, conf
        assert conf.size == watermark.SIZE_MIN, conf
        assert conf.position == "top-right", conf
        shutil.rmtree(tmp, ignore_errors=True)
    return "watermark config is clamped; empty, traversal and bad positions are handled"


def check_watermark_ass():
    from . import captions

    with tempfile.TemporaryDirectory() as tmp:
        cfg = _Cfg({"video": {"width": 1080, "height": 1920}}, root=tmp)
        out = captions.build_ass(
            [{"word": "hello", "start": 0.2, "end": 0.6}],
            Path(tmp) / "wm.ass",
            cfg,
            seam=864.0,
            hook="five word hook here",
            credit="credit @chan",
            duration=30.0,
            watermark={"text": "MY CHANNEL", "size": 28, "opacity": 0.6, "position": "top-right"},
        )
        text = out.read_text(encoding="utf-8")
        assert "Style: Watermark" in text, text
        assert "Dialogue: -1," in text, text
        assert "\\alpha&H66" in text, text
        assert "MY CHANNEL" in text, text
    return "the text watermark is written on layer -1 with its opacity"


def check_sfx_selection():
    import shutil

    from . import sfx

    with tempfile.TemporaryDirectory() as tmp:
        cfg = _queue_cfg(tmp, sfx={"enabled": True, "volume": 0.5, "max_per_clip": 2})
        assert sfx.files(cfg) == [], "an empty folder must yield no effects"
        assert sfx.choose(cfg, [], [(1.0, 2.0)]) == [], "no files must be a no-op"

        folder = Path(tmp) / "assets" / "sfx"
        folder.mkdir(parents=True, exist_ok=True)
        one = folder / "a.mp3"
        two = folder / "b.wav"
        one.write_bytes(b"x")
        two.write_bytes(b"x")
        pool = sfx.files(cfg)
        assert len(pool) == 2, pool

        import random

        picked = sfx.choose(cfg, pool, [(0.5, 1.0), (1.5, 0.5)], hook=True, rng=random.Random(0))
        assert len(picked) == 2, picked
        assert picked[0]["at"] == sfx.HOOK_AT, picked
        assert all(item["path"] in pool for item in picked), picked

        loud = _queue_cfg(tmp, sfx={"enabled": True, "volume": 9, "max_per_clip": 1})
        assert sfx.volume(loud) == sfx.MAX_VOLUME, sfx.volume(loud)

        inputs, chain = sfx.mix_graph(cfg, picked, "[vo]", 2)
        assert inputs[:2] == ["-i", str(picked[0]["path"])], inputs
        assert "amix" in chain and "[aout]" in chain, chain

        off = _queue_cfg(tmp, sfx={"enabled": False, "volume": 0.5, "max_per_clip": 2})
        assert sfx.choose(off, pool, [(1.0, 1.0)]) == [], "disabled must be a no-op"
        shutil.rmtree(tmp, ignore_errors=True)
    return "effects respect the folder, max_per_clip and the volume ceiling"


def check_sfx_peaks():
    from . import sfx

    series = [(1.0, 0.10), (2.0, 0.90), (3.0, 0.80), (10.0, 1.00)]
    peaks = sfx.peak_times(series, 1.0, 5.0, 2)
    assert peaks == [1.0, 2.0], peaks
    assert sfx.peak_times(series, 20.0, 5.0, 2) == [], "no samples inside the window"
    return "loudness peaks inside the clip window become effect moments"


def check_menu_logo():
    import os

    import menu

    ascii_logo = menu.render_logo(False)
    assert "#" in ascii_logo, ascii_logo
    assert "\x1b[" not in ascii_logo, ascii_logo
    assert "█" not in ascii_logo, ascii_logo

    rich_logo = menu.render_logo(True)
    assert "█" in rich_logo, rich_logo
    assert "\x1b[38;2;" in rich_logo, rich_logo
    assert rich_logo.count("\x1b[0m") > 10, rich_logo

    menu_text = menu.render_menu(False, status="channels: 2 | pending clips: 1")
    assert "A U T O   S H O R T S   S T U D I O" in menu_text, menu_text
    assert "channels: 2 | pending clips: 1" in menu_text, menu_text
    assert "[1] Make clips from a LINK" in menu_text, menu_text
    assert "[0] Exit" in menu_text, menu_text
    assert "\x1b[" not in menu_text, menu_text

    saved = os.environ.pop("NO_COLOR", None)
    try:
        assert menu.rich_allowed(True, True) is True
        os.environ["NO_COLOR"] = "1"
        assert menu.rich_allowed(True, True) is False
    finally:
        if saved is None:
            os.environ.pop("NO_COLOR", None)
        else:
            os.environ["NO_COLOR"] = saved
    assert menu.rich_allowed(True, False) is False
    assert menu.rich_allowed(False, True) is False
    return "the rich block logo falls back to plain ASCII without ANSI; NO_COLOR wins"


def check_menu_logo_bitmaps():
    import menu

    expected = {
        "R": ("####.", "#...#", "####.", "#..#.", "#...#"),
        "K": ("#...#", "#..#.", "###..", "#..#.", "#...#"),
        "S": (".####", "#....", ".###.", "....#", "####."),
        "H": ("#...#", "#...#", "#####", "#...#", "#...#"),
        "O": (".###.", "#...#", "#...#", "#...#", ".###."),
        "T": ("#####", "..#..", "..#..", "..#..", "..#.."),
    }
    assert menu._GLYPHS == expected, menu._GLYPHS
    assert menu.LOGO_LINES == ("RRK", "SHORTS"), menu.LOGO_LINES

    ascii_logo = menu.render_logo(False)
    assert "\x1b[" not in ascii_logo, ascii_logo
    rows = ascii_logo.splitlines()
    assert len(rows) == 11, (len(rows), rows)
    assert rows[5] == "", rows  # one blank row between the two logo lines

    def rendered(letter: str) -> list[str]:
        return [
            "".join("##" if pixel == "#" else "  " for pixel in bitmap_row)
            for bitmap_row in expected[letter]
        ]

    for line_index, word in enumerate(menu.LOGO_LINES):
        offset = line_index * 6  # five letter rows + one blank row
        for letter in word:
            pattern = rendered(letter)
            for row_index in range(5):
                target = rows[offset + row_index]
                assert pattern[row_index] in target, (
                    letter,
                    row_index,
                    pattern[row_index],
                    target,
                )

    assert all(len(line) <= 80 for line in rows), [len(line) for line in rows]
    assert max(len(line) for line in rows) == 70, max(len(line) for line in rows)

    assert menu.gradient_color(0.0) == (255, 60, 172), menu.gradient_color(0.0)
    assert menu.gradient_color(0.5) == (150, 0, 210), menu.gradient_color(0.5)
    assert menu.gradient_color(1.0) == (43, 134, 255), menu.gradient_color(1.0)
    rich = menu.render_logo(True)
    assert "█" in rich and "\x1b[38;2;255;60;172m" in rich, rich
    assert "\x1b[38;2;43;134;255m" in rich, rich  # the last filled pixel is blue
    assert "\x1b[38;2;48;0;74m" in rich, rich  # dark-purple drop shadow
    return "the exact 5x5 bitmaps render in two lines, no line wider than 80 columns"


def check_menu_plain_look():
    import menu

    status = menu.render_status(False, {"channels": 2, "clips": 3})
    text = menu.render_menu(False, status=status)
    lines = text.splitlines()
    assert all(len(line) <= 80 for line in lines), [
        (len(line), line) for line in lines if len(line) > 80
    ]
    bad = [
        (index, line)
        for index, line in enumerate(lines)
        if any(ord(ch) > 127 for ch in line)
    ]
    assert not bad, bad
    assert "MENU" in text, text
    assert "Make clips from a LINK - paste a YouTube link" in text, text
    assert "channels: 2 | clips ready: 3" in status, status

    prompt = menu.prompt_text(False)
    assert prompt.startswith("> Type a number and press Enter"), prompt
    assert all(ord(ch) < 128 for ch in prompt), prompt
    assert menu.message_text("OK", False, "done") == "[OK] done"
    assert menu.message_text("X", False, "bad") == "[X] bad"
    assert menu.message_text("!", False, "hmm") == "[!] hmm"

    rich_status = menu.render_status(True, {"channels": 2, "clips": 3})
    assert "\x1b[48;2;" in rich_status and "clips ready 3" in rich_status, rich_status
    assert "✔" in menu.message_text("OK", True, "done")
    assert "✖" in menu.message_text("X", True, "bad")
    return "plain fallback is ASCII-only, <=80 columns, with [OK]/[X]/[!] messages"


def check_game_skip_override():
    from . import clip

    moments = [{"start": 0.0, "length": 20.0, "end": 20.0}]
    cfg = _Cfg(
        {"moments": {"require_game": True}, "llm": {"provider": "gemini", "model": "x"}}
    )
    frames: list[list[str]] = []
    calls: list[tuple] = []

    def fake_ffmpeg(args):
        frames.append(list(args))
        Path(args[-1]).write_bytes(b"jpg")

    def fake_json(*args, **kwargs):
        calls.append((args, kwargs))
        return {"game": True}

    saved_ffmpeg = clip.ffmpeg
    saved_available, saved_json = clip.llm.available, clip.llm.chat_json
    clip.ffmpeg = fake_ffmpeg
    clip.llm.available = lambda cfg: True
    clip.llm.chat_json = fake_json
    try:
        with tempfile.TemporaryDirectory() as tmp:
            kept = clip.filter_game_moments(
                moments, Path("source.mp4"), cfg, Path(tmp), require_game=False
            )
    finally:
        clip.ffmpeg = saved_ffmpeg
        clip.llm.available, clip.llm.chat_json = saved_available, saved_json

    assert kept == moments, kept
    assert not frames and not calls, (frames, calls)
    return "--no-game-check skips frame extraction and the LLM for that run"


def check_clip_no_game_check_flag():
    import contextlib
    import io

    import run as runmod

    from . import clip

    captured = []
    saved = clip.clip_video
    clip.clip_video = lambda *args, **kwargs: captured.append(kwargs) or [{"file": "x.mp4"}]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text("{}", encoding="utf-8")
            source = Path(tmp) / "x.mp4"
            source.write_bytes(b"x")
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                skipped = runmod.main(
                    [
                        "--config", str(cfg_path), "clip",
                        "--file", str(source), "--channel", "stream-test",
                        "--no-game-check",
                    ]
                )
                defaulted = runmod.main(
                    [
                        "--config", str(cfg_path), "clip",
                        "--file", str(source), "--channel", "stream-test",
                    ]
                )
    finally:
        clip.clip_video = saved

    assert skipped == 0 and defaulted == 0, (skipped, defaulted)
    assert captured[0]["require_game"] is False, captured[0]
    assert captured[1]["require_game"] is None, captured[1]
    return "clip --no-game-check passes require_game=False for that run only"


def check_menu_no_game_check():
    import builtins
    import subprocess

    import menu

    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "video.mp4"
        source.write_bytes(b"x")

        def run_with(answer: str) -> list[list[str]]:
            calls: list[list[str]] = []

            def fake_run(args):
                calls.append(list(args))
                return subprocess.CompletedProcess(args, 0, json.dumps([]), "")

            answers = iter([str(source), "stream-test", answer, "", ""])
            saved_run, saved_input = menu.run_live, builtins.input
            menu.run_live = fake_run
            builtins.input = lambda prompt="": next(answers)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    menu.action_file()
            finally:
                menu.run_live, builtins.input = saved_run, saved_input
            return calls

        no_game = run_with("N")
        default_yes = run_with("")

    assert no_game[0] == [
        "clip",
        "--file",
        str(source),
        "--channel",
        "stream-test",
        "--no-game-check",
        "--style",
        "reel",
    ], no_game
    assert default_yes[0] == [
        "clip",
        "--file",
        str(source),
        "--channel",
        "stream-test",
        "--style",
        "reel",
    ], default_yes
    return "the menu asks about gameplay; N adds --no-game-check, default Y does not"


def check_menu_unicode_safe():
    import sys

    import menu

    env = menu._child_env()
    assert env["PYTHONIOENCODING"] == "utf-8", env
    assert env["PYTHONUTF8"] == "1", env

    buffer = io.BytesIO()
    stream = io.TextIOWrapper(buffer, encoding="cp1252", errors="strict")
    saved = sys.stdout
    sys.stdout = stream
    try:
        menu._write_safe("title: Speedy Boykins \U0001f631\n")
    finally:
        stream.flush()
        sys.stdout = saved
    assert b"title: Speedy Boykins ?" in buffer.getvalue(), buffer.getvalue()
    return "menu output survives cp1252 titles; children get PYTHONIOENCODING=utf-8"


def check_menu_link_flow():
    import builtins
    import subprocess

    import menu

    calls = []
    fetch_json = json.dumps(
        {
            "file": r"C:\videos\exact-download.mp4",
            "title": "x",
            "channel": "stream-test",
        },
        indent=2,
    )
    clip_json = json.dumps(
        [{"file": r"C:\out\clip1.mp4"}, {"file": r"C:\out\clip2.mp4"}], indent=2
    )

    def fake_run(args):
        calls.append(list(args))
        if args[0] == "fetch":
            return subprocess.CompletedProcess(
                args, 0, "[  0.1s] downloading\n" + fetch_json, ""
            )
        return subprocess.CompletedProcess(args, 0, "[  0.2s] clipping\n" + clip_json, "")

    answers = iter(["https://youtu.be/abc", "02:00:00", "02:05:00", "Y", "", ""])
    saved_run, saved_input = menu.run_live, builtins.input
    menu.run_live = fake_run
    builtins.input = lambda prompt="": next(answers)
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            menu.action_link()
    finally:
        menu.run_live, builtins.input = saved_run, saved_input

    assert calls[0][0] == "fetch", calls
    assert "--channel" not in calls[0], calls[0]
    assert calls[0][-4:] == ["--start", "02:00:00", "--end", "02:05:00"], calls[0]
    assert calls[1] == [
        "clip",
        "--file",
        r"C:\videos\exact-download.mp4",
        "--channel",
        "stream-test",
        "--style",
        "reel",
    ], calls[1]
    text = out.getvalue()
    assert "exact-download.mp4" in text, text
    assert "clip1.mp4" in text and "clip2.mp4" in text, text
    return "link flow takes only a URL, derives the channel, then clips the exact returned file"


def check_menu_file_path():
    import builtins
    import subprocess

    import menu

    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "my video.mp4"
        source.write_bytes(b"x")
        calls = []

        def fake_run(args):
            calls.append(list(args))
            return subprocess.CompletedProcess(
                args, 0, json.dumps([{"file": str(Path(tmp) / "clip1.mp4")}]), ""
            )

        answers = iter([f'  "{source}"  ', "stream-test", "Y", "", ""])
        saved_run, saved_input = menu.run_live, builtins.input
        menu.run_live = fake_run
        builtins.input = lambda prompt="": next(answers)
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                menu.action_file()
        finally:
            menu.run_live, builtins.input = saved_run, saved_input

    assert calls == [
        [
            "clip",
            "--file",
            str(source),
            "--channel",
            "stream-test",
            "--style",
            "reel",
        ]
    ], calls
    return "a pasted or dragged file path has its surrounding quotes stripped"


def check_menu_upload_templates():
    import builtins
    import subprocess

    import menu

    clip = Path("clip1.mp4")
    calls = []

    def fake_run(args):
        calls.append(list(args))
        return subprocess.CompletedProcess(args, 0, "https://youtube.com/shorts/x", "")

    saved = (
        menu.out_clips,
        menu.upload_templates,
        menu.run_live,
        builtins.input,
    )
    menu.out_clips = lambda: [clip]
    menu.upload_templates = lambda: [
        {"name": "YT Private", "platform": "youtube", "privacy": "private"}
    ]
    menu.run_live = fake_run
    answers = iter(["1", "1"])
    builtins.input = lambda prompt="": next(answers)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            menu.action_upload()
    finally:
        (
            menu.out_clips,
            menu.upload_templates,
            menu.run_live,
            builtins.input,
        ) = saved

    assert calls == [
        ["upload", "--file", str(clip), "--template", "YT Private"]
    ], calls
    return "the upload menu lists templates + clips and uploads the chosen pair"


def check_menu_loop():
    import builtins

    import menu

    saved_rich, saved_clear, saved_input, saved_title = (
        menu.rich_supported,
        menu.clear_screen,
        builtins.input,
        menu.set_title,
    )
    menu.rich_supported = lambda: False
    menu.clear_screen = lambda rich: None
    menu.set_title = lambda: None
    builtins.input = lambda prompt="": "0"
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            code = menu.main()
    finally:
        menu.rich_supported, menu.clear_screen, builtins.input, menu.set_title = (
            saved_rich,
            saved_clear,
            saved_input,
            saved_title,
        )
    assert code == 0, code
    text = out.getvalue()
    assert "A U T O   S H O R T S   S T U D I O" in text, text
    assert "[1] Make clips from a LINK" in text, text
    assert "\x1b[" not in text, text
    return "the menu redraws the ASCII logo and exits cleanly on 0"


def _chat_traffic(spikes: dict | None = None, baseline: int = 20, buckets: int = 40) -> list[tuple[float, float]]:
    """Synthetic chat: `baseline` messages per 10s bucket, overridden by bucket start."""
    spikes = spikes or {}
    entries: list[tuple[float, float]] = []
    for index in range(buckets):
        start = index * 10.0
        count = int(spikes.get(start, baseline))
        gap = 10.0 / max(1, count)
        entries.extend((start + i * gap, 1.0) for i in range(count))
    return entries


def check_livehunt_spike_detection():
    from . import livehunt

    entries = _chat_traffic({300: 80}, baseline=20, buckets=40)
    spikes = livehunt.detect(entries)
    assert len(spikes) == 1, spikes
    spike = spikes[0]
    assert abs(spike["time_seconds"] - 305.0) <= 10.0, spike
    assert abs(spike["rate_multiple"] - 4.0) <= 0.01, spike
    assert spike["message_count"] == 80, spike
    return "a 4x chat spike is detected; baseline traffic is ignored"


def check_livehunt_spike_spacing():
    from . import livehunt

    close = livehunt.detect(_chat_traffic({300: 80, 330: 80}, buckets=45))
    assert len(close) == 1, close
    apart = livehunt.detect(_chat_traffic({300: 80, 390: 80}, buckets=50))
    assert len(apart) == 2, apart
    assert abs(apart[1]["time_seconds"] - apart[0]["time_seconds"]) >= 60.0, apart
    return "spikes within 60s are merged; spikes 90s apart are both kept"


def check_livehunt_not_live():
    from . import livehunt

    with tempfile.TemporaryDirectory() as tmp:
        cfg = _queue_cfg(tmp)
        saved = livehunt._metadata
        livehunt._metadata = lambda url, cookies="": {
            "id": "OLDVIDEO1", "is_live": False, "live_status": "not_live", "title": "old"
        }
        try:
            try:
                livehunt.hunt(cfg, "https://youtu.be/OLDVIDEO1")
                raise AssertionError("expected a HuntError")
            except livehunt.HuntError as exc:
                assert "not live" in str(exc).lower(), exc
        finally:
            livehunt._metadata = saved
    return "a finished video is refused with a clear message"


def check_livehunt_session_resume():
    from . import livehunt

    with tempfile.TemporaryDirectory() as tmp:
        cfg = _queue_cfg(tmp)
        sid = "liveRESUME1"
        folder = Path(tmp) / "livehunt" / sid
        folder.mkdir(parents=True)
        existing = [
            {"time_seconds": 305.0, "rate_multiple": 4.0, "message_count": 80,
             "timestamp_utc": "2026-01-01T00:00:00+00:00"},
            {"time_seconds": 605.0, "rate_multiple": 4.0, "message_count": 80,
             "timestamp_utc": "2026-01-01T00:00:00+00:00"},
        ]
        (folder / "session.json").write_text(
            json.dumps({
                "stream_id": sid,
                "stream_url": "https://youtu.be/liveRESUME1",
                "channel": "stream-test",
                "title": "Live",
                "started_at": "2026-01-01T00:00:00+00:00",
                "ended_at": None,
                "spikes": existing,
                "clips_made": 0,
            }),
            encoding="utf-8",
        )
        (folder / "spikes.json").write_text(json.dumps(existing), encoding="utf-8")

        loaded: list[dict] = []

        def fake_monitor(url, detector, root, cookies="", meta=None, stop_after=0):
            loaded.extend(dict(spike) for spike in detector.spikes)
            for when, weight in _chat_traffic({300: 80, 600: 80}, buckets=70):
                detector.add(when, weight)
            detector.flush()
            return "ended"

        saved = (livehunt._metadata, livehunt._monitor, livehunt._ask_yes)
        livehunt._metadata = lambda url, cookies="": {
            "id": sid, "is_live": True, "live_status": "is_live",
            "title": "Live", "channel": "stream-test",
        }
        livehunt._monitor = fake_monitor
        livehunt._ask_yes = lambda question: False
        try:
            result = livehunt.hunt(cfg, "https://youtu.be/liveRESUME1")
        finally:
            livehunt._metadata, livehunt._monitor, livehunt._ask_yes = saved

        assert len(loaded) == 2, loaded
        assert [spike["time_seconds"] for spike in result["spikes"]] == [305.0, 605.0], result["spikes"]
        on_disk = json.loads((folder / "session.json").read_text(encoding="utf-8"))
        assert len(on_disk["spikes"]) == 2, on_disk
    return "an interrupted hunt resumes from the saved session"


class _ChatItem:
    """A pytchat item: only the fields livehunt reads."""

    def __init__(self, kind, timestamp_ms, amount=0.0, sponsor=False):
        self.type = kind
        self.timestamp = timestamp_ms
        self.amountValue = amount
        self.author = types.SimpleNamespace(isChatSponsor=sponsor)
        self.message = "SECRET CHAT TEXT"


class _Batch:
    def __init__(self, items):
        self._items = items

    def sync_items(self):
        return iter(self._items)


def _pytchat_stub(items_by_call, calls):
    import sys
    import types as _types

    module = _types.ModuleType("pytchat")

    class Chat:
        def __init__(self):
            self._left = list(items_by_call)

        def is_alive(self):
            return bool(self._left)

        def get(self):
            return _Batch(self._left.pop(0) if self._left else [])

        def terminate(self):
            calls.append("terminate")
            self._left = []

    def create(video_id, **kwargs):
        calls.append(("create", video_id))
        return Chat()

    module.create = create
    sys.modules["pytchat"] = module
    return module


def check_livehunt_pytchat_monitor():
    import sys

    from . import livehunt

    # Two baseline minutes, a 4x spike, then the stream ends.
    base_start = 1_700_000_000_000
    items = []
    for i in range(120):
        items.append(_ChatItem("textMessage", base_start + i * 1000))
    for i in range(80):
        items.append(_ChatItem("textMessage", base_start + 120_000 + i * 100))
    items.append(_ChatItem("superChat", base_start + 121_000, amount=50.0))
    items.append(_ChatItem("newSponsor", base_start + 121_500, sponsor=True))

    calls = []
    chunks = [items[:60], items[60:], []]
    saved_module = sys.modules.get("pytchat")
    _pytchat_stub(chunks, calls)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            detector = livehunt.SpikeDetector()
            meta = {"release_timestamp": base_start / 1000.0}
            result = livehunt._monitor(
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ", detector, root, "", meta
            )
            assert result == "ended", result
            assert detector.spikes, "expected a spike from the burst"
            spike = detector.spikes[0]
            assert abs(spike["time_seconds"] - 125.0) <= 12.0, spike
            assert spike["rate_multiple"] >= 3.0, spike

            saved = (root / "spikes.json").read_text(encoding="utf-8")
            assert "SECRET CHAT TEXT" not in saved, saved
    finally:
        if saved_module is None:
            sys.modules.pop("pytchat", None)
        else:
            sys.modules["pytchat"] = saved_module

    assert ("create", "dQw4w9WgXcQ") in calls, calls
    assert calls[-1] == "terminate", calls
    return "pytchat drives the monitor: spike found, no chat text stored, chat terminated"


def _two_bursts() -> list:
    """Baseline chat with two separate spikes, ~90s apart."""
    base_start = 1_700_000_000_000
    items = []
    for i in range(120):
        items.append(_ChatItem("textMessage", base_start + i * 1000))
    for i in range(40):
        items.append(_ChatItem("textMessage", base_start + 120_000 + i * 200))
    for i in range(60):
        items.append(_ChatItem("textMessage", base_start + 210_000 + i * 150))
    for i in range(40):
        items.append(_ChatItem("textMessage", base_start + 300_000 + i * 1000))
    return items


def check_livehunt_stop_after():
    import sys

    from . import livehunt

    items = _two_bursts()
    base_start = 1_700_000_000_000
    calls = []
    saved_module = sys.modules.get("pytchat")
    # One item per poll, so the monitor can stop between buckets.
    _pytchat_stub([items[i : i + 1] for i in range(len(items))] + [[]], calls)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            detector = livehunt.SpikeDetector()
            meta = {"release_timestamp": base_start / 1000.0}
            result = livehunt._monitor(
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                detector,
                root,
                "",
                meta,
                stop_after=1,
            )
            assert result == "stopped", result
            assert len(detector.spikes) == 1, detector.spikes
            # Stopping early must still persist what was found.
            on_disk = json.loads((root / "spikes.json").read_text(encoding="utf-8"))
            assert len(on_disk) == 1, on_disk
            assert calls[-1] == "terminate", calls

            # Default 0 means no limit: the whole stream is watched.
            calls.clear()
            _pytchat_stub([items[i : i + 1] for i in range(len(items))] + [[]], calls)
            detector = livehunt.SpikeDetector()
            result = livehunt._monitor(
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ", detector, root, "", meta
            )
            assert result == "ended", result
            assert len(detector.spikes) == 2, detector.spikes
    finally:
        if saved_module is None:
            sys.modules.pop("pytchat", None)
        else:
            sys.modules["pytchat"] = saved_module
    return "--stop-after N ends the hunt at N spikes; 0 watches to the end"


def check_livehunt_top():
    from . import livehunt

    spikes = [
        {"time_seconds": 30.0, "rate_multiple": 3.2, "message_count": 40},
        {"time_seconds": 100.0, "rate_multiple": 5.5, "message_count": 70},
        {"time_seconds": 200.0, "rate_multiple": 4.1, "message_count": 55},
        {"time_seconds": 300.0, "rate_multiple": 4.1, "message_count": 90},
    ]
    # 0 means "all", in the original time order.
    assert livehunt.top_spikes(spikes, 0) == spikes
    assert livehunt.top_spikes(spikes) == spikes

    kept = livehunt.top_spikes(spikes, 2)
    assert [s["time_seconds"] for s in kept] == [100.0, 300.0], kept

    # Equal rates break the tie on the higher message count.
    tied = [
        {"time_seconds": 10.0, "rate_multiple": 4.0, "message_count": 20},
        {"time_seconds": 20.0, "rate_multiple": 4.0, "message_count": 80},
    ]
    assert [
        s["time_seconds"] for s in livehunt.top_spikes(tied, 1)
    ] == [20.0], livehunt.top_spikes(tied, 1)

    # Asking for more than there are keeps everything.
    assert livehunt.top_spikes(spikes, 99) == spikes
    return "--top keeps the strongest N by rate, ties by message count; 0 keeps all"


def check_livehunt_top_clips_only_selected():
    from . import livehunt

    spikes = [
        {"time_seconds": 30.0, "rate_multiple": 3.2, "message_count": 40},
        {"time_seconds": 100.0, "rate_multiple": 5.5, "message_count": 70},
        {"time_seconds": 200.0, "rate_multiple": 4.1, "message_count": 55},
    ]
    clipped: list[list[float]] = []
    saved = (livehunt._metadata, livehunt._monitor, livehunt._clip_all)
    livehunt._metadata = lambda url, cookies="": {
        "id": "liveTOP0001",
        "is_live": True,
        "live_status": "is_live",
        "title": "Live",
        "channel": "stream-test",
    }

    def fake_monitor(url, detector, root, cookies="", meta=None, stop_after=0):
        for spike in spikes:
            detector.spikes.append(dict(spike))
        return "ended"

    def fake_clip(cfg, url, channel, chosen, cookies=""):
        clipped.append([float(s["time_seconds"]) for s in chosen])
        return len(chosen)

    livehunt._monitor = fake_monitor
    livehunt._clip_all = fake_clip
    try:
        with tempfile.TemporaryDirectory() as tmp:
            livehunt.hunt(
                _queue_cfg(tmp), "https://youtu.be/liveTOP0001", auto_clip=True, top=1
            )
        with tempfile.TemporaryDirectory() as tmp:
            livehunt.hunt(
                _queue_cfg(tmp), "https://youtu.be/liveTOP0001", auto_clip=True, top=0
            )
    finally:
        livehunt._metadata, livehunt._monitor, livehunt._clip_all = saved
    assert clipped[0] == [100.0], clipped
    assert clipped[1] == [30.0, 100.0, 200.0], clipped
    return "the clip step receives only the --top moments; 0 passes them all"


def check_livehunt_video_id():
    from . import livehunt

    cases = {
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ": "dQw4w9WgXcQ",
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=10s": "dQw4w9WgXcQ",
        "https://youtube.com/live/abcdefghijk": "abcdefghijk",
        "https://www.youtube.com/live/abcdefghijk?feature=share": "abcdefghijk",
        "https://youtu.be/dQw4w9WgXcQ": "dQw4w9WgXcQ",
        "https://www.youtube.com/embed/dQw4w9WgXcQ": "dQw4w9WgXcQ",
    }
    for url, expected in cases.items():
        assert livehunt.video_id(url) == expected, (url, livehunt.video_id(url))
    try:
        livehunt.video_id("https://example.com/not-a-video")
        raise AssertionError("expected a HuntError for an unreadable link")
    except livehunt.HuntError as exc:
        assert "video id" in str(exc).lower(), exc
    return "watch, /live/, youtu.be and embed links all yield the 11-char id"


def check_livehunt_time_offset():
    from . import livehunt

    started_at = 1_700_000_000.0
    item = _ChatItem("textMessage", 1_700_000_125_000)
    assert livehunt.stream_start({"release_timestamp": int(started_at)}) == started_at
    assert livehunt.stream_start({"timestamp": int(started_at)}) == started_at
    assert livehunt.stream_start({}) is None

    # Epoch milliseconds become seconds since the stream started.
    assert livehunt._message_seconds(item, started_at, 0.0) == 125.0
    assert livehunt._message_seconds(
        _ChatItem("textMessage", 1_700_000_000_000), started_at, 0.0
    ) == 0.0
    # A message older than the recorded start never goes negative.
    assert livehunt._message_seconds(
        _ChatItem("textMessage", 1_699_999_000_000), started_at, 0.0
    ) == 0.0

    # Without a start time it falls back to the monitor clock.
    monitor = 100.0
    saved_monotonic = livehunt.time.monotonic
    livehunt.time.monotonic = lambda: monitor + 42.0
    try:
        assert livehunt._message_seconds(item, None, monitor) == 42.0
    finally:
        livehunt.time.monotonic = saved_monotonic
    return "chat epochs convert to stream-relative seconds; no start time falls back"


def check_livehunt_menu_cookies():
    import builtins
    import subprocess

    import menu

    calls = []

    def fake_run(args):
        calls.append(list(args))
        return subprocess.CompletedProcess(args, 0, "", "")

    saved = (menu._cfg, menu.run_live, builtins.input, menu.show_failure)
    menu.run_live = fake_run
    menu.show_failure = lambda proc: None
    answers = iter(["https://youtu.be/live1", "Y", ""])
    builtins.input = lambda prompt="": next(answers)
    try:
        menu._cfg = lambda: _Cfg({"fetch": {"cookies_from_browser": "firefox"}})
        with contextlib.redirect_stdout(io.StringIO()):
            menu.action_livehunt()
        assert calls == [
            [
                "livehunt",
                "--url",
                "https://youtu.be/live1",
                "--auto-clip",
                "--cookies-from-browser",
                "firefox",
            ]
        ], calls

        calls.clear()
        answers = iter(["https://youtu.be/live2", "n", ""])
        builtins.input = lambda prompt="": next(answers)
        menu._cfg = lambda: _Cfg({"fetch": {"cookies_from_browser": ""}})
        with contextlib.redirect_stdout(io.StringIO()):
            menu.action_livehunt()
        assert calls == [["livehunt", "--url", "https://youtu.be/live2"]], calls
        assert not any("--cookies-from-browser" in call for call in calls), calls
    finally:
        menu._cfg, menu.run_live, builtins.input, menu.show_failure = saved
    return "menu option 8 passes the configured browser and omits the flag when empty"


def check_livehunt_menu_limits():
    import builtins
    import subprocess

    import menu

    calls = []

    def fake_run(args):
        calls.append(list(args))
        return subprocess.CompletedProcess(args, 0, "", "")

    saved = (menu._cfg, menu.run_live, builtins.input, menu.show_failure)
    menu.run_live = fake_run
    menu.show_failure = lambda proc: None
    menu._cfg = lambda: _Cfg({"fetch": {"cookies_from_browser": ""}})
    try:
        answers = iter(["https://youtu.be/live3", "Y", "5"])
        builtins.input = lambda prompt="": next(answers)
        with contextlib.redirect_stdout(io.StringIO()):
            menu.action_livehunt()
        assert calls == [
            [
                "livehunt",
                "--url",
                "https://youtu.be/live3",
                "--auto-clip",
                "--stop-after",
                "5",
                "--top",
                "5",
            ]
        ], calls

        # A blank answer means no limit, so neither flag is passed.
        calls.clear()
        answers = iter(["https://youtu.be/live4", "Y", ""])
        builtins.input = lambda prompt="": next(answers)
        with contextlib.redirect_stdout(io.StringIO()):
            menu.action_livehunt()
        assert calls == [
            ["livehunt", "--url", "https://youtu.be/live4", "--auto-clip"]
        ], calls
    finally:
        menu._cfg, menu.run_live, builtins.input, menu.show_failure = saved
    return "menu option 8 asks for a moment limit and passes it as --stop-after/--top"


def check_livehunt_menu_option():
    import menu

    assert "8" in menu._HANDLERS, sorted(menu._HANDLERS)
    assert menu._HANDLERS["8"] is menu.action_livehunt
    panel = menu.render_panel(False)
    assert "Live Hunt" in panel, panel
    keys = [key for key, _, _ in menu.MENU_ITEMS]
    assert keys.index("8") < keys.index("0"), keys
    return "menu option 8 launches Live Hunt"


CHECKS: list[tuple[str, object]] = [
    ("llm model chain", check_llm_chain),
    ("llm cooldown", check_llm_cooldown),
    ("llm timeout is not retried", check_post_timeout_not_retried),
    ("llm 5xx retried once", check_post_retries_5xx_once),
    ("llm bad key fails fast", check_post_does_not_retry_401),
    ("llm fallback on 503", check_chat_falls_back),
    ("llm no fallback on 401", check_chat_stops_on_auth_error),
    ("llm probe hints", check_probe_notes),
    ("chat replay json lines", check_livechat_json_lines),
    ("studio keeps picked moments", check_fill_moments),
    ("live stream window", check_live_window),
    ("livehunt joins midway", check_livehunt_joins_midway),
    ("livehunt clips a running stream", check_livehunt_clips_running_stream),
    ("make upload is counted", check_make_upload_is_counted),
    ("download reuse and cleanup", check_download_reuse_and_cleanup),
    ("auto channel list", check_auto_channels),
    ("auto finds new videos", check_auto_discovers_new),
    ("auto run", check_auto_run),
    ("auto pasted links", check_auto_links),
    ("auto youtube connection", check_auto_youtube),
    ("heat graph and moments", check_heat_moments),
    ("clip editor", check_clip_editor),
    ("cover maker", check_cover_maker),
    ("free up space", check_free_up_space),
    ("before you post", check_before_you_post),
    ("vidiq metadata", check_vidiq),
    ("b-roll pixabay picker", check_pixabay_picker),
    ("b-roll without keys", check_no_keys_means_no_network),
    ("script validation", check_script_validation),
    ("caption timing", check_captions),
    ("caption style", check_caption_style),
    ("caption position", check_caption_position),
    ("caption two lines", check_caption_two_lines),
    ("youtube request body", check_upload_body),
    ("youtube error hints", check_upload_error_hints),
    ("google sign-in hints", check_signin_error_hints),
    ("upload records sidecar", check_upload_records_sidecar),
    ("upload templates", check_upload_templates),
    ("look template save/list/show", check_look_template_save_list_show),
    ("look template applies for one run", check_look_template_clip_one_run),
    ("look template ignores other keys", check_look_template_ignores_other_keys),
    ("look template bad names", check_look_template_bad_names),
    ("clip moment picker", check_clip_starts),
    ("clip sentence snap", check_sentence_snap),
    ("clip transcription probe", check_transcribe_probe),
    ("clip hook", check_hook),
    ("clip hook + credit ass", check_hook_credit_ass),
    ("clip credit metadata", check_clip_credit_meta),
    ("clip allow-list lookup", check_sources_lookup),
    ("clip unknown channel allowed", check_sources_unknown),
    ("clip 20-60s window", check_clip_window),
    ("clip facecam box", check_clip_facecam),
    ("clip layouts", check_clip_layouts),
    ("card layout", check_card_layout),
    ("layout preview", check_layout_preview),
    ("clip style flag", check_style_flag),
    ("clip split geometry", check_split_geometry),
    ("clip facecam scoring", check_facecam_scoring),
    ("clip metadata fallback", check_clip_meta_fallback),
    ("moments timestamps", check_moment_timestamps),
    ("moments planning", check_moment_planning),
    ("moments loudness fallback", check_moment_fallback),
    ("chat replay parsing", check_livechat_parse),
    ("chat-centred moments", check_chat_moments),
    ("fetch live-chat args", check_fetch_chat_args),
    ("moments chat stub", check_moment_chat_stub),
    ("moments transcript windows", check_transcript_windows),
    ("moments transcript cache", check_transcript_cache),
    ("transcribe settings", check_transcribe_settings),
    ("translit to roman", check_translit),
    ("whisper transcribes, never translates", check_transcribe_mocked_whisper),
    ("clip prompts keep language", check_clip_prompt_language),
    ("game footage filter", check_game_filter),
    ("game skip override", check_game_skip_override),
    ("clip no-game-check flag", check_clip_no_game_check_flag),
    ("menu no-game-check", check_menu_no_game_check),
    ("clip hook flag", check_clip_hook_flag),
    ("clip relative path flags", check_clip_relative_paths),
    ("render absolute ffmpeg inputs", check_render_absolute_inputs),
    ("caption script font", check_caption_script_font),
    ("caption fill gaps", check_caption_fill_gaps),
    ("caption coverage", check_caption_coverage),
    ("rerender id lookup", check_rerender_id_lookup),
    ("rerender missing sidecar fields", check_rerender_missing_fields),
    ("rerender style template", check_rerender_style),
    ("rerender look template", check_rerender_template_applies),
    ("rerender flags beat template", check_rerender_template_flags_win),
    ("hook box stays in frame", check_hook_box_inside_frame),
    ("LUT grading", check_lut_grading),
    ("trim clip sidecar", check_trim_clip),
    ("menu preview and trim", check_menu_preview_trim),
    ("rerender makes no network call", check_rerender_no_network),
    ("publish quota guard", check_publish_quota_guard),
    ("publish youtube api is mocked", check_publish_mocked_api),
    ("publish instagram reel", check_instagram_reel),
    ("studio publication receipts", check_studio_publication),
    ("fetch url/channel mismatch", check_fetch_url_mismatch),
    ("fetch link-only derives channel", check_fetch_link_only),
    ("fetch live stream + length cap", check_fetch_live_and_length),
    ("fetch saves metadata", check_fetch_metadata_saved),
    ("fetch caps quality at 1080p", check_fetch_format_cap),
    ("fetch channel_id is exact", check_fetch_channel_id),
    ("fetch range parsing", check_fetch_range_parsing),
    ("fetch range download args", check_fetch_range_args),
    ("fetch range caps the range", check_fetch_range_end_to_end),
    ("fetch range filename", check_fetch_range_filename),
    ("fetch browser cookies", check_fetch_cookies),
    ("fetch cookies cli override", check_fetch_cookies_cli),
    ("fetch cookie failures never leak", check_fetch_cookie_security),
    ("watermark geometry", check_watermark_geometry),
    ("watermark settings", check_watermark_settings),
    ("watermark ass layer", check_watermark_ass),
    ("sfx selection", check_sfx_selection),
    ("sfx peak moments", check_sfx_peaks),
    ("menu ascii fallback logo", check_menu_logo),
    ("menu logo bitmaps", check_menu_logo_bitmaps),
    ("menu plain look", check_menu_plain_look),
    ("menu link flow", check_menu_link_flow),
    ("menu unicode safe", check_menu_unicode_safe),
    ("menu dragged file path", check_menu_file_path),
    ("menu upload templates", check_menu_upload_templates),
    ("menu loop exits on 0", check_menu_loop),
    ("livehunt spike detection", check_livehunt_spike_detection),
    ("livehunt spike spacing", check_livehunt_spike_spacing),
    ("livehunt not-live refused", check_livehunt_not_live),
    ("livehunt session resume", check_livehunt_session_resume),
    ("livehunt pytchat monitor", check_livehunt_pytchat_monitor),
    ("livehunt video id", check_livehunt_video_id),
    ("livehunt time offset", check_livehunt_time_offset),
    ("livehunt stop-after", check_livehunt_stop_after),
    ("livehunt top", check_livehunt_top),
    ("livehunt top clips only selected", check_livehunt_top_clips_only_selected),
    ("livehunt menu option", check_livehunt_menu_option),
    ("livehunt menu cookies", check_livehunt_menu_cookies),
    ("livehunt menu limits", check_livehunt_menu_limits),
]


def run(verbose: bool = True) -> int:
    """Run every check. Returns the number of failures."""
    failures = 0
    # The checks mock the network, but the LLM client still wants a key to be set.
    saved_key = os.environ.get("GEMINI_API_KEY")
    os.environ["GEMINI_API_KEY"] = "selftest-not-a-real-key"
    saved_wait = llm.POST_RETRY_WAIT
    llm.POST_RETRY_WAIT = 0  # no real sleeping inside the checks
    try:
        for name, fn in CHECKS:
            try:
                # Checks deliberately provoke failures, so their log lines would be
                # noise (and look like real problems). Only the verdict is printed.
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    detail = fn()
            except Exception as exc:  # noqa: BLE001 - a check must never abort the run
                failures += 1
                # The Windows console is cp1252; a check that fails on Devanagari
                # text must still report the failure instead of raising here.
                message = f"  {FAIL}  {name}  -> {type(exc).__name__}: {exc}"
                print(message.encode("ascii", "backslashreplace").decode("ascii"))
            else:
                if verbose:
                    print(f"  {PASS}  {name}  -> {detail}")
    finally:
        llm.POST_RETRY_WAIT = saved_wait
        if saved_key is None:
            os.environ.pop("GEMINI_API_KEY", None)
        else:
            os.environ["GEMINI_API_KEY"] = saved_key
    print(f"\n{len(CHECKS) - failures}/{len(CHECKS)} checks passed")
    return failures
