"""
The daily YouTube Short: the site uploads TestDay's own reels (the same list as Instagram, instagram_reels.json, in the
same order) to the owner's YouTube channel, one a day, with the official YouTube Data API v3 (videos.insert).

How it decides, every 10 minutes (server.py runs run_due() in a thread):
  - only between YOUTUBE_TIME (Tashkent, default 18:00) and three hours later;
  - the token only has the youtube.upload scope, so it cannot read the channel back: what is up comes from the channel's
    public feed (youtube.com/feeds/videos.xml, the latest 15 videos; a reel counts as up when a video has its title),
    plus the uploads this process made. Nothing goes out on a Tashkent day that already has one, and the next reel is
    the one after the last reel found, so a reel that drops out of the feed is not uploaded again. If the feed cannot
    be read (it can be down for a whole day), the uploads of this process and the "youtube" records in
    instagram_reels.json ({"id", "day"}, added by hand) stand in, but only when they cannot be missing one: the last
    known upload was yesterday or today, and this process has been running since before today's window. Otherwise nothing
    is uploaded that time;
  - a reel with a record counts as up even when the feed has no video with its title: that is how a reel the owner uploads
    by hand, often under another title, is written down ("id" can be left out until the video exists);
  - it uploads the first reel not uploaded yet (a resumable upload of the file from public/), with a title and a
    description made from the Instagram caption (no emoji, no link, #Shorts);
  - after three failures in a day it stops for that day and logs an error (which reaches the owner on Telegram).

Google keeps videos from an API project it has not audited private; they become public once the audit passes (or by
hand in YouTube Studio).

Settings (Render → testday → Environment):
  YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, YOUTUBE_REFRESH_TOKEN   the OAuth client and the owner's refresh token
  YOUTUBE_SHORTS     "off" stops the uploads (on by default when the three are set)
                     ("youtube_paused": "why" at the top of instagram_reels.json stops them too; Instagram goes on.
                     Take it out and the reels continue one a day from the first one not uploaded)
  YOUTUBE_TIME       the Tashkent time uploads may start, HH:MM (default 18:00)
  YOUTUBE_PRIVACY    public (default), unlisted or private
  YOUTUBE_CHANNEL_ID the channel whose feed is read (default: @Testdayuz)
  YOUTUBE_LONG_DAYS  Tashkent weekdays kept for the long videos, when no Short goes out, for example
                     "tue,fri" (default "none": a Short every day). A long video scheduled through youtube_long
                     keeps its own day free either way.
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
import xml.etree.ElementTree as ET

from . import instagram_reels

log = logging.getLogger("mockexam.youtube_shorts")

TASHKENT = instagram_reels.TASHKENT
WINDOW_MINUTES = 180
MAX_FAILURES = 3
FEED_URL = "https://www.youtube.com/feeds/videos.xml?channel_id={}"
SHORTS_FEED_URL = "https://www.youtube.com/feeds/videos.xml?playlist_id=UUSH{}"   # the channel id without its "UC"
CHANNEL_ID = "UC_XG3xQCR3m7AG-sFHhpcqg"   # @Testdayuz
TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"

_started = time.time()    # when this process began: what it uploaded before a restart is not in _done
_lock = threading.Lock()
_failures = {}
_last = {"at": None, "error": None, "posted": None}
_token = {"value": None, "until": 0}
_done = {}                # title -> {"id", "at"}: uploads made by this process
_skip = set()             # Tashkent dates with a long video scheduled (youtube_long), when no Short goes out


def skip_day(day):
    """No Short on this Tashkent date (a long video comes out that day)."""
    _skip.add(day)


def _no_short(day):
    return day.weekday() in long_days() or day in _skip


class YouTubeError(Exception):
    pass


def configured():
    return all(os.environ.get(k, "").strip() for k in ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN"))


def enabled():
    if instagram_reels.youtube_paused():
        return False
    return os.environ.get("YOUTUBE_SHORTS", "on").strip().lower() not in ("off", "0", "no", "false")


def post_time():
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", os.environ.get("YOUTUBE_TIME", "").strip())
    if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        return int(m.group(1)), int(m.group(2))
    return 18, 0


_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def long_days():
    """Weekday numbers (Monday 0) with a long video and no Short."""
    value = (os.environ.get("YOUTUBE_LONG_DAYS", "").strip() or "none").lower()
    return {_WEEKDAYS.index(d[:3]) for d in re.split(r"[\s,]+", value) if d[:3] in _WEEKDAYS}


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
    """The caption without emoji, with #Shorts added to the hashtags. No web address: YouTube does not make links in a
    Short's description work and marks them in red, so the site is only named."""
    out = []
    for ln in item["caption"].splitlines()[1:]:
        ln = re.sub(r"\s*\(havola profilda\)", "", _clean(ln))
        ln = re.sub(r"(?:https?://)?(?:www\.)?testday\.uz(?:/\S*)?", "TestDay", ln)
        if ln.startswith("#") and "#shorts" not in ln.lower():
            ln += " #shorts"
        out.append(ln)
    text = "\n".join(out).strip().replace("<", "").replace(">", "")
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
# What is uploaded (the channel's public feed)
# --------------------------------------------------------------------------

