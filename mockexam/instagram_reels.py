"""
The daily Instagram reel: the site posts TestDay's own reels to @testdayuz, one a day, in the order of
instagram_reels.json, with Meta's official Graph API (Instagram API with Facebook Login, content publishing).

How it decides, every 10 minutes (server.py runs run_due() in a thread):
  - only between INSTAGRAM_REELS_TIME (Tashkent, default 19:00) and three hours later;
  - it reads the account's latest posts: a reel from the list counts as posted when a post starts with its
    caption's first line, and nothing goes out on a Tashkent day that already has one of them. So a deploy, a
    restart or a second server never posts twice, and nothing has to be stored;
  - it posts the first reel not posted yet: a container with the video's public URL (the site serves public/reels/;
    the URL carries the file's content hash, see video_url), then it waits until Instagram has processed the video,
    then media_publish;
  - after three failures in a day it stops for that day and logs an error (which reaches the owner on Telegram).

Settings (Render → testday → Environment):
  INSTAGRAM_TOKEN         the same token as Admin → Growth; posting also needs instagram_content_publish on it
  INSTAGRAM_REELS         "off" stops the posting (it is on by default)
  A reel with "instagram": false in instagram_reels.json is held back from Instagram (YouTube Shorts still use it);
  "youtube": false holds it back from YouTube.
  "audio": {"id": "...", "volume": 20, "video_volume": 100} adds a track from Instagram's own music library (Meta's
  Audio API, which only offers music cleared for this use). find_audio() looks a track up.
  INSTAGRAM_REELS_TIME    the Tashkent time posting may start, HH:MM (default 19:00)
  INSTAGRAM_MEDIA_BASE    where Instagram downloads the videos from (default https://www.testday.uz)
"""

import datetime
import hashlib
import json
import logging
import os
import re
import threading
import time

from . import instagram

log = logging.getLogger("mockexam.instagram_reels")

QUEUE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "instagram_reels.json")
PUBLIC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "public")
TASHKENT = datetime.timezone(datetime.timedelta(hours=5))  # no daylight saving
WINDOW_MINUTES = 180
MAX_FAILURES = 3          # a day
PROCESS_WAIT = 15 * 60    # seconds Instagram may take to process one video
POLL_EVERY = 10
RECENT = 50               # posts read to see what is already there

_lock = threading.Lock()
_failures = {}            # Tashkent date -> failed attempts
_last = {"at": None, "error": None, "posted": None}
_hashes = {}              # (path, mtime, size) -> content hash


def enabled():
    return os.environ.get("INSTAGRAM_REELS", "on").strip().lower() not in ("off", "0", "no", "false")


def post_time():
    """The Tashkent time posting may start, as (hour, minute)."""
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", os.environ.get("INSTAGRAM_REELS_TIME", "").strip())
    if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        return int(m.group(1)), int(m.group(2))
    return 19, 0


def media_base():
    base = os.environ.get("INSTAGRAM_MEDIA_BASE", "").strip().rstrip("/")
    return base if base.startswith("https://") else "https://www.testday.uz"


def video_url(item):
    """
    Where Instagram downloads a reel from: its public address plus the file's content hash (?v=..., the same
    versioning the site uses for its own files). An address nobody has asked for before the file was there: a 404
    cached at the edge while a deploy was still going out (Cloudflare keeps one for hours) cannot stand in for the
    video, and a replaced file is fetched anew.
    """
    url = f"{media_base()}/{item['file']}"
    path = os.path.join(PUBLIC_DIR, *item["file"].split("/"))
    try:
        st = os.stat(path)
        key = (path, st.st_mtime_ns, st.st_size)
        if key not in _hashes:
            with open(path, "rb") as f:
                _hashes[key] = hashlib.sha256(f.read()).hexdigest()[:16]
    except OSError:
        return url
    return f"{url}?v={_hashes[key]}"


def queue():
    with open(QUEUE_FILE, encoding="utf-8") as f:
        return json.load(f)["reels"]


def youtube_paused():
    """Why the YouTube uploads are paused ("youtube_paused" in the queue file), or "" when they run."""
    with open(QUEUE_FILE, encoding="utf-8") as f:
        return json.load(f).get("youtube_paused") or ""


def first_line(text):
    line = next((ln for ln in str(text or "").splitlines() if ln.strip()), "")
    return " ".join(line.split()).casefold()


def _day(ts):
    return datetime.datetime.fromtimestamp(ts, TASHKENT).date()


def _posted_at(media):
    try:
        return datetime.datetime.fromisoformat(str(media.get("timestamp")).replace("+0000", "+00:00")).timestamp()
    except ValueError:
        return None


def window(now):
    """The posting window of `now`'s Tashkent day, as Unix times (start, end)."""
    hour, minute = post_time()
    day = _day(now)
    start = datetime.datetime(day.year, day.month, day.day, hour, minute, tzinfo=TASHKENT).timestamp()
    return start, start + WINDOW_MINUTES * 60


def recent_media():
    data = instagram.get(f"{instagram.account_id()}/media",
                         {"limit": RECENT, "fields": "id,caption,timestamp,permalink,media_product_type"})
    return data.get("data") or []


