"""Instagram Reels publisher - deliberately not implemented yet.

Reels cannot be published the way YouTube Shorts can. It needs a **Business or
Creator** account (a personal account cannot publish through the API at all), the
account must be linked to a **Facebook Page**, and the app must pass **App Review
for `instagram_content_publish`**. Then publishing is a two-step container flow,
not one upload call:

    1. POST /{ig-user-id}/media          with media_type=REELS + video_url
    2. POST /{ig-user-id}/media_publish  with creation_id from step 1

Two consequences are worth knowing before building it:

- the video must be reachable over **public HTTPS** (Instagram pulls it, this
  pipeline only has a local file), so a host is needed - an S3/Drive link, not
  localhost;
- there is a per-account posting limit (roughly 25 API-published posts per 24h).

This class exists so the interface is already in place. `get_publisher("instagram")`
returns it, and `publish` fails with the message below instead of pretending.
"""

from __future__ import annotations

from .base import PublishResult, Publisher

NOT_IMPLEMENTED = (
    "Instagram Reels publishing is not implemented yet.\n"
    "It needs a Business or Creator account linked to a Facebook Page, App Review for "
    "`instagram_content_publish`, and the video hosted at a public HTTPS URL (Instagram "
    "fetches it; this pipeline only has a local file).\n"
    "See the 'Later: Instagram / TikTok' section of the README."
)


class InstagramPublisher(Publisher):
    name = "instagram"

    def _publish(self, clip: dict, privacy: str | None) -> PublishResult:
        raise RuntimeError(NOT_IMPLEMENTED)

    def _dry_run(self, clip: dict, privacy: str | None) -> PublishResult:
        # A dry run is useful precisely because the real call is not available yet.
        return PublishResult(
            platform=self.name,
            dry_run=True,
            detail="dry run: instagram is not implemented, so nothing would be sent",
        )
