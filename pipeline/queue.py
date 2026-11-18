"""The approval queue: nothing reaches a platform without being approved first.

A clip is written to `queue/pending/` by `clip` and `rerender`. It carries its
sidecar next to it, so the queue is self-describing and can be inspected with a
file manager. Only three things move a clip between statuses:

    pending -> approved   `queue approve`
    pending -> rejected   `queue reject`
    approved -> uploaded  `queue publish`

Rerendering creates a new pending version and marks the old one `superseded`, so
two versions of one clip can never both be approved.

The status lives in the sidecar (`queue.status`), not in a separate database:
one file per clip means there is no second place that can disagree.
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from .util import log, warn

STATUSES = ("pending", "approved", "rejected", "uploaded", "superseded")

# A channel may only be clipped when its allow-list entry says why it is allowed.
PERMISSION_TYPES = ("campaign", "written", "public_policy")


class QueueError(RuntimeError):
    """A queue operation that must not proceed."""


def queue_dir(cfg) -> Path:
    """`queue/` next to the project, created on demand."""
    root = cfg.dir("paths.queue", "queue")
    return root


def _status_dir(cfg, status: str) -> Path:
    d = queue_dir(cfg) / status
    d.mkdir(parents=True, exist_ok=True)
    return d


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_sidecar(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise QueueError(f"could not read {path.name}: {exc}") from None
    if not isinstance(data, dict):
        raise QueueError(f"{path.name} is not a JSON object")
    return data


def write_sidecar(path: Path, meta: dict) -> None:
    path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")


def _write(cfg, video: Path, meta: dict, status: str) -> Path:
    """Move a clip + write its sidecar into the folder for `status`."""
    dest_dir = _status_dir(cfg, status)
    dest_video = dest_dir / video.name
    if dest_video != video:
        if dest_video.exists():
            raise QueueError(f"{dest_video.name} already exists in {status}/")
        shutil.move(str(video), dest_video)
        # The original sidecar travels with the clip; it is rewritten below.
        stale = video.with_suffix(".json")
        if stale.exists():
            try:
                stale.unlink()
            except OSError:
                pass
    meta["queue"] = {**meta.get("queue", {}), "status": status}
    # `file` must point at where the clip actually lives, or every later tool
    # (publish, rerender, upload) would chase a path that no longer exists.
    meta["file"] = str(dest_video)
    write_sidecar(dest_video.with_suffix(".json"), meta)
    return dest_video


def enqueue(cfg, video: Path, meta: dict, supersedes: str = "") -> Path:
    """Put a freshly rendered clip in the queue as pending.

    `require_approval: false` is the one way a clip skips `pending`: it goes
    straight to `approved` so `queue publish` can run unattended. It still cannot
    be published without passing the safety checks at publish time.
    """
    entry = dict(meta)
    required = bool(cfg("require_approval", True))
    status = "pending" if required else "approved"
    entry["queue"] = {
        "id": video.stem,
        "status": status,
        "queued_at": _now(),
        "supersedes": supersedes,
    }
    if not required:
        entry["queue"]["auto_approved"] = True
        log("require_approval is false - the clip is queued as approved")

    dest = _write(cfg, Path(video), entry, status)
    log(f"queued ({status}): {dest.name}")
    return dest


def _iter(cfg):
    """Yield (sidecar_path, meta) for every clip in the queue."""
    root = queue_dir(cfg)
    if not root.exists():
        return
    for status in STATUSES:
        folder = root / status
        if not folder.is_dir():
            continue
        for sidecar in sorted(folder.glob("*.json")):
            try:
                meta = read_sidecar(sidecar)
            except QueueError as exc:
                warn(str(exc))
                continue
            yield sidecar, meta


def entries(cfg) -> list[dict]:
    """Every queued clip, newest first, as flat dicts for listing/tests."""
    out = []
    for sidecar, meta in _iter(cfg):
        q = meta.get("queue") or {}
        out.append(
            {
                "id": q.get("id") or sidecar.stem,
                "status": q.get("status") or sidecar.parent.name,
                "channel": meta.get("channel", ""),
                "duration": meta.get("duration"),
                "hook": meta.get("hook", ""),
                "version": meta.get("version", 1),
                "sidecar": sidecar,
                "video": sidecar.with_suffix(".mp4"),
                "meta": meta,
            }
        )
    out.sort(key=lambda e: (e["meta"].get("queue") or {}).get("queued_at", ""), reverse=True)
    return out


def find(cfg, clip_id: str) -> dict:
    """Resolve an id the way `rerender` does: exact stem, else unique prefix."""
    wanted = str(clip_id or "").strip()
    if not wanted:
        raise QueueError("no clip id given - pass the id shown by `run.py queue list`")
    for suffix in (".mp4", ".json"):
        if wanted.lower().endswith(suffix):
            wanted = wanted[: -len(suffix)]

    all_entries = entries(cfg)
    if not all_entries:
        raise QueueError("the queue is empty - run `run.py clip` to add one")

    exact = [e for e in all_entries if e["id"] == wanted]
    matches = exact or [e for e in all_entries if wanted in e["id"]]

    if not matches:
        listed = "\n".join(f"  {e['id']}  [{e['status']}]" for e in all_entries[:15])
        raise QueueError(f"no queued clip matches '{clip_id}'. In the queue:\n{listed}")
    if len(matches) > 1:
        listed = "\n".join(f"  {e['id']}  [{e['status']}]" for e in matches)
        raise QueueError(
            f"'{clip_id}' is ambiguous - it matches {len(matches)} clips. "
            f"Use a longer prefix:\n{listed}"
        )
    return matches[0]


def _set_status(cfg, entry: dict, status: str, **fields) -> Path:
    meta = dict(entry["meta"])
    meta["queue"] = {**(meta.get("queue") or {}), "status": status, **fields}
    return _write(cfg, entry["video"], meta, status)


def approve(cfg, clip_id: str, permission_type: str = "", proof: str = "") -> dict:
    """pending -> approved, after re-checking the allow-list and its permission proof."""
    from . import safety

    entry = find(cfg, clip_id)
    if entry["status"] == "uploaded":
        raise QueueError(f"{entry['id']} was already uploaded - refusing to approve it again")
    if entry["status"] == "superseded":
        raise QueueError(
            f"{entry['id']} is superseded by a newer version - approve that one instead"
        )
    if entry["status"] == "approved":
        raise QueueError(f"{entry['id']} is already approved")

    safety.check_publishable(cfg, entry["meta"], stage="approve")
    if not safety.permission_ok(cfg, entry["meta"].get("channel", ""), permission_type, proof):
        channel = entry["meta"].get("channel", "")
        raise QueueError(
            f"cannot approve {entry['id']}: allowed_sources[{channel!r}] does not record both "
            "permission_type and proof. Add them to config.json, or pass "
            "--permission-type campaign|written|public_policy and --proof <where it is>."
        )

    dest = _set_status(
        cfg,
        entry,
        "approved",
        approved_at=_now(),
        permission_type=permission_type or safety.permission_type_of(cfg, entry["meta"].get("channel", "")),
        proof=proof or safety.proof_of(cfg, entry["meta"].get("channel", "")),
    )
    log(f"approved: {dest.stem}")
    return read_sidecar(dest.with_suffix(".json"))


def reject(cfg, clip_id: str, reason: str = "") -> dict:
    """pending -> rejected. Kept on disk so the rejection is auditable."""
    entry = find(cfg, clip_id)
    if entry["status"] in ("uploaded", "superseded"):
        raise QueueError(f"{entry['id']} is {entry['status']} and cannot be rejected")
    dest = _set_status(cfg, entry, "rejected", rejected_at=_now(), reason=reason or "")
    log(f"rejected: {dest.stem}" + (f" ({reason})" if reason else ""))
    return read_sidecar(dest.with_suffix(".json"))


def supersede(cfg, old_id: str, new_id: str) -> None:
    """Mark an older version superseded so only the new one can be approved."""
    for sidecar, meta in _iter(cfg):
        q = meta.get("queue") or {}
        if (q.get("id") or sidecar.stem) != old_id:
            continue
        video = sidecar.with_suffix(".mp4")
        meta["queue"] = {**q, "status": "superseded", "superseded_by": new_id, "superseded_at": _now()}
        _write(cfg, video, meta, "superseded")
        log(f"superseded: {old_id} -> {new_id}")
        return

    # A clip rendered before the queue existed still sits in out/. Retire it too,
    # otherwise an older version could be approved later and published twice.
    out_dir = cfg.dir("paths.out", "out")
    stray = out_dir / f"{old_id}.mp4"
    if not stray.exists():
        return
    sidecar = stray.with_suffix(".json")
    try:
        meta = read_sidecar(sidecar) if sidecar.exists() else {}
    except QueueError:
        meta = {}
    meta["queue"] = {
        "id": old_id,
        "status": "superseded",
        "superseded_by": new_id,
        "superseded_at": _now(),
    }
    _write(cfg, stray, meta, "superseded")
    log(f"superseded: {old_id} -> {new_id}")


def mark_uploaded(cfg, clip_id: str, platform: str, video_id: str, url: str, privacy: str) -> dict:
    """approved -> uploaded, recording where it went."""
    entry = find(cfg, clip_id)
    if entry["status"] == "uploaded":
        raise QueueError(f"{entry['id']} is already uploaded - refusing to upload it twice")
    meta = dict(entry["meta"])
    meta["queue"] = {
        **(meta.get("queue") or {}),
        "status": "uploaded",
        "uploaded_at": _now(),
        "platform": platform,
    }
    # The published identifiers go into the sidecar as top-level fields too, so
    # `run.py upload` and any other tool see them without knowing about the queue.
    meta.update({"video_id": video_id, "url": url, "privacy": privacy, "uploaded_at": _now()})
    dest = _write(cfg, entry["video"], meta, "uploaded")
    return read_sidecar(dest.with_suffix(".json"))
