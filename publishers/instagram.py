"""Publish a local Reel through a Facebook Page linked to Instagram."""
import json
import re
import time
from pathlib import Path

import requests

from pipeline import state, upload_guards
from .base import PublishResult, Publisher

GRAPH = "https://graph.facebook.com/v27.0"


def graph(method, resource, token, **kwargs):
    response = requests.request(method, f"{GRAPH}/{resource}", headers={"Authorization": f"Bearer {token}"},
                                timeout=45, **kwargs)
    if not response.ok:
        error = response.json().get("error", {})
        raise RuntimeError(f"Meta rejected the request (code {error.get('code', response.status_code)}). Check the Page token and publishing permissions.")
    return response.json()


def identify(token):
    page = graph("GET", "me", token, params={"fields": "instagram_business_account{id,username}"})
    account = page.get("instagram_business_account") or {}
    if not account.get("id") or not account.get("username"):
        raise ValueError("Use a Facebook Page access token for a Page linked to an Instagram Business or Creator account.")
    graph("GET", f"{account['id']}/content_publishing_limit", token, params={"fields": "quota_usage"})
    return {"id": str(account["id"]), "name": "@" + account["username"], "token": token}


def connection(cfg):
    path = cfg.file("studio.instagram_account", "secrets/studio-instagram.json")
    if not path.exists():
        raise RuntimeError("Connect an Instagram Business or Creator account in the Studio first.")
    return json.loads(path.read_text(encoding="utf-8"))


def send_reel(account, meta, before_publish=lambda: None):
    token, identity = account["token"], account["id"]
    path = Path(meta["file"])
    tags = ["#" + re.sub(r"[^\w]", "", str(tag)) for tag in meta.get("tags", [])]
    caption = "\n\n".join(filter(None, (meta.get("title"), meta.get("description"), " ".join(t for t in tags if len(t) > 1))))
    data = {"media_type": "REELS", "upload_type": "resumable", "caption": caption[:2200],
            "thumb_offset": int(1000 * float(meta.get("cover_seconds") or 0))}
    container = graph("POST", f"{identity}/media", token, data=data)["id"]
    if not str(container).isdigit():
        raise RuntimeError("Meta returned an invalid container ID.")
    with path.open("rb") as stream:
        uploaded = requests.post(f"https://rupload.facebook.com/ig-api-upload/v27.0/{container}",
                                 headers={"Authorization": f"OAuth {token}", "offset": "0",
                                          "file_size": str(path.stat().st_size), "Content-Type": "application/octet-stream"},
                                 data=stream, timeout=(20, 300), allow_redirects=False)
    if not uploaded.ok or not uploaded.json().get("success"):
        raise RuntimeError("Meta could not accept the video file.")
    for _ in range(60):
        status = graph("GET", container, token, params={"fields": "status_code"})["status_code"]
        if status == "FINISHED":
            break
        if status in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram video processing ended with {status}.")
        time.sleep(5)
    else:
        raise RuntimeError("Instagram did not finish processing in five minutes. The Reel has not been published.")
    before_publish()
    media_id = graph("POST", f"{identity}/media_publish", token, data={"creation_id": container})["id"]
    try:
        url = graph("GET", media_id, token, params={"fields": "permalink"}).get("permalink", "")
    except Exception:
        url = ""
    return PublishResult(platform="instagram", video_id=media_id, url=url, privacy="public", detail="Reel published")


class InstagramPublisher(Publisher):
    name = "instagram"

    def _dry_run(self, clip, privacy):
        account = connection(self.cfg)
        return PublishResult(platform=self.name, dry_run=True, detail=f"Ready to publish a Reel to {account['name']}")

    def _publish(self, clip, privacy):
        if privacy != "public":
            raise ValueError("Select public visibility to publish an Instagram Reel.")
        blockers = upload_guards.blockers_for(clip)
        if blockers:
            raise RuntimeError("; ".join(blockers))
        result = send_reel(connection(self.cfg), clip)
        state.record_upload(self.name, result.video_id, result.url, result.privacy)
        return result
