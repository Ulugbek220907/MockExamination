"""
The daily YouTube Short: the site uploads TestDay's own reels (the same list as Instagram, instagram_reels.json, in the
same order) to the owner's YouTube channel, one a day, with the official YouTube Data API v3 (videos.insert).

How it decides, every 10 minutes (server.py runs run_due() in a thread):
  - only between YOUTUBE_TIME (Tashkent, default 18:00) and three hours later;
  - the token only has the youtube.upload scope, so it cannot read the channel back: each upload is remembered as a
    product_events row (name "youtube_upload", dedupe_key "youtube:<file>", the video id in `detail`). Nothing goes out
    on a Tashkent day that already has one, and a reel is never uploaded twice;
  - it uploads the first reel not uploaded yet (a resumable upload of the file from public/), with a title and a
    description made from the Instagram caption (no emoji, the link written out, #Shorts);
  - after three failures in a day it stops for that day and logs an error (which reaches the owner on Telegram).

Google keeps videos from an API project it has not audited private; they become public once the audit passes (or by
hand in YouTube Studio).

Settings (Render → testday → Environment):
  YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, YOUTUBE_REFRESH_TOKEN   the OAuth client and the owner's refresh token
  YOUTUBE_SHORTS     "off" stops the uploads (on by default when the three are set)
  YOUTUBE_TIME       the Tashkent time uploads may start, HH:MM (default 18:00)
  YOUTUBE_PRIVACY    public (default), unlisted or private
"""

import datetime
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import instagram_reels

log = logging.getLogger("mockexam.youtube_shorts")

TASHKENT = instagram_reels.TASHKENT
WINDOW_MINUTES = 180
MAX_FAILURES = 3
EVENT = "youtube_upload"
TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"
LINK = "https://testday.uz/?src=yt"

_lock = threading.Lock()
_failures = {}
_last = {"at": None, "error": None, "posted": None}
_token = {"value": None, "until": 0}


class YouTubeError(Exception):
    pass


def configured():
    return all(os.environ.get(k, "").strip() for k in ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN"))


def enabled():
    return os.environ.get("YOUTUBE_SHORTS", "on").strip().lower() not in ("off", "0", "no", "false")


def post_time():
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", os.environ.get("YOUTUBE_TIME", "").strip())
    if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        return int(m.group(1)), int(m.group(2))
    return 18, 0


def privacy():
    value = os.environ.get("YOUTUBE_PRIVACY", "").strip().lower()
    return value if value in ("public", "unlisted", "private") else "public"


def _day(ts):
    return datetime.datetime.fromtimestamp(ts, TASHKENT).date()


def window(now):
    hour, minute = post_time()
    day = _day(now)
    start = datetime.datetime(day.year, day.month, day.day, hour, minute, tzinfo=TASHKENT).timestamp()
    return start, start + WINDOW_MINUTES * 60


# --------------------------------------------------------------------------
# Title and description
# --------------------------------------------------------------------------

_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D\u20E3]")


def _clean(text):
    return re.sub(r"[ \t]+", " ", _EMOJI.sub("", text)).strip()


def title(item):
    """The caption's first line without emoji (YouTube allows 100 characters; < and > are refused)."""
    line = _clean(item["caption"].splitlines()[0]).replace("<", "").replace(">", "")
    return line[:100]


def description(item):
    """The caption without emoji, with the site written out as a link and #Shorts added to the hashtags."""
    lines = [_clean(ln) for ln in item["caption"].splitlines()[1:]]
    out = []
    for ln in lines:
        ln = re.sub(r"\s*\(havola profilda\)", "", ln)
        ln = re.sub(r"(?<![/\w.])testday\.uz(?![/\w])", LINK, ln)
        if ln.startswith("#"):
            ln = ln + " #shorts" if "#shorts" not in ln.lower() else ln
        out.append(ln)
    text = "\n".join(out).strip()
    if LINK not in text:
        text = f"{text}\n\nBepul IELTS testlari: {LINK}".strip()
    text = text.replace("<", "").replace(">", "")
    return f"{title(item)}\n\n{text}"[:4900]


# --------------------------------------------------------------------------
# Google
# --------------------------------------------------------------------------

