"""
Long YouTube videos, uploaded by the owner's scripts through the site (the site holds the YouTube OAuth token).

A long video is too big for one request (the server takes about 4 MB a request), so it comes in pieces:
  1. POST /api/admin/youtube/long/part?file=<id>&n=<i>   the raw bytes of piece i (0, 1, 2 ...), each under 4 MB;
     piece n must follow piece n-1 (a piece sent twice is ignored), so a broken upload can go on from where it stopped.
  2. POST /api/admin/youtube/long   {"file", "size", "sha256", "title", "description", "tags", "publishAt",
     "thumbnail"?: <another file id>}: checks the file and uploads it to YouTube in the background (a resumable upload
     in 8 MB pieces). With publishAt (an ISO time) the video stays private and YouTube publishes it at that time.
     {"video": <YouTube id>, "thumbnail": <file id>} instead gives a video already on YouTube a new thumbnail.
  3. GET /api/admin/youtube/long   how the job is going: state (uploading, done, failed), the video link, the error.

On the Tashkent day the video is published no daily Short goes out (youtube_shorts.skip_day), as the owner asked.
The pieces live in a temporary folder and are removed after the job.
"""

import datetime
import hashlib
import http.client
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.parse
import urllib.request

from . import youtube_shorts

log = logging.getLogger("mockexam.youtube_long")

DIR = os.path.join(tempfile.gettempdir(), "testday-youtube-long")
MAX_FILE_BYTES = 2 * 1024 ** 3          # YouTube takes far more; this keeps the disk safe
CHUNK = 8 * 1024 * 1024                 # resumable upload piece (a multiple of 256 KiB)
UPLOAD_URL = ("https://www.googleapis.com/upload/youtube/v3/videos"
              "?uploadType=resumable&part=snippet,status&notifySubscribers=true")
THUMB_URL = "https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={}"

MAX_THUMB_BYTES = 2 * 1024 * 1024      # YouTube's own limit
_ID = re.compile(r"[a-z0-9]{8,40}")
_VIDEO = re.compile(r"[\w-]{11}", re.ASCII)
_lock = threading.Lock()
_parts = {}       # file id -> next piece number
_job = {"state": None}


class LongError(Exception):
    pass


def _path(file_id):
    if not _ID.fullmatch(file_id or ""):
        raise LongError("file must be 8 to 40 lowercase letters and digits")
    return os.path.join(DIR, file_id)


def add_part(file_id, n, data):
    """Appends piece n of a file. Returns {"next", "size"}."""
    path = _path(file_id)
    if not data:
        raise LongError("empty piece")
    with _lock:
        os.makedirs(DIR, exist_ok=True)
        expected = _parts.get(file_id, 0)
        if n == 0:
            if os.path.exists(path):
                os.remove(path)                   # (re)starting the file
            expected = 0
        if n < expected:
            return {"next": expected, "size": os.path.getsize(path)}
        if n != expected:
            raise LongError(f"piece {expected} comes next, not {n}")
        size = os.path.getsize(path) if os.path.exists(path) else 0
        if size + len(data) > MAX_FILE_BYTES:
            raise LongError("the file is too big")
        with open(path, "ab") as f:
            f.write(data)
        _parts[file_id] = n + 1
        return {"next": n + 1, "size": size + len(data)}


def _check_file(file_id, size=None, sha256=None):
    path = _path(file_id)
    if not os.path.exists(path):
        raise LongError(f"no file {file_id}")
    real = os.path.getsize(path)
    if size is not None and int(size) != real:
        raise LongError(f"{file_id} has {real} bytes, not {size}")
    if sha256:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1024 * 1024), b""):
                h.update(block)
        if h.hexdigest() != sha256.lower():
            raise LongError(f"{file_id} does not match its sha256")
    return path, real


def _publish_at(value):
    if not value:
        return None
    try:
        at = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise LongError("publishAt must be an ISO time, like 2026-12-21T09:00:00+05:00") from None
    if at.tzinfo is None:
        raise LongError("publishAt needs a time zone")
    if at.timestamp() < time.time() + 15 * 60:
        raise LongError("publishAt must be at least 15 minutes ahead")
    return at


def _clean(text, limit):
    return (text or "").replace("<", "").replace(">", "").strip()[:limit]


def start(req, on_done=None):
    """Checks the request and starts the upload in the background. Returns the job."""
    if not youtube_shorts.configured():
        raise LongError("YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET and YOUTUBE_REFRESH_TOKEN are not all set")
    title = _clean(req.get("title"), 100)
    if not title:
        raise LongError("title is missing")
    path, size = _check_file(req.get("file"), req.get("size"), req.get("sha256"))
    thumb = _check_file(req["thumbnail"])[0] if req.get("thumbnail") else None
    at = _publish_at(req.get("publishAt"))
    tags = [t for t in (req.get("tags") or []) if isinstance(t, str)][:30]
    meta = {"snippet": {"title": title, "description": _clean(req.get("description"), 4900), "categoryId": "27",
                        "defaultLanguage": "uz", "defaultAudioLanguage": "uz", "tags": tags},
            "status": {"privacyStatus": "private" if at else youtube_shorts.privacy(),
                       "selfDeclaredMadeForKids": False}}
    if at:
        meta["status"]["publishAt"] = at.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with _lock:
        if _job.get("state") == "uploading":
            raise LongError("another long video is uploading")
        _job.clear()
        _job.update(state="uploading", title=title, size=size, sent=0, startedAt=time.time(),
                    publishAt=meta["status"].get("publishAt"))
    threading.Thread(target=_run, args=(path, size, meta, thumb, at, on_done), daemon=True).start()
    return status()