def channel_id():
    return os.environ.get("YOUTUBE_CHANNEL_ID", "").strip() or CHANNEL_ID


def feed():
    """{title: {"id", "at"}} of the channel's latest public videos. Raises YouTubeError.
    The channel's feed is sometimes down (503) while the feed of its Shorts works, so that one is the second try; when
    it is empty that is an error too, or every reel would look new."""
    try:
        return _read_feed(FEED_URL.format(channel_id()))
    except YouTubeError as e:
        try:
            videos = _read_feed(SHORTS_FEED_URL.format(channel_id()[2:]))
        except YouTubeError:
            videos = {}
        if not videos:
            raise e
        return videos


def _read_feed(url):
    _, _, raw = _request(urllib.request.Request(url, headers={"User-Agent": "TestDay/1.0"}), 20)
    ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        raise YouTubeError("the channel feed is not XML") from None
    out = {}
    for e in root.findall("a:entry", ns):
        t = " ".join((e.findtext("a:title", "", ns) or "").split()).casefold()
        try:
            at = datetime.datetime.fromisoformat(e.findtext("a:published", "", ns)).timestamp()
        except ValueError:
            at = None
        if t and t not in out:
            out[t] = {"id": e.findtext("yt:videoId", "", ns), "at": at}
    return out


def _records(now):
    """The uploads written down by hand in the queue, up to today: title -> {"id", "at"}."""
    out = {}
    for item in instagram_reels.queue():
        record = item.get("youtube")
        if isinstance(record, dict) and record["day"] <= _day(now).isoformat():
            noon = datetime.datetime.combine(datetime.date.fromisoformat(record["day"]), datetime.time(12), TASHKENT)
            out[_key(title(item))] = {"id": record.get("id"), "at": noon.timestamp()}
    return out


def known(now):
    """The same as feed(), from the site's own records, or None when an upload could be missing from them (see above)."""
    out = _records(now)
    out.update(_done)
    if not out or _started >= window(now)[0]:
        return None
    last = max(_day(v["at"]) for v in out.values())
    return out if 0 <= (_day(now) - last).days <= 1 else None


def _key(text):
    return " ".join(text.split()).casefold()


def plan(now, videos=None):
    """Each reel with whether (and where) it is up, the next one, and whether today has one."""
    problem = None
    if videos is None:
        try:
            videos = feed()
        except YouTubeError as e:
            videos, problem = known(now), str(e)
            if videos is None:
                raise
            log.warning("YouTube Short: the channel feed is down (%s); using the site's own records", problem[:60])
    videos = {**_records(now), **videos, **_done}
    reels, last = [], -1
    for i, item in enumerate(instagram_reels.queue()):
        v = videos.get(_key(title(item)))
        if v:
            last = i
        reels.append({"n": i + 1, "file": item["file"], "title": title(item), "uploaded": bool(v),
                      "held": item.get("youtube") is False,
                      "day": _day(v["at"]).isoformat() if v and v.get("at") else None,
                      "link": f"https://youtube.com/shorts/{v['id']}" if v and v.get("id") else None})
    today = _day(now).isoformat()
    return {"reels": reels, "uploadedToday": any(r["day"] == today for r in reels),
            "next": next((r for r in reels[last + 1:] if not r["held"]), None), "feedProblem": problem}


def run_due(db=None, now=None, on_posted=None, force=False):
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
        if not force and (not (start <= now < end) or _failures.get(day, 0) >= MAX_FAILURES
                          or _no_short(day)):
            return None
        try:
            state = plan(now)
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
        _done[_key(title(item))] = {"id": result["id"], "at": now}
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


def status(db=None, now=None):
    now = time.time() if now is None else now
    hour, minute = post_time()
    out = {"enabled": enabled(), "paused": instagram_reels.youtube_paused(), "configured": configured(), "time": f"{hour:02d}:{minute:02d}",
           "privacy": privacy(), "failuresToday": _failures.get(_day(now), 0), "lastError": _last["error"],
           "lastPosted": _last["posted"]}
    try:
        out.update(plan(now))
    except YouTubeError as e:
        out["problem"] = f"cannot read the channel feed: {e}"
    if configured():
        try:
            access_token()
            out["tokenOk"] = True
        except YouTubeError as e:
            out["tokenOk"] = False
            out["tokenProblem"] = str(e)
    out["longDays"] = sorted(_WEEKDAYS[d] for d in long_days())
    out["longDates"] = sorted(d.isoformat() for d in _skip)
    start, end = window(now)
    if out.get("uploadedToday") or now >= end:
        start += 86400
    for _ in range(7):
        if not _no_short(_day(start)):
            break
        start += 86400
    out["nextAt"] = start if out.get("next") else None
    return out
