"""Desktop platform connections and persistent, per-account publishing receipts."""
import hashlib
import json
import os
import sqlite3
import sys
import subprocess
import time
import tempfile
from contextlib import closing
from pathlib import Path

from . import state, upload, upload_guards
from .config import load_config
from publishers import get_publisher, instagram

YT_SCOPES = upload.SCOPES + ["https://www.googleapis.com/auth/youtube.force-ssl"]


def account_path(cfg, platform):
    return cfg.file(f"studio.{platform}_account", f"secrets/studio-{platform}.json")


def save_account(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as tmp:
        json.dump(value, tmp)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def connect(cfg, platform, body):
    if platform == "instagram":
        account = instagram.identify(body["token"].strip())
    else:
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build

        path = cfg.file("upload.client_secrets", "secrets/client_secret.json")
        client = body.get("client")
        if client:
            installed = client.get("installed", {})
            if not installed.get("client_id") or not installed.get("client_secret"):
                raise ValueError("Choose a Google OAuth Desktop app client JSON file.")
            config = {"installed": {"client_id": installed["client_id"], "client_secret": installed["client_secret"],
                                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                                    "token_uri": "https://oauth2.googleapis.com/token",
                                    "redirect_uris": ["http://localhost"]}}
            flow = InstalledAppFlow.from_client_config(config, YT_SCOPES)
        else:
            if not path.exists():
                raise ValueError("Select your Google OAuth Desktop app client JSON, then connect.")
            flow = InstalledAppFlow.from_client_secrets_file(str(path), YT_SCOPES)
        creds = flow.run_local_server(port=0, timeout_seconds=600, authorization_prompt_message=None,
                                      prompt="consent select_account", success_message="Account authorized. Return to Shorts Studio.")
        yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
        channels = yt.channels().list(part="snippet", mine=True).execute().get("items", [])
        if not channels:
            raise ValueError("This Google account has no YouTube channel.")
        account = {"id": channels[0]["id"], "name": channels[0]["snippet"]["title"],
                   "credentials": json.loads(creds.to_json())}
    save_account(account_path(cfg, platform), account)
    return {"name": account["name"], "id": account["id"]}


def youtube_credentials(account, path, timeout=None):
    from functools import partial

    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    creds = Credentials.from_authorized_user_info(account["credentials"], YT_SCOPES)
    if not creds.valid:
        creds.refresh(partial(Request(), timeout=timeout) if timeout else Request())
        account["credentials"] = json.loads(creds.to_json())
        save_account(path, account)
    return creds


def apply_cover(youtube, video_id, clip, seconds, wait):
    from googleapiclient.http import MediaFileUpload
    for attempt in range(8 if wait else 1):
        rows = youtube.videos().list(part="processingDetails", id=video_id).execute().get("items", [])
        status = (rows[0].get("processingDetails") or {}).get("processingStatus") if rows else None
        if status == "succeeded":
            break
        if wait and attempt < 7:
            time.sleep(5)
    else:
        return "Video is still processing. Apply the cover again after processing."
    with tempfile.TemporaryDirectory() as folder:
        image = saved_cover(clip)
        if image is None:  # no cover made in the cover maker: a frame from the middle of the clip
            image = Path(folder) / "cover.jpg"
            subprocess.run(["ffmpeg", "-v", "error", "-ss", str(seconds), "-i", str(clip),
                            "-frames:v", "1", "-q:v", "2", str(image)], capture_output=True, timeout=60, check=True)
        media = MediaFileUpload(str(image), mimetype="image/jpeg")
        try:
            youtube.thumbnails().set(videoId=video_id, media_body=media).execute()
        except Exception as exc:  # noqa: BLE001 - explain the common refusal in plain words
            if getattr(getattr(exc, "resp", None), "status", None) == 403:
                raise ValueError("YouTube only takes custom covers from verified channels. Verify yours for free "
                                 "at youtube.com/verify (it asks for your phone number), then try again.") from None
            raise
        finally:
            upload._close_media(media)
    return "Cover applied."


def saved_cover(clip: Path) -> Path | None:
    """The cover made for this clip in the cover maker, if there is one."""
    try:
        meta = json.loads(clip.with_suffix(".json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    file = Path(str(meta.get("cover_file") or ""))
    return file if meta.get("cover_file") and file.is_file() else None


def publish(cfg, platform, body, action="publish"):
    path = account_path(cfg, platform)
    if not path.is_file():
        raise ValueError("Connect the publishing account first.")
    account = json.loads(path.read_text(encoding="utf-8"))
    if account["id"] != body["account_id"]:
        raise ValueError("The connected account changed. Refresh and select the destination again.")
    clip = Path(body["file"])
    meta = json.loads(clip.with_suffix(".json").read_text(encoding="utf-8-sig"))
    meta.update({key: body[key] for key in ("title", "description", "tags", "cover_seconds") if key in body})
    meta["file"] = str(clip)
    blockers = upload_guards.blockers_for(meta)
    if blockers:
        raise ValueError("; ".join(blockers))
    with clip.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    key = f"{platform}/{account['id']}/{digest}"
    db_path = cfg.dir("paths.work", "work") / "studio-publications.sqlite"
    with closing(sqlite3.connect(db_path, timeout=20)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS publications (key TEXT PRIMARY KEY, result TEXT)")
        existing = db.execute("SELECT result FROM publications WHERE key=?", (key,)).fetchone()
        receipt = json.loads(existing[0]) if existing and existing[0] else None
        if receipt and action == "publish":
            return receipt
        if action == "status":
            return {"receipt": receipt, "pending": bool(existing and not receipt)}
        if action == "reset":
            if receipt or not existing:
                raise ValueError("Only an unconfirmed upload can be reset.")
            with db:
                db.execute("DELETE FROM publications WHERE key=? AND result IS NULL", (key,))
            return {"cleared": True}
        if existing and not receipt:
            raise ValueError("Publication is unconfirmed. Check the destination account before retrying.")
        creds = None
        if platform == "youtube":
            creds = youtube_credentials(account, path)
        if action in ("metadata", "cover", "visibility"):
            from googleapiclient.discovery import build
            if platform != "youtube" or not receipt:
                raise ValueError("Upload this clip to the connected YouTube channel first.")
            youtube = build("youtube", "v3", credentials=creds, cache_discovery=False)
            if action == "visibility":
                rows = youtube.videos().list(part="status", id=receipt["video_id"]).execute().get("items", [])
                if not rows:
                    raise ValueError("The connected channel could not find this upload.")
                status = {k:v for k,v in rows[0]["status"].items() if k in {
                    "license", "embeddable", "publicStatsViewable", "selfDeclaredMadeForKids",
                    "containsSyntheticMedia"}}
                status["privacyStatus"] = body["privacy"]
                saved = youtube.videos().update(part="status", body={"id": receipt["video_id"], "status": status}).execute()
                receipt["privacy"] = saved["status"]["privacyStatus"]
                with db:
                    db.execute("UPDATE publications SET result=? WHERE key=?", (json.dumps(receipt), key))
                return receipt
            if action == "cover":
                return {"message": apply_cover(youtube, receipt["video_id"], clip, body["cover_seconds"], False)}
            rows = youtube.videos().list(part="snippet", id=receipt["video_id"]).execute().get("items", [])
            if not rows:
                raise ValueError("YouTube could not find the uploaded clip.")
            snippet = rows[0]["snippet"]
            return {k: snippet.get(k, [] if k == "tags" else "") for k in ("title", "description", "tags")}
        if platform == "youtube" and meta.get("video_id"):
            raise ValueError(f"This clip is already on YouTube: {meta.get('url') or meta['video_id']}. "
                             "Trim or re-cut it to publish a new version.")
        ok, reason = get_publisher(cfg, platform).quota_ok()
        if not ok:
            raise ValueError(reason)
        def reserve():
            with db:
                db.execute("INSERT INTO publications VALUES (?, NULL)", (key,))
        if platform == "instagram":
            result = instagram.send_reel(account, meta, reserve).as_dict()
        else:
            reserve()
            video_id = upload.upload(clip, meta, cfg, body["privacy"], credentials=creds)
            result = {"video_id": video_id, "url": f"https://youtube.com/shorts/{video_id}",
                      "studio_url": f"https://studio.youtube.com/video/{video_id}/edit",
                      "privacy": body["privacy"], "platform": platform}
        with db:
            db.execute("UPDATE publications SET result=? WHERE key=?", (json.dumps(result), key))
        state.record_upload(platform, result["video_id"], result["url"], result["privacy"])
        if platform == "youtube":
            from googleapiclient.discovery import build
            try:
                service = build("youtube", "v3", credentials=creds, cache_discovery=False)
                result["cover"] = apply_cover(service, video_id, clip, body["cover_seconds"], True)
            except ValueError as exc:
                result["cover"] = f"Video uploaded. {exc}"
            except Exception:
                result["cover"] = "Video uploaded. Apply the cover in Studio after processing."
            with db:
                db.execute("UPDATE publications SET result=? WHERE key=?", (json.dumps(result), key))
        return result


def main():
    cfg = load_config()
    action, platform = sys.argv[1:]
    if platform not in ("instagram", "youtube"):
        raise ValueError("Unknown platform")
    body = json.load(sys.stdin)
    result = connect(cfg, platform, body) if action == "connect" else publish(cfg, platform, body, action)
    print("STUDIO_REPLY " + json.dumps(result))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        print("STUDIO_ERROR " + str(exc).splitlines()[0][:350])
        sys.exit(1)
    except Exception as exc:
        print("STUDIO_ERROR " + type(exc).__name__ + ": check the account connection, permissions and platform status.")
        sys.exit(1)
