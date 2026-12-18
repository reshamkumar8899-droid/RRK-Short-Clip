"""Limit the desktop editor to the user's loopback browser."""
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
# A private link (Tailscale) or any other proxy hands requests to this PC from 127.0.0.1 and adds these.
PROXY_HEADERS = ("x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "forwarded", "x-real-ip",
                 "tailscale-user-login", "tailscale-user-name", "tailscale-funnel-request")


def through_a_proxy(request: Request) -> bool:
    return any(name in request.headers for name in PROXY_HEADERS)
DEV_ORIGINS = {"http://localhost:5173", "http://127.0.0.1:5173"}


def check_local(request: Request) -> None:
    """Refuse other computers, other sites, and other host names for this one."""
    if (not request.client or request.client.host not in LOOPBACK or request.url.hostname not in LOOPBACK
            or through_a_proxy(request)):
        raise HTTPException(403, "Open the Studio on this computer using localhost.")
    origin = request.headers.get("origin")
    if origin and (urlsplit(origin).hostname not in LOOPBACK or urlsplit(origin).netloc != request.headers.get("host")
                   and origin not in DEV_ORIGINS):
        raise HTTPException(403, "Open the Studio directly to use this action.")
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Open the Studio directly to use this action.")


def local_studio(request: Request):
    check_local(request)
    if request.method not in {"GET", "HEAD", "OPTIONS"} and request.headers.get("x-studio-client") != "desktop":
        raise HTTPException(403, "Use the local Studio to make changes.")
