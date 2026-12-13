"""
Admin → Growth: how the site, the Telegram channel and Instagram are doing, on one page, with notes on what works.

  site(db)        the funnel per day for the last 14 days (Tashkent days), this week against the week before, where
                  visitors come from (the `detail` of their visit: instagram, telegram, google, direct, ...), which
                  papers and tests people start and finish.
  telegram(call)  subscribers of each channel the bot posts to, and the comments under the posts this week.
  instagram       mockexam.instagram.overview().
  build(...)      all three side by side, each kept for a while (a slow part never holds up the others), plus notes.

Every number comes from our own database or the official Telegram and Instagram APIs: nothing is scraped.
"""

import collections
import concurrent.futures
import datetime
import logging
import statistics
import time

from . import analytics, instagram, telegram_channel
from .db import iso, now
from .dbcache import Kept

log = logging.getLogger("mockexam.growth")

DAYS = 14
PAGE = 1000        # Supabase sends at most 1 000 rows per request
MAX_ROWS = 60000   # a cap, so a flood of events cannot make the page read forever
KNOWN_SOURCES = ("instagram", "telegram", "google", "yandex", "facebook", "youtube", "tiktok", "bing", "direct", "other")

SITE = Kept(120, too_old=1800)
TELEGRAM = Kept(300, too_old=3600)
INSTAGRAM = Kept(600, too_old=6 * 3600)


# --------------------------------------------------------------------------
# The site
# --------------------------------------------------------------------------

def _events(db, since):
    """The funnel events since `since`, a page at a time, with only the columns counted here."""
    rows, offset = [], 0
    where = {"name": ("in", list(analytics.FUNNEL)), "created_at": ("gte", iso(since))}
    while len(rows) < MAX_ROWS:
        page = db.select("product_events", where, order=[("id", "asc")], limit=PAGE, offset=offset or None,
                         columns=["id", "name", "day", "client_id", "user_id", "module", "test_id", "detail", "created_at"])
        rows.extend(page)
        if len(page) < PAGE:
            break
        offset += PAGE
    return rows


def site(db, days=DAYS, at=None):
    at = at or now()
    today = at.astimezone(analytics.TASHKENT).date()
    first = today - datetime.timedelta(days=days - 1)
    start = datetime.datetime.combine(first, datetime.time(), analytics.TASHKENT)
    rows = _events(db, start)
    day_list = [(first + datetime.timedelta(days=i)).isoformat() for i in range(days)]
    daily = {d: dict.fromkeys(analytics.FUNNEL, 0) for d in day_list}
    week_start = (today - datetime.timedelta(days=6)).isoformat()
    before_start = (today - datetime.timedelta(days=13)).isoformat()
    week, before = dict.fromkeys(analytics.FUNNEL, 0), dict.fromkeys(analytics.FUNNEL, 0)

    # A visit counts under the place it came from (the browser said so: its `detail`). A sign-up, a test or a payment
    # counts under the place of that browser's (or that person's) latest visit before it, in these days.
    rows.sort(key=lambda r: (str(r.get("created_at") or ""), r.get("id") or 0))
    source_of_client, source_of_user = {}, {}
    by_source = collections.defaultdict(lambda: dict.fromkeys(analytics.FUNNEL, 0))
    modules = collections.defaultdict(lambda: {"started": 0, "finished": 0})
    tests = collections.Counter()
    for r in rows:
        name, day = r["name"], str(r.get("day") or "")[:10]
        client, user = r.get("client_id"), r.get("user_id")
        if day in daily:
            daily[day][name] += 1
        if day >= week_start:
            week[name] += 1
        elif day >= before_start:
            before[name] += 1
        if name == "visit":
            source = r.get("detail") or "unknown"
            if client:
                source_of_client[client] = source
        else:
            source = source_of_client.get(client) or source_of_user.get(user) or "unknown"
        if user and client in source_of_client:
            source_of_user[user] = source_of_client[client]
        by_source[source][name] += 1
        if r.get("module") and name in ("free_test_started", "test_finished"):
            modules[r["module"]]["started" if name == "free_test_started" else "finished"] += 1
        if name == "free_test_started" and r.get("test_id"):
            tests[r["test_id"]] += 1

    sources = sorted(({"source": s, **counts} for s, counts in by_source.items()),
                     key=lambda x: (x["source"] == "unknown", -x["visit"], -x["free_test_started"]))
    return {
        "days": [{"day": d, **daily[d]} for d in day_list],
        "week": week, "weekBefore": before, "steps": list(analytics.FUNNEL),
        "sources": sources,
        "modules": [{"module": m, **modules[m]} for m in sorted(modules, key=lambda m: -modules[m]["finished"])],
        "topTests": [{"testId": t, "started": n} for t, n in tests.most_common(8)],
        "rows": len(rows), "capped": len(rows) >= MAX_ROWS,
    }


