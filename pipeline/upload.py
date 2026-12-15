"""YouTube Data API v3 upload (OAuth desktop flow, resumable)."""

from __future__ import annotations

from pathlib import Path

from .util import log, warn

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]

# Without a limit the local server waits forever when the browser tab is closed,
# which looks like a hung upload.
SIGN_IN_TIMEOUT = 600


def _explain_signin(exc: Exception) -> str:
    """The browser-side failures, in words that name the fix."""
    text = f"{type(exc).__name__}: {exc}".lower()
    if "access_denied" in text or "access blocked" in text:
        return (
            "Google blocked the sign-in (access_denied). The OAuth app is in Testing mode, so "
            "only accounts listed as test users may sign in - add this Google account at "
            "https://console.cloud.google.com/auth/audience (Test users), or click Publish app "
            "on that page, then rerun."
        )
    if "timed out" in text or "timeout" in text:
        return (
            f"the browser never finished the sign-in ({SIGN_IN_TIMEOUT // 60} minute limit) - "
            "rerun when you are ready to click through the Google screens"
        )
    if "redirect_uri_mismatch" in text:
        return (
            "the OAuth client is not a Desktop app client - recreate it in Google Cloud Console "
            "as type 'Desktop app' and replace secrets/client_secret.json"
        )
    if "invalid_client" in text or "invalid client" in text:
        return (
            "Google rejected the OAuth client - the client_secret.json may belong to a deleted "
            "client; download it again from Credentials"
        )
    return f"Google sign-in failed: {exc}"


def _credentials(cfg):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    secrets = cfg.file("upload.client_secrets", "secrets/client_secret.json")
    token = cfg.file("upload.token", "secrets/token.json")

    creds = None
    if token.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(token), SCOPES)
        except (ValueError, OSError) as exc:
            warn(f"stored token is unreadable ({exc}); signing in again")
            creds = None

    if creds and creds.valid:
        return creds

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except Exception as exc:  # noqa: BLE001 - revoked, expired, network, anything
            # A dead refresh token must not end the run: drop it and re-authorise.
            warn(f"could not refresh the Google token ({exc}); starting a fresh sign-in")
            try:
                token.unlink()
            except OSError:
                pass
            creds = None

    if not (creds and creds.valid):
        if not secrets.exists():
            raise FileNotFoundError(
                f"missing OAuth client file: {secrets}\n"
                "Download it from Google Cloud Console -> APIs & Services -> Credentials "
                "(OAuth client, type 'Desktop app') and save it there."
            )
        flow = InstalledAppFlow.from_client_secrets_file(str(secrets), SCOPES)
        log("opening browser for Google sign-in (one time only)")
        try:
            creds = flow.run_local_server(
                port=0,
                timeout_seconds=SIGN_IN_TIMEOUT,
                # The default prompt is printed to stderr, where people do not look.
                authorization_prompt_message=(
                    "\nIf no browser opened, paste this URL into one:\n{url}\n"
                ),
                success_message=(
                    "Signed in. You can close this tab and return to the terminal."
                ),
            )
        except Exception as exc:  # noqa: BLE001 - denied, timed out, closed browser
            raise RuntimeError(_explain_signin(exc)) from None

    token.parent.mkdir(parents=True, exist_ok=True)
    token.write_text(creds.to_json(), encoding="utf-8")
    return creds


def _explain(exc: Exception) -> str:
    """Turn the usual YouTube API errors into something actionable."""
    text = str(exc)
    lowered = text.lower()
    if "youtubesignuprequired" in lowered:
        return (
            "this Google account has no YouTube channel yet - create one at "
            "https://www.youtube.com/create_channel, then rerun"
        )
    if "quotaexceeded" in lowered or "uploadlimitexceeded" in lowered:
        return (
            "the daily YouTube API quota is used up (one upload costs 1600 of the 10,000 "
            "free units, so about 6 uploads per day) - try again tomorrow"
        )
    if "accessnotconfigured" in lowered or "has not been used in project" in lowered:
        return (
            "the YouTube Data API v3 is not enabled for this Cloud project - enable it at "
            "https://console.cloud.google.com/apis/library/youtube.googleapis.com"
        )
    if "invalid_grant" in lowered or "invalid_client" in lowered or "token has been expired" in lowered:
        return (
            "the stored Google token is no longer valid (apps left in Testing mode expire "
            "refresh tokens after 7 days) - delete secrets/token.json and rerun to sign in again"
        )
    if "401" in lowered or "unauthorized" in lowered:
        return "Google rejected the credentials - delete secrets/token.json and sign in again"
    return text[:400]


def _close_media(media) -> None:
    """Release the upload file handle before the queue moves the file."""
    close = getattr(media, "close", None)
    if callable(close):
        try:
            close()
        except Exception:  # noqa: BLE001 - closing must never hide the upload result
            pass
    handle = getattr(media, "_fd", None)
    if handle is not None:
        try:
            handle.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            media._fd = None
        except Exception:  # noqa: BLE001
            pass


def upload(path: Path, meta: dict, cfg, privacy: str | None = None, *, credentials=None) -> str:
    """Upload one video and return its YouTube video id."""
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    youtube = build("youtube", "v3", credentials=credentials or _credentials(cfg), cache_discovery=False)

    title = (meta.get("title") or path.stem)[:100]
    description = meta.get("description") or ""
    tags = (meta.get("tags") or [])[:15]

    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": str(cfg("upload.category_id", "27")),
        },
        "status": {
            "privacyStatus": privacy or cfg("upload.privacy", "private"),
            "selfDeclaredMadeForKids": bool(cfg("upload.made_for_kids", False)),
        },
    }

    media = MediaFileUpload(str(path), mimetype="video/mp4", chunksize=-1, resumable=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    log(f"uploading {path.name} -> YouTube ({body['status']['privacyStatus']})")
    response = None
    try:
        while response is None:
            status, response = request.next_chunk()
            if status:
                log(f"  {int(status.progress() * 100)}%")
    except Exception as exc:  # noqa: BLE001 - quota, missing channel, dead token, network
        raise RuntimeError(f"YouTube upload failed: {_explain(exc)}") from None
    finally:
        # Keep the file handle out of the way: `queue publish` moves the clip
        # immediately after this returns, and Windows refuses to move open files.
        _close_media(media)
        request = None
    video_id = response["id"]
    log(f"uploaded: https://youtube.com/shorts/{video_id}")

    log("heads-up while your Google Cloud project is new:")
    log("  - unverified projects can force uploads to private, whatever --privacy says")
    log("  - OAuth apps in Testing mode expire the refresh token after 7 days (re-sign-in)")
    log("  - default YouTube API quota is about 6 uploads per day")
    return video_id
