"""Limit the desktop editor to the user's loopback browser."""
from urllib.parse import urlsplit

from fastapi import HTTPException, Request


def local_studio(request: Request):
    loopback = {"127.0.0.1", "localhost", "::1"}
    if not request.client or request.client.host not in loopback or request.url.hostname not in loopback:
        raise HTTPException(403, "Open the Studio on this computer using localhost.")
    origin = request.headers.get("origin")
    if origin and (urlsplit(origin).hostname not in loopback or urlsplit(origin).netloc != request.headers.get("host")
                   and origin not in {"http://localhost:5173", "http://127.0.0.1:5173"}):
        raise HTTPException(403, "Open the Studio directly to use this action.")
    if request.method not in {"GET", "HEAD", "OPTIONS"} and request.headers.get("x-studio-client") != "desktop":
        raise HTTPException(403, "Use the local Studio to make changes.")