def plan(now, media):
    """Each reel of the list with whether (and where) it is posted, the next one, and whether today has one."""
    posts = {}
    for m in media:
        key = first_line(m.get("caption"))
        if key and key not in posts:
            posts[key] = m
    reels, today = [], False
    for i, item in enumerate(queue()):
        m = posts.get(first_line(item["caption"]))
        at = _posted_at(m) if m else None
        if at and _day(at) == _day(now):
            today = True
        reels.append({"n": i + 1, "file": item["file"], "url": video_url(item),
                      "title": item["caption"].splitlines()[0].strip(), "posted": bool(m),
                      "postedAt": at, "link": (m or {}).get("permalink"), "held": item.get("instagram") is False})
    nxt = next((r for r in reels if not r["posted"] and not r["held"]), None)
    return {"reels": reels, "postedToday": today, "next": nxt}


def _volume(value, default):
    return min(100, max(1, int(default if value is None else value)))


def find_audio(query=""):
    """Tracks of Instagram's music library an app may attach to a reel (the trending ones without a query)."""
    params = {"audio_type": "music", "user_id": instagram.account_id()}
    if query:
        params["search_query"] = query
    return instagram.get("ig_audio", params).get("audio") or []


def publish(item, sleep=time.sleep, clock=time.monotonic):
    """Posts one reel and returns {"id", "link"}. Raises instagram.InstagramError."""
    account = instagram.account_id()
    params = {"media_type": "REELS", "video_url": video_url(item), "caption": item["caption"],
              "share_to_feed": "true", "thumb_offset": int(item.get("thumb_offset") or 0)}
    audio = item.get("audio")
    if audio:
        params["audio_configuration"] = json.dumps({
            "audio_id": str(audio["id"]), "audio_volume": _volume(audio.get("volume"), 20),
            "video_volume": _volume(audio.get("video_volume"), 100)})
    container = instagram.post(f"{account}/media", params)
    cid = container.get("id")
    if not cid:
        raise instagram.InstagramError("Instagram did not return a container id.")
    deadline = clock() + PROCESS_WAIT
    while True:
        status = instagram.get(cid, {"fields": "status_code,status"})
        code = status.get("status_code")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise instagram.InstagramError(f"Instagram could not process the video: {status.get('status') or code}")
        if clock() > deadline:
            raise instagram.InstagramError("Instagram took too long to process the video.")
        sleep(POLL_EVERY)
    done = instagram.post(f"{account}/media_publish", {"creation_id": cid})
    media_id = done.get("id")
    link = None
    try:
        link = instagram.get(media_id, {"fields": "permalink"}).get("permalink") if media_id else None
    except instagram.InstagramError:
        pass
    return {"id": media_id, "link": link}


def run_due(now=None, on_posted=None, sleep=time.sleep, force=False, audio=None):
    """Posts today's reel if it is time and none is posted yet. Returns what it posted, or None.
    `force` skips the time window and today's check (the admin's "post the next one now"); `audio` is the track to
    use instead of the list's."""
    if not (enabled() and instagram.configured()):
        return None
    if not _lock.acquire(blocking=False):
        return None  # one already running
    try:
        now = time.time() if now is None else now
        start, end = window(now)
        day = _day(now)
        if not force and (not (start <= now < end) or _failures.get(day, 0) >= MAX_FAILURES):
            return None
        try:
            state = plan(now, recent_media())
            if (state["postedToday"] and not force) or not state["next"]:
                return None
            item = queue()[state["next"]["n"] - 1]
            if audio:
                item = {**item, "audio": audio}
            result = publish(item, sleep=sleep)
        except instagram.InstagramError as e:
            _failures[day] = _failures.get(day, 0) + 1
            _last.update(at=now, error=str(e))
            if _failures[day] >= MAX_FAILURES:
                log.error("Instagram reel not posted today after %d tries: %s", _failures[day], e)
            else:
                log.warning("Instagram reel: %s (will try again)", e)
            return None
        posted = {"n": state["next"]["n"], "of": len(state["reels"]), "title": state["next"]["title"], **result}
        _last.update(at=now, error=None, posted=posted)
        log.info("Instagram: posted reel %d of %d (%s)", posted["n"], posted["of"], posted["link"] or posted["id"])
        if on_posted:
            try:
                on_posted(posted)
            except Exception:
                log.exception("Instagram reel: the after-post message failed")
        return posted
    finally:
        _lock.release()


def status(now=None):
    """Admin: the list and what is posted, the next time, the last problem, and whether the token may post."""
    now = time.time() if now is None else now
    hour, minute = post_time()
    out = {"enabled": enabled(), "configured": instagram.configured(), "time": f"{hour:02d}:{minute:02d}",
           "windowMinutes": WINDOW_MINUTES, "mediaBase": media_base(), "failuresToday": _failures.get(_day(now), 0),
           "lastError": _last["error"], "lastPosted": _last["posted"]}
    if not out["configured"]:
        out.update(reels=[{"n": i + 1, "file": r["file"], "title": r["caption"].splitlines()[0].strip()}
                          for i, r in enumerate(queue())])
        return out
    try:
        state = plan(now, recent_media())
        out.update(state)
    except instagram.InstagramError as e:
        out["problem"] = str(e)
    try:
        limit = instagram.get(f"{instagram.account_id()}/content_publishing_limit", {"fields": "quota_usage,config"})
        row = (limit.get("data") or [{}])[0]
        out["canPublish"] = True
        out["quotaUsage"] = row.get("quota_usage")
    except instagram.InstagramError as e:
        out["canPublish"] = False
        out["publishProblem"] = str(e)
    start, end = window(now)
    if out.get("postedToday") or now >= end:
        start += 86400
    out["nextAt"] = start if out.get("next") else None
    return out
