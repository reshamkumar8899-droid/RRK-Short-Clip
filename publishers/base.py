"""The publisher interface.

One clip in, one `PublishResult` out. Adding a platform means adding a subclass
here and registering it in `get_publisher` - nothing in the queue, the CLI or the
safety checks has to know which platform it is talking to.

`dry_run` must be honest: a dry run performs every check and returns the result
it *would* have produced, without sending anything anywhere. That is what makes
`--dry-run` safe to run against a real account.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class PublishResult:
    """What a publish attempt produced."""

    platform: str
    video_id: str = ""
    url: str = ""
    privacy: str = ""
    dry_run: bool = False
    detail: str = ""
    extra: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "platform": self.platform,
            "video_id": self.video_id,
            "url": self.url,
            "privacy": self.privacy,
            "dry_run": self.dry_run,
            "detail": self.detail,
        }


class Publisher:
    """Base class. Subclasses implement `_publish`."""

    name = "base"
    #: the scope of the daily limit, shown in error messages
    quota_scope = "uploads per day"

    def __init__(self, cfg):
        self.cfg = cfg

    # -- quota -------------------------------------------------------------

    def daily_limit(self) -> int:
        return int(self.cfg(f"publish.{self.name}.daily_limit", 6))

    def used_today(self) -> int:
        """How many clips this publisher has already sent today (from state.json)."""
        from pipeline import state

        return state.uploads_today(self.name)

    def quota_ok(self) -> tuple[bool, str]:
        limit = self.daily_limit()
        used = self.used_today()
        if limit > 0 and used >= limit:
            return False, (
                f"the daily limit for {self.name} is used up ({used}/{limit} {self.quota_scope}). "
                "YouTube counts one upload as 1600 of the 10,000 free API units, so about 6 "
                "uploads per day is the real ceiling. Try again tomorrow, or raise "
                f"publish.{self.name}.daily_limit in config.json if your quota allows it."
            )
        return True, f"{used}/{limit} used today"

    # -- main entry point --------------------------------------------------

    def publish(self, clip: dict, dry_run: bool = False, privacy: str | None = None) -> PublishResult:
        """Publish one queued clip. Raises RuntimeError with a readable message."""
        video = Path(str(clip["file"]))
        if not video.exists():
            raise RuntimeError(f"the clip file is gone: {video}")

        # The quota is checked even for a dry run: a dry run that says "ok" while
        # the real one would fail is worse than no dry run at all.
        ok, detail = self.quota_ok()
        if not ok:
            raise RuntimeError(detail)

        if dry_run:
            return self._dry_run(clip, privacy)
        return self._publish(clip, privacy)

    def _dry_run(self, clip: dict, privacy: str | None) -> PublishResult:
        privacy = privacy or self.cfg(f"publish.{self.name}.privacy", "private")
        title = str(clip.get("title") or "")
        description = str(clip.get("description") or "")
        return PublishResult(
            platform=self.name,
            privacy=privacy,
            dry_run=True,
            detail=(
                f"dry run: would upload {Path(str(clip['file'])).name} to {self.name} "
                f"as {privacy} ({len(title)}-char title, {len(description)}-char description)"
            ),
        )

    def _publish(self, clip: dict, privacy: str | None) -> PublishResult:  # pragma: no cover
        raise NotImplementedError


def get_publisher(cfg, platform: str) -> Publisher:
    """Look up a publisher by name."""
    name = str(platform or "").strip().lower()
    if not name:
        raise ValueError("no platform given - pass --platform youtube")
    # Imported here so a missing optional dependency never breaks unrelated commands.
    if name == "youtube":
        from .youtube import YouTubePublisher

        return YouTubePublisher(cfg)
    if name == "instagram":
        from .instagram import InstagramPublisher

        return InstagramPublisher(cfg)
    raise ValueError(f"unknown platform {platform!r} - available: youtube, instagram")


def redact(text: str) -> str:
    """Never let a token reach a log line."""
    return re.sub(r"(ya29\.[\w-]+|AIza[\w-]+|1//[\w-]+|[A-Za-z0-9_-]{32,})", "***", str(text))
