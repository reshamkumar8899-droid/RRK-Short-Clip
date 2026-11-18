"""YouTube publisher: wraps the existing, tested `pipeline.upload.upload()`.

Everything that talks to Google lives in `pipeline/upload.py`. This class only
decides *whether* to call it, applies the privacy default, and returns a result.
Keeping the split means the OAuth handling and the error hints stay in one place.
"""

from __future__ import annotations

from pathlib import Path

from pipeline import state
from pipeline.util import log

from .base import PublishResult, Publisher, redact


class YouTubePublisher(Publisher):
    name = "youtube"
    quota_scope = "uploads per day"

    def daily_limit(self) -> int:
        # 10,000 free API units per day, 1600 per upload -> 6 is the safe ceiling.
        return int(self.cfg("publish.youtube.daily_limit", 6))

    def _publish(self, clip: dict, privacy: str | None) -> PublishResult:
        from pipeline import upload as uploadmod

        video = Path(str(clip["file"]))
        chosen = privacy or self.cfg("publish.youtube.privacy", "private")
        log(f"publishing {video.name} to youtube as {chosen}")

        # The upload guards from `make` still apply: never publish a placeholder,
        # a silent-voiced video, or one cut from a channel outside the allow-list.
        from pipeline import upload_guards

        blockers = upload_guards.blockers_for(clip)
        if blockers:
            raise RuntimeError("refusing to upload: " + "; ".join(blockers))

        try:
            video_id = uploadmod.upload(video, clip, self.cfg, chosen)
        except Exception as exc:  # noqa: BLE001 - every failure mode has a hint already
            raise RuntimeError(redact(str(exc))) from None

        url = f"https://youtube.com/shorts/{video_id}"
        state.record_upload(self.name, video_id, url, chosen)
        log(f"published: {url}")
        return PublishResult(
            platform=self.name,
            video_id=video_id,
            url=url,
            privacy=chosen,
            detail=f"uploaded {video.name} as {chosen}",
        )
