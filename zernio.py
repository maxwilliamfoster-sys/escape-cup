"""Zernio (zernio.com): posts the match videos that carry a real TikTok sound, because Buffer cannot attach one.

Everything is limited to this bot's own TikTok account by username. Without ZERNIO_API_KEY, or while the account is not
connected there, target_account() is None and every video goes out through Buffer with its own music, exactly as before.
Post ids get the prefix "z:", so publish.py knows which service a post in the bracket log lives on.
"""
import os
from datetime import datetime, timedelta, timezone

import requests

API = "https://zernio.com/api/v1"
USERNAME = os.environ.get("ZERNIO_TIKTOK_USERNAME") or "5lmvill"
PREFIX = "z:"
UNSENT = ("scheduled", "publishing")
STATUS = {"published": "sent", "failed": "error", "partial": "error", "publishing": "sending"}     # -> Buffer's words


class ZernioError(RuntimeError):
    pass


class NoAccess(ZernioError):
    """No key, or the key was refused: Zernio is switched off, which is not the same as Zernio being down."""


class Unsure(ZernioError):
    """The request may or may not have created a post."""


def on():
    return bool(os.environ.get("ZERNIO_API_KEY"))


def call(method, path, **kw):
    if not on():
        raise NoAccess("ZERNIO_API_KEY not set")
    try:
        r = requests.request(method, API + path, headers={"Authorization": f"Bearer {os.environ['ZERNIO_API_KEY']}"}, timeout=60, **kw)
    except requests.RequestException as e:
        raise Unsure(f"{method} {path}: {type(e).__name__}") from None
    if r.status_code in (401, 402, 403):
        raise NoAccess(f"{method} {path} -> {r.status_code}")
    if not r.ok:
        raise (Unsure if r.status_code >= 500 else ZernioError)(f"{method} {path} -> {r.status_code} {r.text[:200]}")
    return r.json() if r.content else {}


def target_account():
    """Zernio's id for this bot's TikTok, or None while it is not connected (or needs reconnecting)."""
    for a in call("GET", "/accounts")["accounts"]:
        if (a.get("platform") == "tiktok" and a.get("isActive", True) and not a.get("needsReconnection")
                and (a.get("username") or "").lower().lstrip("@") == USERNAME.lower()):
            return a["_id"]
    return None


def _mine(post):
    for p in post.get("platforms", []):
        acc = p.get("accountId")
        name = (acc.get("username") if isinstance(acc, dict) else None) or p.get("username") or ""
        if name.lower().lstrip("@") == USERNAME.lower():
            return True
    return False


def pending_posts(now=None):
    """Our posts still waiting, in the shape publish.pending_posts returns. By username, so they are still seen while the
    account needs reconnecting."""
    now, fmt = now or datetime.now(timezone.utc), "%Y-%m-%dT%H:%M:%SZ"
    data = call("GET", "/posts", params={"limit": 200, "fromDate": (now - timedelta(hours=2)).strftime(fmt),
                                         "toDate": (now + timedelta(days=5)).strftime(fmt)})
    return [{"id": PREFIX + p["_id"], "dueAt": p["scheduledFor"], "text": p.get("content") or ""}
            for p in data.get("posts", []) if _mine(p) and p.get("status") in UNSENT and p.get("scheduledFor")]


def get_post(pid):
    """One post in Buffer's words, or None if it was deleted on Zernio."""
    try:
        p = call("GET", f"/posts/{pid[len(PREFIX):]}")
    except ZernioError as e:
        if "-> 404" in str(e):
            return None
        raise
    p = p.get("post", p)
    t = next((x for x in p.get("platforms", []) if x.get("platform") == "tiktok"), {})
    return {"id": pid, "status": STATUS.get(p.get("status"), p.get("status")), "dueAt": p.get("scheduledFor"),
            "sentAt": t.get("publishedAt") or p.get("publishedAt"), "externalLink": t.get("platformPostUrl"),
            "error": {"message": t.get("errorMessage") or "TikTok refused the post"}}


def delete_post(pid):
    call("DELETE", f"/posts/{pid[len(PREFIX):]}")


def upload(path):
    pre = call("POST", "/media/presign", json={"filename": os.path.basename(path), "contentType": "video/mp4",
                                               "size": os.path.getsize(path)})
    if not (pre.get("uploadUrl") and pre.get("publicUrl")):
        raise ZernioError("presign returned no upload link")
    try:
        with open(path, "rb") as fh:
            r = requests.put(pre["uploadUrl"], data=fh, headers={"Content-Type": "video/mp4"}, timeout=300)
    except requests.RequestException as e:      # its text holds the signed upload link, and this repo's logs are public
        raise ZernioError(f"upload: {type(e).__name__}") from None
    if not r.ok:
        raise ZernioError(f"upload -> {r.status_code}")
    return pre["publicUrl"]


def schedule(account_id, video_url, caption, due, sound, thumb_ms=2500):
    """Schedule one uploaded video with a TikTok sound. sound = tiktok_sounds.settings(...). Returns the prefixed post id."""
    base = {"privacyLevel": "PUBLIC_TO_EVERYONE", "allowComment": True, "allowDuet": True, "allowStitch": True,
            "contentPreviewConfirmed": True, "expressConsentGiven": True, "videoMadeWithAi": False,
            "videoCoverTimestampMs": thumb_ms}
    post = call("POST", "/posts", json={
        "content": caption, "mediaItems": [{"url": video_url, "type": "video"}],
        "platforms": [{"platform": "tiktok", "accountId": account_id, "platformSpecificData": base}],
        "scheduledFor": due.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "tiktokSettings": {**base, **sound}})
    post = post.get("post", post)
    if not post.get("_id"):
        raise Unsure("Zernio returned no post id")
    return PREFIX + post["_id"]


def sent_posts(account_id):
    """{prefixed id: post} with its numbers, in the shape analytics.collect reads from Buffer."""
    out, page = {}, 1
    while page <= 3:
        d = call("GET", "/analytics", params={"limit": 100, "page": page, "accountId": account_id})
        for p in d.get("posts", []):
            if not p.get("latePostId"):
                continue
            a = p.get("analytics") or {}
            watch, pid = a.get("igReelsAvgWatchTime"), PREFIX + p["latePostId"]
            m = {k: a.get(k) for k in ("views", "likes", "comments", "shares", "saves")}
            if watch:
                m["averageTimeWatched"] = round(watch / 1000, 1)
            out[pid] = {"id": pid, "externalLink": p.get("platformPostUrl"), "text": p.get("content") or "",
                        "metricsUpdatedAt": a.get("lastUpdated"), "metrics": {k: v for k, v in m.items() if v is not None}}
        if page >= (d.get("pagination") or {}).get("pages", 1):
            break
        page += 1
    return out
