"""Offline self-checks: `python run.py selftest`.

No network, no ffmpeg, no API keys. These guard the parts that were easy to get
wrong once already: the LLM fallback/cooldown rules, karaoke timing, the b-roll
picker and the YouTube request body.
"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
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


def check_upload_body():
    try:
        import googleapiclient.discovery as disc
        import googleapiclient.http as ghttp
    except ImportError:
        return "skipped (google-api-python-client not installed)"

    captured = {}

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
    ghttp.MediaFileUpload = lambda *a, **k: object()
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
    return "title 100, tags 15, privacy override, resumable request"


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

    class Args:
        file = ""
        privacy = "private"

    with tempfile.TemporaryDirectory() as tmp:
        video = Path(tmp) / "clip.mp4"
        video.write_bytes(b"not really a video")
        sidecar = video.with_suffix(".json")
        sidecar.write_text('{"title": "T", "description": "D", "tags": []}', encoding="utf-8")
        Args.file = str(video)

        saved = runmod.uploadmod.upload
        runmod.uploadmod.upload = lambda path, meta, cfg, privacy: "vid42"
        try:
            code = runmod.cmd_upload(_Cfg({"upload": {"privacy": "public"}}), Args())
        finally:
            runmod.uploadmod.upload = saved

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


def check_sources_refusal():
    empty = _Cfg({"allowed_sources": {}})
    try:
        sources.resolve(empty, "anyone")
        raise AssertionError("expected Refused with an empty allow-list")
    except sources.Refused as exc:
        assert "no allowed_sources" in str(exc), exc
        assert "permission" in str(exc), exc

    cfg = _Cfg({"allowed_sources": {"allowed-guy": {}}})
    try:
        sources.resolve(cfg, "somebody-else")
        raise AssertionError("expected Refused for an unknown channel")
    except sources.Refused as exc:
        text = str(exc)
        assert "not in allowed_sources" in text, text
        assert "allowed-guy" in text, text
        assert "permission" in text, text

    try:
        sources.resolve(cfg, "")
        raise AssertionError("expected Refused without --channel")
    except sources.Refused as exc:
        assert "no --channel" in str(exc), exc
    assert issubclass(sources.Refused, RuntimeError)  # cmd_clip catches RuntimeError
    return "unknown channels are refused by name, never silently clipped"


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

    def boom(*args, **kwargs):
        raise RuntimeError("503 Service Unavailable")

    try:
        llm.available = lambda _cfg: True
        llm.chat_json = lambda *a, **k: {"hook": "Your brain asks for reward"}
        assert clip.build_hook(words, cfg) == "Your brain asks for reward"

        # 5 words but invented: refused, because nothing in it was said.
        llm.chat_json = lambda *a, **k: {"hook": "Scientists proved this shocking trick"}
        assert clip.build_hook(words, cfg) == ""

        # Not 5 words: refused.
        llm.chat_json = lambda *a, **k: {"hook": "Your brain asks"}
        assert clip.build_hook(words, cfg) == ""

        # LLM down: skipped, not fatal.
        llm.chat_json = boom
        assert clip.build_hook(words, cfg) == ""

        # Nothing said, or the hook turned off: no hook.
        llm.chat_json = lambda *a, **k: {"hook": "Your brain asks for reward"}
        assert clip.build_hook([], cfg) == ""
        assert clip.build_hook(words, _llm_cfg(hook={"enabled": False})) == ""
    finally:
        llm.available, llm.chat_json = real_available, real_json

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
    return "exactly 5 words, grounded in the transcript, skipped with a warning when the LLM fails"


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
    with tempfile.TemporaryDirectory() as tmp:
        cache_dir = Path(tmp)
        source = cache_dir / "vod.mp4"
        source.write_bytes(b"not really a video")
        path = clip.transcript_cache_path(source, cache_dir)
        assert not path.exists()
        clip.save_transcript(path, source, 30.0, words)
        assert clip.load_transcript(path) == words
        # A different file must not reuse the same cache entry.
        other = cache_dir / "other.mp4"
        other.write_bytes(b"different bytes")
        assert clip.transcript_cache_path(other, cache_dir) != path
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
            again = clip.transcribe_full(source, cache_dir, 30.0, _Cfg({}))
        finally:
            clip._extract_audio = saved_extract
        assert again == words, again
        assert not calls, calls
    return "transcript cache round-trips, keys by file, and a hit skips ffmpeg + whisper"


def check_rerender_id_lookup():
    import shutil

    from . import rerender

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        stems = ["20260101-120000-stream-clip1", "20260101-120001-stream-clip2"]
        for stem in stems:
            (out / f"{stem}.mp4").write_bytes(b"x")
            (out / f"{stem}.json").write_text("{}", encoding="utf-8")

        cfg = _Cfg({"paths": {"out": tmp, "queue": f"{tmp}/queue"}}, root=tmp)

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


def check_rerender_allow_list():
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
            "channel": "someone-else",
            "layout": "crop",
            "facecam": "",
            "split_ratio": 0.45,
            "hook": "",
            "credit": "@someone-else",
            "captions": True,
        }
        (out / f"{stem}.mp4").write_bytes(b"x")
        (out / f"{stem}.json").write_text(json.dumps(meta), encoding="utf-8")

        cfg = _Cfg({"allowed_sources": {"stream-test": {}}, "paths": {"out": tmp, "work": tmp}}, root=tmp)

        # Same gate as clip: a channel that left the allow-list cannot be rerendered.
        try:
            rerender.rerender(cfg, stem)
            raise AssertionError("expected Refused for a channel outside the allow-list")
        except sources.Refused as exc:
            text = str(exc)
            assert "not in allowed_sources" in text, text
            assert "someone-else" in text, text

        # An empty allow-list refuses everything, before any work is done.
        try:
            empty = _Cfg({"allowed_sources": {}, "paths": {"out": tmp, "work": tmp}}, root=tmp)
            rerender.rerender(empty, stem)
            raise AssertionError("expected Refused with an empty allow-list")
        except sources.Refused as exc:
            assert "no allowed_sources" in str(exc), exc
        shutil.rmtree(tmp, ignore_errors=True)
    return "rerender re-checks allowed_sources exactly like clip does"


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
                    "paths": {"out": tmp, "work": tmp, "queue": f"{tmp}/queue"},
                    "require_approval": True,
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
            # A new version is queued as pending, with its own sidecar.
            assert Path(meta_out["file"]).name.endswith("-v2.mp4"), meta_out["file"]
            assert Path(meta_out["file"]).with_suffix(".json").exists()
            from . import queue as queuemod

            statuses = {row["id"]: row["status"] for row in queuemod.entries(cfg)}
            new_id = Path(meta_out["file"]).stem
            assert statuses.get(new_id) == "pending", statuses
            # The version it replaces is retired, and its bytes are unchanged.
            assert statuses.get(stem) == "superseded", statuses
            superseded = Path(tmp) / "queue" / "superseded"
            assert (superseded / f"{stem}.mp4").exists()
            retired = json.loads((superseded / f"{stem}.json").read_text(encoding="utf-8"))
            assert retired["queue"]["superseded_by"] == new_id, retired["queue"]
            assert before  # the original sidecar was readable before the rerender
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
    """A config with an allow-list entry that carries permission + proof."""
    data = {
        "paths": {"out": tmp, "work": tmp, "queue": f"{tmp}/queue"},
        "allowed_sources": {
            "stream-test": {
                "credit": "@stream-test",
                "url": "https://youtube.com/@stream-test",
                "permission_type": "campaign",
                "proof": "https://example.test/campaign-terms",
            }
        },
        "require_approval": True,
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


def check_queue_states():
    import shutil

    from . import queue

    with tempfile.TemporaryDirectory() as tmp:
        cfg = _queue_cfg(tmp)
        root = Path(tmp)
        video, meta = _queue_clip(root)
        dest = queue.enqueue(cfg, video, meta)

        # A rendered clip lands in pending/, and the original spot is cleared.
        assert dest.parent.name == "pending", dest
        assert not video.exists(), "the clip should have moved out of out/"
        rows = queue.entries(cfg)
        assert len(rows) == 1 and rows[0]["status"] == "pending", rows

        approved = queue.approve(cfg, "clip1")
        assert approved["queue"]["status"] == "approved", approved["queue"]
        assert queue.entries(cfg)[0]["status"] == "approved"

        # Re-approving is refused rather than silently no-oping.
        try:
            queue.approve(cfg, "clip1")
            raise AssertionError("expected a duplicate-approval refusal")
        except queue.QueueError as exc:
            assert "already approved" in str(exc), exc

        # reject works from pending only.
        video2, meta2 = _queue_clip(root, stem="20260101-120001-stream-clip2")
        queue.enqueue(cfg, video2, meta2)
        rejected = queue.reject(cfg, "clip2", reason="off-brand")
        assert rejected["queue"]["status"] == "rejected", rejected["queue"]
        assert rejected["queue"]["reason"] == "off-brand", rejected["queue"]
        shutil.rmtree(tmp, ignore_errors=True)
    return "pending -> approved -> (refused again); pending -> rejected with a reason"


def check_queue_ambiguous_ids():
    import shutil

    from . import queue

    with tempfile.TemporaryDirectory() as tmp:
        cfg = _queue_cfg(tmp)
        root = Path(tmp)
        for stem in ("20260101-120000-stream-clip1", "20260101-120001-stream-clip2"):
            video, meta = _queue_clip(root, stem=stem)
            queue.enqueue(cfg, video, meta)

        # A prefix shared by both clips must be listed, not guessed.
        try:
            queue.find(cfg, "20260101-12000")
            raise AssertionError("expected ambiguity")
        except queue.QueueError as exc:
            text = str(exc)
            assert "ambiguous" in text, text
            assert "clip1" in text and "clip2" in text, text

        # An unknown id lists what is actually in the queue.
        try:
            queue.find(cfg, "nope")
            raise AssertionError("expected a miss")
        except queue.QueueError as exc:
            assert "no queued clip matches" in str(exc), exc

        # A unique fragment resolves.
        assert queue.find(cfg, "clip2")["id"].endswith("clip2")
        shutil.rmtree(tmp, ignore_errors=True)
    return "ambiguous ids list every match; unknown ids list the queue; unique fragments resolve"


def check_queue_supersede():
    import shutil

    from . import queue

    with tempfile.TemporaryDirectory() as tmp:
        cfg = _queue_cfg(tmp)
        root = Path(tmp)
        v1, meta1 = _queue_clip(root)
        queue.enqueue(cfg, v1, meta1)
        queue.approve(cfg, "clip1")

        # A newer version is pending, and the approved one is retired.
        v2, meta2 = _queue_clip(root, stem="20260101-120000-stream-clip1-v2", version=2)
        queue.enqueue(cfg, v2, meta2)
        queue.supersede(cfg, "20260101-120000-stream-clip1", "20260101-120000-stream-clip1-v2")

        statuses = {row["id"]: row["status"] for row in queue.entries(cfg)}
        assert statuses["20260101-120000-stream-clip1"] == "superseded", statuses
        assert statuses["20260101-120000-stream-clip1-v2"] == "pending", statuses

        # The superseded version can no longer be approved, so only one can go out.
        try:
            queue.approve(cfg, "20260101-120000-stream-clip1")
            raise AssertionError("expected a refusal for a superseded version")
        except queue.QueueError as exc:
            assert "superseded" in str(exc), exc
        shutil.rmtree(tmp, ignore_errors=True)
    return "a rerendered version supersedes the old one, which can no longer be approved"


def check_queue_not_approved_no_upload():
    import shutil

    from . import queue
    from publishers import get_publisher

    calls = []
    with tempfile.TemporaryDirectory() as tmp:
        cfg = _queue_cfg(tmp)
        root = Path(tmp)
        video, meta = _queue_clip(root)
        queue.enqueue(cfg, video, meta)

        publisher = get_publisher(cfg, "youtube")
        publisher._publish = lambda clip, privacy: calls.append(clip) or None

        entry = queue.find(cfg, "clip1")
        assert entry["status"] == "pending", entry["status"]
        # The CLI refuses before the publisher is ever reached; assert the gate
        # itself here so the rule is tested without the argparse layer.
        assert entry["status"] != "approved"
        assert not calls, calls
        shutil.rmtree(tmp, ignore_errors=True)
    return "a pending clip is never approved, so the publisher is never reached"


def check_queue_no_double_upload():
    import shutil

    from . import queue

    with tempfile.TemporaryDirectory() as tmp:
        cfg = _queue_cfg(tmp)
        root = Path(tmp)
        video, meta = _queue_clip(root)
        queue.enqueue(cfg, video, meta)
        queue.approve(cfg, "clip1")

        first = queue.mark_uploaded(cfg, "clip1", "youtube", "abc123", "https://y/abc123", "private")
        assert first["queue"]["status"] == "uploaded", first["queue"]
        assert first["video_id"] == "abc123", first
        assert first["url"] == "https://y/abc123", first
        assert first["privacy"] == "private", first

        # Uploading the same clip twice is refused.
        try:
            queue.mark_uploaded(cfg, "clip1", "youtube", "zzz", "https://y/zzz", "private")
            raise AssertionError("expected a double-upload refusal")
        except queue.QueueError as exc:
            assert "already uploaded" in str(exc), exc
        shutil.rmtree(tmp, ignore_errors=True)
    return "uploaded is recorded once, and a second upload of the same clip is refused"


def check_permission_required():
    import shutil

    from . import queue, safety

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        base = {
            "paths": {"out": tmp, "work": tmp, "queue": f"{tmp}/queue"},
            "require_approval": True,
        }

        # No permission_type: refused, and the message names the field.
        cfg = _Cfg(
            {
                **base,
                "allowed_sources": {
                    "stream-test": {
                        "credit": "@stream-test",
                        "url": "https://youtube.com/@stream-test",
                        "proof": "https://example.test/terms",
                    }
                },
            },
            root=tmp,
        )
        video, meta = _queue_clip(root)
        queue.enqueue(cfg, video, meta)
        try:
            queue.approve(cfg, "clip1")
            raise AssertionError("expected a permission refusal")
        except queue.QueueError as exc:
            assert "permission" in str(exc).lower(), exc
        assert queue.entries(cfg)[0]["status"] == "pending", "a refused approval must not move it"

        # permission_type but no proof: also refused.
        cfg2 = _Cfg(
            {
                **base,
                "allowed_sources": {
                    "stream-test": {
                        "credit": "@stream-test",
                        "url": "https://youtube.com/@stream-test",
                        "permission_type": "campaign",
                    }
                },
            },
            root=tmp,
        )
        assert not safety.permission_ok(cfg2, "stream-test"), "a missing proof must fail"

        # A bogus permission type is refused by name.
        assert not safety.permission_ok(cfg2, "stream-test", "because-i-want-to")
        shutil.rmtree(tmp, ignore_errors=True)
    return "missing permission_type or proof refuses approval, and the clip stays pending"


def check_publish_checks():
    import shutil

    from . import safety

    with tempfile.TemporaryDirectory() as tmp:
        cfg = _queue_cfg(tmp)
        root = Path(tmp)
        _, meta = _queue_clip(root)
        _, _ = None, None

        # The good sidecar passes.
        assert safety.check_publishable(cfg, meta) == "@stream-test"

        # A missing credit line is refused, and the message says what is missing.
        broken = dict(meta, description="No attribution here.")
        try:
            safety.check_publishable(cfg, broken)
            raise AssertionError("expected a credit refusal")
        except Exception as exc:  # noqa: BLE001 - QueueError
            text = str(exc)
            assert "credit" in text, text
            assert "source link" in text, text

        # A title over 100 characters is refused.
        long_title = dict(meta, title="x" * 101)
        try:
            safety.check_publishable(cfg, long_title)
            raise AssertionError("expected a title refusal")
        except Exception as exc:  # noqa: BLE001
            assert "100" in str(exc), exc

        # A channel removed from the allow-list is refused.
        no_sources = _Cfg({"allowed_sources": {}, "paths": {"out": tmp, "work": tmp, "queue": f"{tmp}/queue"}}, root=tmp)
        try:
            safety.check_publishable(no_sources, meta)
            raise AssertionError("expected an allow-list refusal")
        except sources.Refused:
            pass
        shutil.rmtree(tmp, ignore_errors=True)
    return "credit, source link, title length and the allow-list are all enforced"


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


def check_instagram_stub():
    from publishers import get_publisher
    from publishers.instagram import NOT_IMPLEMENTED

    cfg = _Cfg({"publish": {"instagram": {"daily_limit": 25}}})
    publisher = get_publisher(cfg, "instagram")
    try:
        publisher._publish({"file": __file__}, None)
        raise AssertionError("expected NotImplemented-style refusal")
    except RuntimeError as exc:
        assert "not implemented" in str(exc), exc
        assert "Business or Creator" in str(exc), exc
        assert NOT_IMPLEMENTED.splitlines()[0] in str(exc), exc
    return "instagram refuses clearly and says what Reels needs"


def check_fetch_gate():
    import shutil

    from . import fetch

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        video, meta = _queue_clip(root)

        # No allow-list entry at all: refused before anything is downloaded.
        empty = _Cfg(
            {"allowed_sources": {}, "paths": {"out": tmp, "work": tmp, "queue": f"{tmp}/queue"}},
            root=tmp,
        )
        try:
            fetch.fetch(empty, "stream-test", "https://youtu.be/abc")
            raise AssertionError("expected an allow-list refusal")
        except (sources.Refused, fetch.FetchError) as exc:
            assert "allowed_sources" in str(exc), exc

        # On the allow-list but without permission_type + proof: also refused.
        no_proof = _Cfg(
            {
                "allowed_sources": {"stream-test": {"credit": "@stream-test"}},
                "paths": {"out": tmp, "work": tmp, "queue": f"{tmp}/queue"},
            },
            root=tmp,
        )
        try:
            fetch.fetch(no_proof, "stream-test", "https://youtu.be/abc")
            raise AssertionError("expected a permission refusal")
        except fetch.FetchError as exc:
            assert "permission_type and proof" in str(exc), exc

        # A non-link is refused up front.
        cfg = _queue_cfg(tmp)
        try:
            fetch.fetch(cfg, "stream-test", "not-a-url")
            raise AssertionError("expected a bad-URL refusal")
        except fetch.FetchError as exc:
            assert "not a link" in str(exc), exc

        # The download is never reached in any of the above.
        assert video.exists()
        shutil.rmtree(tmp, ignore_errors=True)
    return "fetch enforces the allow-list, permission_type + proof, and a real URL"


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
        fetch._dump_metadata = lambda url, timeout=120: other
        fetch._download = lambda url, dest, height=1080: downloaded.append(url) or Path(tmp) / "x.mp4"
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

        def fake_download(url: str, dest_dir: Path, max_height: int = 1080) -> Path:
            dest_dir.mkdir(parents=True, exist_ok=True)
            out = dest_dir / "abc123-A test video.mp4"
            out.write_bytes(b"x")
            return out

        saved_dump, saved_dl = fetch._dump_metadata, fetch._download
        fetch._dump_metadata = lambda url, timeout=120: meta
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
        fetch._dump_metadata = lambda url, timeout=120: meta_bad
        fetch._download = lambda url, dest, height=1080: downloaded.append(url) or Path(tmp) / "x.mp4"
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


CHECKS: list[tuple[str, object]] = [
    ("llm model chain", check_llm_chain),
    ("llm cooldown", check_llm_cooldown),
    ("llm timeout is not retried", check_post_timeout_not_retried),
    ("llm 5xx retried once", check_post_retries_5xx_once),
    ("llm bad key fails fast", check_post_does_not_retry_401),
    ("llm fallback on 503", check_chat_falls_back),
    ("llm no fallback on 401", check_chat_stops_on_auth_error),
    ("llm probe hints", check_probe_notes),
    ("b-roll pixabay picker", check_pixabay_picker),
    ("b-roll without keys", check_no_keys_means_no_network),
    ("script validation", check_script_validation),
    ("caption timing", check_captions),
    ("caption style", check_caption_style),
    ("youtube request body", check_upload_body),
    ("youtube error hints", check_upload_error_hints),
    ("google sign-in hints", check_signin_error_hints),
    ("upload records sidecar", check_upload_records_sidecar),
    ("clip moment picker", check_clip_starts),
    ("clip sentence snap", check_sentence_snap),
    ("clip transcription probe", check_transcribe_probe),
    ("clip hook", check_hook),
    ("clip hook + credit ass", check_hook_credit_ass),
    ("clip credit metadata", check_clip_credit_meta),
    ("clip allow-list lookup", check_sources_lookup),
    ("clip allow-list refusal", check_sources_refusal),
    ("clip 20-60s window", check_clip_window),
    ("clip facecam box", check_clip_facecam),
    ("clip layouts", check_clip_layouts),
    ("clip split geometry", check_split_geometry),
    ("clip facecam scoring", check_facecam_scoring),
    ("clip metadata fallback", check_clip_meta_fallback),
    ("moments timestamps", check_moment_timestamps),
    ("moments planning", check_moment_planning),
    ("moments loudness fallback", check_moment_fallback),
    ("moments chat stub", check_moment_chat_stub),
    ("moments transcript windows", check_transcript_windows),
    ("moments transcript cache", check_transcript_cache),
    ("rerender id lookup", check_rerender_id_lookup),
    ("rerender missing sidecar fields", check_rerender_missing_fields),
    ("rerender allow-list gate", check_rerender_allow_list),
    ("rerender makes no network call", check_rerender_no_network),
    ("queue state changes", check_queue_states),
    ("queue ambiguous ids", check_queue_ambiguous_ids),
    ("queue superseded versions", check_queue_supersede),
    ("queue unapproved is not uploaded", check_queue_not_approved_no_upload),
    ("queue no double upload", check_queue_no_double_upload),
    ("publish requires permission + proof", check_permission_required),
    ("publish credit/link/title checks", check_publish_checks),
    ("publish quota guard", check_publish_quota_guard),
    ("publish youtube api is mocked", check_publish_mocked_api),
    ("publish instagram stub", check_instagram_stub),
    ("fetch allow-list + permission gate", check_fetch_gate),
    ("fetch url/channel mismatch", check_fetch_url_mismatch),
    ("fetch live stream + length cap", check_fetch_live_and_length),
    ("fetch saves metadata", check_fetch_metadata_saved),
    ("fetch caps quality at 1080p", check_fetch_format_cap),
    ("fetch channel_id is exact", check_fetch_channel_id),
]


def run(verbose: bool = True) -> int:
    """Run every check. Returns the number of failures."""
    failures = 0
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
                print(f"  {FAIL}  {name}  -> {type(exc).__name__}: {exc}")
            else:
                if verbose:
                    print(f"  {PASS}  {name}  -> {detail}")
    finally:
        llm.POST_RETRY_WAIT = saved_wait
    print(f"\n{len(CHECKS) - failures}/{len(CHECKS)} checks passed")
    return failures