# --------------------------------------------------------------------------
# Telegram
# --------------------------------------------------------------------------

def telegram(call, hours=24 * 7):
    chans = telegram_channel.channels()
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(chans), thread_name_prefix="tg-status") as workers:
        statuses = list(workers.map(lambda c: telegram_channel.status(call, c), chans))
    comments = telegram_channel.recent(hours)
    return {
        "channels": [{"channel": s.get("channel"), "subscribers": s.get("subscribers"), "canPost": s.get("can_post"),
                      "problem": s.get("problem")} for s in statuses],
        "comments": {"hours": hours, "total": len(comments), "answered": sum(1 for c in comments if c.get("reply")),
                     "toSupport": sum(1 for c in comments if c.get("escalated")),
                     "latest": [{"at": c["at"], "from": c.get("from"), "text": (c.get("text") or "")[:200],
                                 "reply": (c.get("reply") or "")[:200] or None, "escalated": bool(c.get("escalated"))}
                                for c in sorted(comments, key=lambda c: -c["at"])[:6]]},
    }


# --------------------------------------------------------------------------
# What works: plain notes from the numbers above
# --------------------------------------------------------------------------

def _change(now_value, before_value):
    if not before_value:
        return None
    return round((now_value - before_value) / before_value * 100)


def _pct(part, whole):
    return round(part / whole * 100, 1) if whole else None


def _num(n):
    return f"{n:,}".replace(",", " ")


SOURCE_NAMES = {"instagram": "Instagram", "telegram": "Telegram", "google": "Google", "yandex": "Yandex",
                "facebook": "Facebook", "youtube": "YouTube", "tiktok": "TikTok", "bing": "Bing",
                "direct": "typed or bookmarked links", "other": "other sites"}


def _post_name(p):
    if p.get("caption"):
        return f"\"{p['caption']}\""
    try:
        return "the reel of " + datetime.date.fromisoformat(str(p.get("at"))[:10]).strftime("%-d %b")
    except ValueError:
        return "a reel"