def _resumable_put(location, token, path, size):
    """Sends the file in CHUNK pieces; returns the video resource."""
    url = urllib.parse.urlsplit(location)
    sent = 0
    with open(path, "rb") as f:
        while sent < size:
            piece = f.read(CHUNK)
            end = sent + len(piece) - 1
            for attempt in range(4):
                conn = http.client.HTTPSConnection(url.netloc, timeout=300)
                try:
                    conn.request("PUT", url.path + ("?" + url.query if url.query else ""), body=piece, headers={
                        "Authorization": f"Bearer {token}", "Content-Type": "video/mp4",
                        "Content-Length": str(len(piece)), "Content-Range": f"bytes {sent}-{end}/{size}"})
                    resp = conn.getresponse()
                    body = resp.read()
                except (OSError, http.client.HTTPException) as e:
                    if attempt == 3:
                        raise youtube_shorts.YouTubeError(f"upload stopped: {e}") from None
                    time.sleep(5 * (attempt + 1))
                    continue
                finally:
                    conn.close()
                if resp.status in (200, 201):
                    _job["sent"] = size
                    return json.loads(body or b"{}")
                if resp.status == 308:
                    rng = resp.getheader("Range")      # bytes=0-N: what YouTube has
                    have = int(rng.rsplit("-", 1)[1]) + 1 if rng else 0
                    if have != end + 1:
                        f.seek(have)
                    sent = have
                    _job["sent"] = sent
                    break
                if resp.status >= 500 and attempt < 3:
                    time.sleep(5 * (attempt + 1))
                    continue
                raise youtube_shorts.YouTubeError(f"{resp.status}: {body[:300].decode('utf-8', 'replace')}")
    raise youtube_shorts.YouTubeError("YouTube did not confirm the upload")


def _send_thumbnail(video_id, path):
    with open(path, "rb") as f:
        img = f.read()
    youtube_shorts._request(urllib.request.Request(
        THUMB_URL.format(video_id), data=img, method="POST",
        headers={"Authorization": f"Bearer {youtube_shorts.access_token()}",
                 "Content-Type": "image/png" if img[:4] == b"\x89PNG" else "image/jpeg"}), 60)


def set_thumbnail(video_id, file_id):
    """Replaces the thumbnail of a video that is already on YouTube. Returns {"video", "link", "thumbnail"}."""
    if not youtube_shorts.configured():
        raise LongError("YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET and YOUTUBE_REFRESH_TOKEN are not all set")
    if not _VIDEO.fullmatch(video_id or ""):
        raise LongError("video must be a YouTube video id")
    path, size = _check_file(file_id)
    if size > MAX_THUMB_BYTES:
        raise LongError("a thumbnail must be under 2 MB")
    try:
        _send_thumbnail(video_id, path)
    except youtube_shorts.YouTubeError as e:
        raise LongError(f"YouTube did not take the thumbnail: {e}") from None
    with _lock:
        os.remove(path)
        _parts.pop(file_id, None)
    return {"video": video_id, "link": f"https://youtu.be/{video_id}", "thumbnail": "set"}


def _run(path, size, meta, thumb, at, on_done):
    try:
        token = youtube_shorts.access_token()
        _, headers, _ = youtube_shorts._request(urllib.request.Request(
            UPLOAD_URL, data=json.dumps(meta).encode("utf-8"), method="POST",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8",
                     "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)}), 30)
        location = headers.get("Location")
        if not location:
            raise youtube_shorts.YouTubeError("YouTube did not return an upload address")
        video = _resumable_put(location, token, path, size)
        if not video.get("id"):
            raise youtube_shorts.YouTubeError("YouTube did not return a video id")
        _job.update(id=video["id"], link=f"https://youtu.be/{video['id']}",
                    privacy=(video.get("status") or {}).get("privacyStatus"))
        if at:
            youtube_shorts.skip_day(at.astimezone(youtube_shorts.TASHKENT).date())
        if thumb:
            try:
                _send_thumbnail(video["id"], thumb)
                _job["thumbnail"] = "set"
            except youtube_shorts.YouTubeError as e:
                _job["thumbnail"] = f"not set: {e}"
        _job.update(state="done", finishedAt=time.time())
        log.info("YouTube: long video uploaded (%s, publish %s)", _job["link"], meta["status"].get("publishAt"))
        if on_done:
            try:
                on_done(dict(_job))
            except Exception:
                log.exception("YouTube long video: the after-upload message failed")
    except (youtube_shorts.YouTubeError, OSError) as e:
        _job.update(state="failed", error=str(e), finishedAt=time.time())
        log.error("YouTube long video not uploaded: %s", e)
    finally:
        shutil.rmtree(DIR, ignore_errors=True)
        _parts.clear()


def status():
    return dict(_job)
