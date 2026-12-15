"""Monetization platform catalog and suggestions.

A curated directory of platforms where creators earn money from short-form
clips. Each entry carries just enough info for the menu to show a useful
one-liner and open a sign-up link.
"""

from __future__ import annotations

import webbrowser
from dataclasses import dataclass, field


@dataclass
class Platform:
    name: str
    url: str
    category: str
    summary: str
    how_to_earn: str
    tags: list[str] = field(default_factory=list)


PLATFORMS: list[Platform] = [
    # -- clip marketplaces / licensing --
    Platform(
        name="Vyro",
        url="https://app.vyro.com/",
        category="Clip Marketplace",
        summary="AI-powered platform that pays creators for viral clips",
        how_to_earn="Upload clips -> Vyro distributes them -> you earn per view",
        tags=["gaming", "entertainment", "viral", "ai"],
    ),
    Platform(
        name="Spotter",
        url="https://www.spotter.la/",
        category="Content Licensing",
        summary="Pays creators upfront to license their back-catalog content",
        how_to_earn="License your long-form videos -> get upfront cash -> Spotter distributes clips",
        tags=["licensing", "upfront", "youtube"],
    ),
    Platform(
        name="Jellysmack",
        url="https://jellysmack.com/",
        category="Creator Growth",
        summary="Grows your audience across platforms and shares the revenue",
        how_to_earn="Connect your channel -> Jellysmack repurposes content -> revenue share",
        tags=["multi-platform", "growth", "revenue-share"],
    ),
    # -- platform creator funds --
    Platform(
        name="YouTube Shorts Monetization (YPP)",
        url="https://www.youtube.com/intl/ALL_in/howyoutubeworks/policies/monetization-policies/",
        category="Creator Fund",
        summary="Earn ad revenue on Shorts through the YouTube Partner Program",
        how_to_earn="Reach 1K subs + 10M Shorts views in 90 days -> enable monetization -> earn from ads",
        tags=["youtube", "ads", "shorts"],
    ),
    Platform(
        name="TikTok Creativity Program",
        url="https://www.tiktok.com/creators/creator-portal/en-us/getting-paid-to-create/creator-fund/",
        category="Creator Fund",
        summary="Earn directly from TikTok for videos over 1 minute",
        how_to_earn="Post clips on TikTok -> meet eligibility -> earn per qualified view",
        tags=["tiktok", "shorts", "viral"],
    ),
    Platform(
        name="Instagram Reels Bonus",
        url="https://help.instagram.com/270460588372421",
        category="Creator Fund",
        summary="Earn bonuses for Reels performance on Instagram",
        how_to_earn="Post Reels -> Instagram invites eligible creators -> earn per play",
        tags=["instagram", "reels", "bonus"],
    ),
    Platform(
        name="Rumble",
        url="https://rumble.com/",
        category="Video Platform",
        summary="Upload-friendly platform that pays per view with no subscriber minimum",
        how_to_earn="Upload clips -> earn from ads and licensing -> no minimum threshold to start",
        tags=["upload", "ads", "low-barrier"],
    ),
    Platform(
        name="Kick",
        url="https://kick.com/",
        category="Streaming Platform",
        summary="Streaming platform with a 95/5 creator-friendly revenue split",
        how_to_earn="Stream or upload clips -> earn from subs and ads -> 95% revenue share",
        tags=["streaming", "gaming", "clips"],
    ),
    # -- freelance clipping --
    Platform(
        name="Fiverr (Clip Editing Gigs)",
        url="https://www.fiverr.com/categories/video-animation/short-video-ads",
        category="Freelance",
        summary="Sell clip-editing as a service to other creators",
        how_to_earn="List a gig offering clip editing -> clients send you long videos -> you deliver Shorts",
        tags=["freelance", "service", "editing"],
    ),
    Platform(
        name="Upwork (Video Clipping)",
        url="https://www.upwork.com/",
        category="Freelance",
        summary="Find clients who need their streams and podcasts clipped",
        how_to_earn="Bid on video-editing jobs -> use Shorts Studio to deliver fast -> get paid per project",
        tags=["freelance", "service", "editing"],
    ),
    # -- multi-platform tools --
    Platform(
        name="StreamLadder",
        url="https://streamladder.com/",
        category="Distribution Tool",
        summary="Convert clips for every platform in one click",
        how_to_earn="Reformat your clips for TikTok, Reels, Shorts -> post everywhere -> earn on each",
        tags=["multi-platform", "distribution", "tool"],
    ),
]

CATEGORIES = sorted({p.category for p in PLATFORMS})


def all_platforms() -> list[Platform]:
    return list(PLATFORMS)


def by_category(category: str) -> list[Platform]:
    return [p for p in PLATFORMS if p.category.lower() == category.lower()]


def search(query: str) -> list[Platform]:
    query = query.lower().strip()
    if not query:
        return list(PLATFORMS)
    return [
        p for p in PLATFORMS
        if query in p.name.lower()
        or query in p.category.lower()
        or query in p.summary.lower()
        or any(query in tag for tag in p.tags)
    ]


def open_platform(platform: Platform) -> None:
    webbrowser.open(platform.url)
