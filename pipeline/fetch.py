"""Fetch a video from a link, but only from a channel you are allowed to clip.

The order of operations is the point of this module:

1. the channel must be in `allowed_sources` **with permission_type and proof** -
   the same gate `clip` uses, checked before anything is downloaded;
2. the link's metadata is read with `yt-dlp --dump-json` *before* any bytes are
   fetched, and the uploader must match the channel you named. A link to somebody
   else's video is refused here, not after a 2 GB download;
3. live streams still running and videos over the length cap are refused;
4. only then is the video downloaded, at 1080p maximum.

Checking metadata first is what makes "I pasted the wrong link" cheap.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from .util import log, warn

# Refuse anything longer than this unless config says otherwise. Four hours is
# already 240 minutes of transcription on CPU.
DEFAULT_MAX_HOURS = 4.0
# 1080p is the ceiling: a Short is 1080x1920, so a bigger source is wasted bytes.
MAX_HEIGHT = 1080


class FetchError(RuntimeError):
    """A fetch that must not proceed. The message always says why."""


# --------------------------------------------------------------------- metadata


def have_ytdlp() -> tuple[bool, str]:
    """(installed?, version string) - used by doctor and as a preflight check."""
    try:
        import yt_dlp

        return True, str(yt_dlp.version.__version__)
    except ImportError:
        pass
    for exe in ("yt-dlp", "yt-dlp.exe"):
        try:
            p = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            continue
        if p.returncode == 0 and p.stdout.strip():
            return True, p.stdout.strip()
    return False, ""


def _run(args: list[str], timeout: int | None = None) -> subprocess.CompletedProcess:
    """Run yt-dlp through *this* interpreter, so the venv install is the one used."""
    return subprocess.run(
        [sys.executable, "-m", "yt_dlp", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _dump_metadata(url: str, timeout: int = 120) -> dict:
    """Read the video's metadata without downloading it."""
    ok, _ = have_ytdlp()
    if not ok:
        raise FetchError(
            "yt-dlp is not installed. Install it with:\n"
            "  .\\.venv\\Scripts\\python.exe -m pip install yt-dlp\n"
            "(or `winget install yt-dlp`), then rerun."
        )
    try:
        p = _run(["--dump-json", "--no-playlist", "--no-warnings", url], timeout=timeout)
    except subprocess.TimeoutExpired:
        raise FetchError(f"yt-dlp timed out reading {url}") from None
    except (OSError, subprocess.SubprocessError) as exc:
        raise FetchError(f"could not run yt-dlp: {exc}") from None

    if p.returncode != 0:
        detail = (p.stderr or p.stdout or "").strip().splitlines()
        tail = detail[-1] if detail else f"exit code {p.returncode}"
        raise FetchError(f"yt-dlp could not read that link: {tail}")

    line = next((ln for ln in (p.stdout or "").splitlines() if ln.strip().startswith("{")), "")
    if not line:
        raise FetchError("yt-dlp returned no metadata for that link")
    try:
        return json.loads(line)
    except ValueError as exc:
        raise FetchError(f"yt-dlp returned unreadable metadata: {exc}") from None


# ------------------------------------------------------------------- the checks


def _norm(text: str) -> str:
    """Loose comparison key, so '@Aansh.AI' and 'aansh_ai' are one name."""
    return re.sub(r"[\s_.\-@]+", "", str(text or "").lower())


def uploader_matches(channel: str, meta: dict, expected_id: str = "") -> bool:
    """True when the link's uploader is the channel that was named.

    When the allow-list records a `channel_id`, that id is the only thing that
    counts: a display name can be changed, or copied by an impostor, but a UC...
    id cannot. Without an id this falls back to a name comparison, which is
    convenient but weaker - the caller warns about that.
    """
    if expected_id:
        actual = str(meta.get("channel_id") or "").strip()
        # An exact, case-sensitive id match. No normalisation: ids are opaque.
        return bool(actual) and actual == expected_id.strip()

    wanted = _norm(channel)
    if not wanted:
        return False
    candidates = {
        _norm(meta.get("uploader")),
        _norm(meta.get("channel")),
        _norm(meta.get("uploader_id")),
        _norm(meta.get("channel_id")),
    }
    candidates.discard("")
    return wanted in candidates


def check_length(meta: dict, max_hours: float) -> None:
    duration = meta.get("duration")
    if not isinstance(duration, (int, float)) or duration <= 0:
        # A live stream that is still running has no duration; that is caught below.
        return
    limit = max_hours * 3600.0
    if duration > limit:
        hours = duration / 3600.0
        raise FetchError(
            f"that video is {hours:.1f} hours long; the limit is {max_hours:g} hours. "
            "Raise fetch.max_hours in config.json if you really want to transcribe it "
            "(expect a long CPU run)."
        )


def check_live(meta: dict) -> None:
    """Refuse a stream that is still running: there is no end to clip."""
    if meta.get("is_live") is True:
        raise FetchError(
            "that is a live stream that is still running. Wait until it ends and the VOD "
            "appears, then fetch the VOD link - a running stream has no fixed length to clip."
        )
    # yt-dlp sets live_status=was_live for a finished stream, which is fine.
    if str(meta.get("live_status") or "") == "is_live":
        raise FetchError("that stream is still live; fetch the recording once it ends.")


# ------------------------------------------------------------------ the download