def _request(req, timeout=60):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as e:
        body = e.read() or b""
        try:
            data = json.loads(body)
            err = data.get("error")
            msg = (err.get("message") if isinstance(err, dict) else None) or data.get("error_description") or err
        except ValueError:
            msg = body[:200].decode("utf-8", "replace")
        raise YouTubeError(f"{e.code}: {msg}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise YouTubeError(str(e)) from None


def access_token():
    if _token["value"] and time.time() < _token["until"]:
        return _token["value"]
    body = urllib.parse.urlencode({
        "client_id": os.environ.get("YOUTUBE_CLIENT_ID", "").strip(),
        "client_secret": os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip(),
        "refresh_token": os.environ.get("YOUTUBE_REFRESH_TOKEN", "").strip(),
        "grant_type": "refresh_token"}).encode()
    _, _, raw = _request(urllib.request.Request(TOKEN_URL, data=body, method="POST",
                                                headers={"Content-Type": "application/x-www-form-urlencoded"}), 20)
    data = json.loads(raw or b"{}")
    if not data.get("access_token"):
        raise YouTubeError("Google did not return an access token.")
    _token.update(value=data["access_token"], until=time.time() + int(data.get("expires_in") or 3600) - 120)
    return _token["value"]


def upload(item):
    """Uploads one reel; returns {"id", "link"}. Raises YouTubeError."""
    path = os.path.join(instagram_reels.PUBLIC_DIR, *item["file"].split("/"))
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        raise YouTubeError(f"cannot read {item['file']}: {e}") from None
    meta = {"snippet": {"title": title(item), "description": description(item), "categoryId": "27",
                        "defaultLanguage": "uz", "defaultAudioLanguage": "uz",
                        "tags": ["IELTS", "IELTS Uzbekistan", "TestDay", "IELTS Shorts"]},
            "status": {"privacyStatus": privacy(), "selfDeclaredMadeForKids": False}}
    token = access_token()
    _, headers, _ = _request(urllib.request.Request(
        UPLOAD_URL, data=json.dumps(meta).encode("utf-8"), method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8",
                 "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(len(data))}), 30)
    location = headers.get("Location")
    if not location:
        raise YouTubeError("YouTube did not return an upload address.")
    _, _, raw = _request(urllib.request.Request(location, data=data, method="PUT",
                                                headers={"Authorization": f"Bearer {token}",
                                                         "Content-Type": "video/mp4"}), 300)
    video = json.loads(raw or b"{}")
    if not video.get("id"):
        raise YouTubeError("YouTube did not return a video id.")
    return {"id": video["id"], "link": f"https://youtube.com/shorts/{video['id']}",
            "privacy": (video.get("status") or {}).get("privacyStatus")}


# --------------------------------------------------------------------------
# What is uploaded (product_events rows)
# --------------------------------------------------------------------------

def uploaded(db):
    """{file: {"id", "day"}} of the reels already uploaded."""
    rows = db.select("product_events", {"name": EVENT}, order=[("id", "asc")], limit=500,
                     columns=["client_id", "detail", "day", "created_at"])
    return {r["client_id"]: {"id": r.get("detail"), "day": r.get("day")} for r in rows if r.get("client_id")}


def plan(now, db):
    done = uploaded(db)
    today = _day(now).isoformat()
    reels = []
    for i, item in enumerate(instagram_reels.queue()):
        row = done.get(item["file"])
        reels.append({"n": i + 1, "file": item["file"], "title": title(item), "uploaded": bool(row),
                      "day": (row or {}).get("day"),
                      "link": f"https://youtube.com/shorts/{row['id']}" if row and row.get("id") else None})
    return {"reels": reels, "uploadedToday": any(r["day"] == today for r in reels if r["uploaded"]),
            "next": next((r for r in reels if not r["uploaded"]), None)}


def _remember(db, item, video_id, now):
    db.insert("product_events", {"name": EVENT, "client_id": item["file"], "detail": video_id,
                                 "day": _day(now).isoformat(), "dedupe_key": f"youtube:{item['file']}"},
              ignore_conflict="dedupe_key")


def run_due(db, now=None, on_posted=None, force=False):
    """Uploads today's Short if it is time and none went out today. Returns what it uploaded, or None.
    `force` skips the time window and today's check (the admin's "upload the next one now")."""
    if not (enabled() and configured()):
        return None
    if not _lock.acquire(blocking=False):
        return None
    try:
        now = time.time() if now is None else now
        start, end = window(now)
        day = _day(now)
        if not force and (not (start <= now < end) or _failures.get(day, 0) >= MAX_FAILURES):
            return None
        try:
            state = plan(now, db)
            if (state["uploadedToday"] and not force) or not state["next"]:
                return None
            item = instagram_reels.queue()[state["next"]["n"] - 1]
            result = upload(item)
        except YouTubeError as e:
            _failures[day] = _failures.get(day, 0) + 1
            _last.update(at=now, error=str(e))
            if _failures[day] >= MAX_FAILURES:
                log.error("YouTube Short not uploaded today after %d tries: %s", _failures[day], e)
            else:
                log.warning("YouTube Short: %s (will try again)", e)
            return None
        try:
            _remember(db, item, result["id"], now)
        except Exception:
            log.exception("YouTube Short %s uploaded but not remembered", result["id"])
        posted = {"n": state["next"]["n"], "of": len(state["reels"]), "title": state["next"]["title"], **result}
        _last.update(at=now, error=None, posted=posted)
        log.info("YouTube: uploaded Short %d of %d (%s, %s)", posted["n"], posted["of"], posted["link"], posted["privacy"])
        if on_posted:
            try:
                on_posted(posted)
            except Exception:
                log.exception("YouTube Short: the after-upload message failed")
        return posted
    finally:
        _lock.release()


def status(db, now=None):
    now = time.time() if now is None else now
    hour, minute = post_time()
    out = {"enabled": enabled(), "configured": configured(), "time": f"{hour:02d}:{minute:02d}",
           "privacy": privacy(), "failuresToday": _failures.get(_day(now), 0), "lastError": _last["error"],
           "lastPosted": _last["posted"]}
    out.update(plan(now, db))
    if configured():
        try:
            access_token()
            out["tokenOk"] = True
        except YouTubeError as e:
            out["tokenOk"] = False
            out["tokenProblem"] = str(e)
    start, end = window(now)
    if out.get("uploadedToday") or now >= end:
        start += 86400
    out["nextAt"] = start if out.get("next") else None
    return out