def notes(site_part, telegram_part, instagram_part):
    """A few sentences an owner can act on, most useful first. Each says where its number comes from."""
    out = []
    ig = instagram_part if isinstance(instagram_part, dict) and instagram_part.get("configured") else None
    reels = [p for p in (ig or {}).get("recent") or [] if p["kind"] == "reel" and isinstance(p.get("views"), (int, float))]
    median = (ig or {}).get("medianReelViews")
    if reels and median:
        best = max(reels, key=lambda p: p["views"])
        out.append({"kind": "instagram", "text": f"Most-watched recent reel: {_post_name(best)} with "
                    f"{_num(best['views'])} views, {round(best['views'] / median, 1)}× the median of your last reels "
                    f"({_num(round(median))})."})
        saved = [p for p in reels if p.get("saveRate") is not None and (p.get("reach") or 0) >= 500]
        if saved:
            keeper = max(saved, key=lambda p: p["saveRate"])
            others = [p["saveRate"] for p in saved if p is not keeper]
            typical = round(statistics.median(others), 2) if others else None
            if typical is not None and keeper["saveRate"] >= 2 * max(typical, 0.01):
                out.append({"kind": "instagram", "text": f"Most saved: {_post_name(keeper)}: "
                            f"{keeper['saveRate']}% of the people it reached saved it (typical: {typical}%). Saves mean "
                            "people want to come back to it: make more of this kind."})
        watched = [p for p in reels if p.get("avgWatchSeconds") and (p.get("reach") or 0) >= 500]
        if len(watched) >= 3:
            longest = max(watched, key=lambda p: p["avgWatchSeconds"])
            out.append({"kind": "instagram", "text": f"Longest average watch: {longest['avgWatchSeconds']} s on "
                        f"{_post_name(longest)}."})
    week = (ig or {}).get("week") or {}
    if week.get("website_clicks") is not None:
        line = f"Instagram bio link taps this week: {_num(week['website_clicks'])}"
        change = _change(week["website_clicks"], ((ig or {}).get("weekBefore") or {}).get("website_clicks"))
        if change is not None:
            line += f" ({'+' if change >= 0 else ''}{change}% on the week before)"
        visits = next((s["visit"] for s in (site_part or {}).get("sources") or [] if s["source"] == "instagram"), None)
        if visits is not None:
            line += f"; the site counted {_num(visits)} visits from Instagram in {DAYS} days"
        out.append({"kind": "instagram", "text": line + "."})

    if isinstance(site_part, dict) and site_part.get("week"):
        w, b = site_part["week"], site_part.get("weekBefore") or {}
        visits = w.get("visit", 0)
        started, finished = w.get("free_test_started", 0), w.get("test_finished", 0)
        line = f"This week {_num(visits)} visitors"
        change = _change(visits, b.get("visit"))
        if change is not None:
            line += f" ({'+' if change >= 0 else ''}{change}%)"
        if visits:
            line += f"; {_pct(w.get('signup', 0), visits)}% signed up and {_num(started)} free tests were started"
        out.append({"kind": "site", "text": line + "."})
        if started >= 10 and finished / started < 0.4:
            out.append({"kind": "site", "text": f"Only {round(finished / started * 100)}% of started tests are finished: "
                        "a shorter first test or a reminder could lift this."})
        known = [s for s in site_part.get("sources") or [] if s["source"] not in ("unknown",) and s["visit"] >= 5]
        if known:
            best = max(known, key=lambda s: (s["free_test_started"] / s["visit"], s["visit"]))
            out.append({"kind": "site", "text": f"Visitors from {SOURCE_NAMES.get(best['source'], best['source'])} start a test most often: "
                        f"{_num(best['free_test_started'])} tests from {_num(best['visit'])} visits."})
        if site_part.get("modules"):
            top = site_part["modules"][0]
            out.append({"kind": "site", "text": f"{top['module'].capitalize()} is the paper people finish most "
                        f"({_num(top['finished'])} in {DAYS} days)."})

    if isinstance(telegram_part, dict):
        subs = [c for c in telegram_part.get("channels") or [] if c.get("subscribers") is not None]
        if subs:
            main = subs[0]
            c = telegram_part.get("comments") or {}
            out.append({"kind": "telegram", "text": f"{main['channel']}: {_num(main['subscribers'])} subscribers; "
                        f"{_num(c.get('total', 0))} comments this week, {_num(c.get('answered', 0))} answered by the bot."})
    return out


# --------------------------------------------------------------------------
# All of it
# --------------------------------------------------------------------------

def _part(kept, compute, force):
    try:
        value = kept.get(compute, force)
        return dict(value, keptAt=kept.wall) if isinstance(value, dict) else value
    except Exception as e:  # noqa: BLE001 - one part failing must not hide the others
        log.warning("Growth: %s", e)
        return {"error": str(e)[:300]}


def build(db, call, force=False):
    started = time.monotonic()
    parts = {
        "site": (SITE, lambda: site(db)),
        "telegram": (TELEGRAM, lambda: telegram(call)),
        "instagram": (INSTAGRAM, instagram.overview),
    }
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(parts), thread_name_prefix="growth") as workers:
        futures = {name: workers.submit(_part, kept, compute, force) for name, (kept, compute) in parts.items()}
        out = {name: f.result() for name, f in futures.items()}
    out["notes"] = notes(out["site"], out["telegram"], out["instagram"])
    out["seconds"] = round(time.monotonic() - started, 2)
    return out
