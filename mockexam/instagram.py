"""
Instagram numbers for Admin → Growth, read with Meta's official Graph API (Instagram API with Facebook Login).
Nothing here posts, comments or changes anything on Instagram; post() is the one write, used by instagram_reels.py
(the daily reel), which needs instagram_content_publish on the token as well.

Settings (Render → testday → Environment):
  INSTAGRAM_TOKEN       a long-lived token of a Meta system user with instagram_basic and instagram_manage_insights.
                        It is sent in a header only: never in a URL, a log line or an answer.
  INSTAGRAM_ACCOUNT_ID  the Instagram business account to read (default: @testdayuz, 17841410163335240).

overview() makes about 17 calls side by side (the profile, two weeks of account totals, new followers per day, the
last posts and each post's numbers); the Growth page keeps the result for ten minutes.
"""

import concurrent.futures
import datetime
import json
import os
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request

from . import pool

GRAPH = "https://graph.facebook.com/v21.0"
DEFAULT_ACCOUNT = "17841410163335240"  # @testdayuz
POSTS = 12
TIMEOUT = 15

ACCOUNT_TOTALS = ("reach", "views", "profile_views", "website_clicks", "accounts_engaged")
REEL_METRICS = ("views", "reach", "saved", "shares", "total_interactions", "ig_reels_avg_watch_time")
POST_METRICS = ("views", "reach", "saved", "shares", "total_interactions")
POST_METRICS_OLD = ("reach", "saved", "shares", "total_interactions")  # for a post that has no "views"


class InstagramError(Exception):
    pass


def token():
    return os.environ.get("INSTAGRAM_TOKEN", "").strip()


def account_id():
    value = os.environ.get("INSTAGRAM_ACCOUNT_ID", "").strip()
    return value if value.isdigit() else DEFAULT_ACCOUNT


def configured():
    return bool(token())


def get(path, params=None):
    """One Graph API read. Raises InstagramError with Instagram's own message (which never holds the token)."""
    return _call("GET", path, params)


def post(path, params=None):
    """One Graph API write (form fields in the body, the token in the header). Errors as in get()."""
    return _call("POST", path, params)


def _call(method, path, params):
    tok = token()
    if not tok:
        raise InstagramError("INSTAGRAM_TOKEN is not set on this server.")
    query = urllib.parse.urlencode(params or {})
    headers = {"Authorization": f"Bearer {tok}", "Accept": "application/json"}
    if method == "POST":
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        req = urllib.request.Request(f"{GRAPH}/{path}", method="POST", data=query.encode("utf-8"), headers=headers)
    else:
        req = urllib.request.Request(f"{GRAPH}/{path}" + (f"?{query}" if query else ""), method="GET", headers=headers)
    try:
        with pool.urlopen(req, timeout=TIMEOUT) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read() or b"{}").get("error") or {}
        except ValueError:
            err = {}
        raise InstagramError(f"Instagram said: {str(err.get('message') or e.reason)[:240]} "
                             f"(code {err.get('code', e.code)})") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise InstagramError(f"Instagram could not be reached: {getattr(e, 'reason', e)}") from None


def _totals(account, since, until):
    """Account totals between two Unix times: reach, views, profile views, bio link taps, accounts engaged."""
    data = get(f"{account}/insights", {"metric": ",".join(ACCOUNT_TOTALS), "period": "day", "metric_type": "total_value",
                                       "since": int(since), "until": int(until)})
    return {m["name"]: (m.get("total_value") or {}).get("value") for m in data.get("data") or []}


def _new_followers(account, days, until):
    """New followers per day (Instagram's days end at midnight Pacific time; it reports them a day or two late)."""
    data = get(f"{account}/insights", {"metric": "follower_count", "period": "day",
                                       "since": int(until - days * 86400), "until": int(until)})
    out = []
    for metric in data.get("data") or []:
        for v in metric.get("values") or []:
            try:
                end = datetime.datetime.fromisoformat(str(v["end_time"]).replace("+0000", "+00:00"))
            except (KeyError, ValueError):
                continue
            out.append({"day": (end - datetime.timedelta(days=1)).date().isoformat(), "value": int(v.get("value") or 0)})
    return out