def _format_selector(max_height: int = MAX_HEIGHT) -> str:
    """Best video up to 1080p, plus the best audio; never a 4K file."""
    return (
        f"bestvideo[height<={max_height}][ext=mp4]+bestaudio[ext=m4a]/"
        f"bestvideo[height<={max_height}]+bestaudio/"
        f"best[height<={max_height}]/best"
    )


def _download(url: str, dest_dir: Path, max_height: int = MAX_HEIGHT) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    out_tmpl = str(dest_dir / "%(id)s-%(title).60s.%(ext)s")

    # `--no-playlist` matters: a link with &list= would otherwise pull the whole list.
    args = [
        "--no-playlist",
        "--no-warnings",
        "--newline",
        "-f", _format_selector(max_height),
        "--merge-output-format", "mp4",
        "-o", out_tmpl,
        url,
    ]
    log(f"downloading (max {max_height}p) ...")
    try:
        p = _run(args)
    except FileNotFoundError:
        raise FetchError("could not run the yt-dlp module - is it installed in this venv?") from None
    if p.returncode != 0:
        tail = [ln for ln in (p.stderr or "").splitlines() if ln.strip()]
        detail = tail[-1] if tail else f"exit code {p.returncode}"
        raise FetchError(f"download failed: {detail}")

    # yt-dlp picks the extension; find the file it just wrote.
    files = sorted(dest_dir.glob("*.mp4"), key=lambda f: f.stat().st_mtime, reverse=True)
    if not files:
        raise FetchError(f"the download reported success but no .mp4 appeared in {dest_dir}")
    return files[0]


# ------------------------------------------------------------------- public API


def fetch(
    cfg,
    channel: str,
    url: str,
    do_clip: bool = False,
    max_hours: float | None = None,
    max_height: int = MAX_HEIGHT,
) -> dict:
    """Download one permitted video. Returns a dict describing what was saved."""
    from . import clip as clipmod
    from . import safety, sources

    channel = str(channel or "").strip()
    url = str(url or "").strip()
    if not url:
        raise FetchError("no --url given")
    if not url.lower().startswith(("http://", "https://")):
        raise FetchError(f"'{url}' is not a link - pass the full https:// video URL")

    # 1. the allow-list gate, including permission_type + proof (same as clip/publish)
    allowed = sources.resolve(cfg, channel)
    if not safety.permission_ok(cfg, channel):
        raise FetchError(
            f"allowed_sources[{allowed.name!r}] does not record both permission_type and proof, "
            "so downloading is refused. Add them to config.json:\n"
            '  "permission_type": "campaign" | "written" | "public_policy",\n'
            '  "proof": "https://... (where the permission lives)"'
        )
    log(f"channel allowed: {allowed.name}" + (f" ({allowed.campaign})" if allowed.campaign else ""))

    # 2. metadata BEFORE the download, so a wrong link costs nothing.
    # The "no channel_id" warning belongs here, before the lookup: it is advice
    # about the allow-list entry, and it would be lost if the fetch then failed.
    expected_id = str(getattr(allowed, "channel_id", "") or "").strip()
    if not expected_id:
        warn(
            f"allowed_sources[{allowed.name!r}] has no channel_id, so this link is matched by "
            "display name only. A name can be changed or copied by an impostor - add the UC... id "
            f'to be certain:\n  "{allowed.name}": {{ "channel_id": "UC..." }}'
        )
    meta = _dump_metadata(url)
    if not uploader_matches(channel, meta, expected_id):
        if expected_id:
            raise FetchError(
                f"that link belongs to channel id "
                f"'{meta.get('channel_id') or 'unknown'}' "
                f"({meta.get('uploader') or meta.get('channel') or 'unknown channel'}), "
                f"not the recorded id '{expected_id}' for '{channel}'. Refusing.\n"
                f"  title: {meta.get('title') or '-'}"
            )
        raise FetchError(
            f"that link belongs to "
            f"'{meta.get('uploader') or meta.get('channel') or 'an unknown channel'}', "
            f"not '{channel}'. Refusing: only the channel you named may be clipped.\n"
            f"  title: {meta.get('title') or '-'}"
        )

    # 3. length and live checks, still before any bytes are fetched
    limit = float(max_hours if max_hours is not None else cfg("fetch.max_hours", DEFAULT_MAX_HOURS))
    check_live(meta)
    check_length(meta, limit)

    # 4. download
    dest_dir = cfg.dir("paths.work", "work") / "downloads"
    path = _download(url, dest_dir, max_height)
    log(f"saved: {path}")

    info = {
        "file": str(path),
        "url": url,
        "title": meta.get("title") or path.stem,
        "channel": meta.get("channel") or meta.get("uploader") or channel,
        "uploader": meta.get("uploader") or "",
        "channel_id": meta.get("channel_id") or "",
        "duration": meta.get("duration"),
        "width": meta.get("width"),
        "height": meta.get("height"),
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }

    # The download metadata sits next to the video, so a later run (or a rerender)
    # can prove where the file came from.
    sidecar = path.with_suffix(".fetch.json")
    sidecar.write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
    log(f"metadata: {sidecar.name}")

    if do_clip:
        log("clipping the download ...")
        results = clipmod.clip_video(
            path,
            cfg,
            channel=allowed.name,
            source_url=url,
            do_upload=False,
        )
        info["clips"] = [r.get("file") for r in results]
        # A downloaded video is not a channel the user selected by hand, so say
        # plainly where the clips went rather than leaving it implied.
        if results:
            log(f"clipped {len(results)} short(s) - they are queued as pending")
        else:
            warn("the download produced no clips")

    return info