def _caption(text):
    line = next((ln.strip() for ln in str(text or "").splitlines() if ln.strip() and not ln.strip().startswith("#")), "")
    return line if len(line) <= 90 else line[:89].rstrip() + "…"


def _kind(media):
    if media.get("media_product_type") == "REELS":
        return "reel"
    return {"CAROUSEL_ALBUM": "carousel", "IMAGE": "photo", "VIDEO": "video"}.get(media.get("media_type"), "post")


def _post_numbers(media):
    """One post's numbers. Instagram refuses a metric a kind of post does not have, so a post falls back to fewer."""
    tries = [REEL_METRICS] if _kind(media) == "reel" else [POST_METRICS, POST_METRICS_OLD]
    last = None
    for metrics in tries:
        try:
            data = get(f"{media['id']}/insights", {"metric": ",".join(metrics)})
            return {m["name"]: ((m.get("values") or [{}])[0]).get("value") for m in data.get("data") or []}
        except InstagramError as e:
            last = e
    return {"error": str(last)}


def _post(media, numbers):
    watch = numbers.get("ig_reels_avg_watch_time")
    reach = numbers.get("reach") or 0
    saved, shares = numbers.get("saved"), numbers.get("shares")
    return {
        "id": media.get("id"), "kind": _kind(media), "caption": _caption(media.get("caption")),
        "url": media.get("permalink"), "at": media.get("timestamp"),
        "likes": media.get("like_count"), "comments": media.get("comments_count"),
        "views": numbers.get("views"), "reach": numbers.get("reach"), "saved": saved, "shares": shares,
        "interactions": numbers.get("total_interactions"),
        "avgWatchSeconds": round(watch / 1000, 1) if isinstance(watch, (int, float)) else None,
        "saveRate": round(saved / reach * 100, 2) if reach and saved is not None else None,
        "shareRate": round(shares / reach * 100, 2) if reach and shares is not None else None,
        "error": numbers.get("error"),
    }


def overview(at=None):
    """Everything the Growth page shows about Instagram. Parts that fail are reported in `problems`, not raised."""
    if not configured():
        return {"configured": False}
    account = account_id()
    until = int(at if at is not None else time.time())
    week = 7 * 86400
    jobs = {
        "profile": lambda: get(account, {"fields": "username,followers_count,media_count"}),
        "week": lambda: _totals(account, until - week, until),
        "weekBefore": lambda: _totals(account, until - 2 * week, until - week),
        "newFollowers": lambda: _new_followers(account, 28, until),
        "media": lambda: get(f"{account}/media", {"limit": POSTS, "fields": "id,caption,media_type,media_product_type,"
                                                  "timestamp,permalink,like_count,comments_count"}),
    }
    out, problems = {"configured": True}, []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8, thread_name_prefix="instagram") as workers:
        futures = {name: workers.submit(job) for name, job in jobs.items()}
        results = {}
        for name, future in futures.items():
            try:
                results[name] = future.result()
            except InstagramError as e:
                problems.append(f"{name}: {e}")
        media = (results.get("media") or {}).get("data") or []
        numbers = list(workers.map(_post_numbers, media))
    profile = results.get("profile")
    if profile is None and len(problems) == len(jobs):
        raise InstagramError(problems[0].split(": ", 1)[1])
    profile = profile or {}
    posts = [_post(m, n) for m, n in zip(media, numbers)]
    views = [p["views"] for p in posts if p["kind"] == "reel" and isinstance(p["views"], (int, float))]
    out.update({
        "username": profile.get("username"), "followers": profile.get("followers_count"),
        "posts": profile.get("media_count"),
        "week": results.get("week"), "weekBefore": results.get("weekBefore"),
        "newFollowers": results.get("newFollowers") or [],
        "recent": posts, "medianReelViews": statistics.median(views) if views else None,
        "problems": problems + [f"post {p['id']}: {p['error']}" for p in posts if p.get("error")],
    })
    return out
