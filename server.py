#!/usr/bin/env python3
"""
Mock exam platform server (Tornado).

Serves the single-page app from public/ and a JSON API:

  GET  /api/health                     health check for the host
  GET  /api/config                     public feature flags (AI marking, sign-in methods, site name)
  GET  /api/tests                      dashboard summaries of every published test (with free/premium)
  GET  /api/tests/<id>                 one test, WITHOUT answer keys / model answers / transcripts
  POST /api/reading/<id>/submit        mark a reading test, store the attempt, return results
  POST /api/listening/<id>/submit      mark a listening test (results include the transcript)
  POST /api/writing/<id>/submit        analyse (and optionally AI-mark) a writing test
  /api/speaking/...                    record a speaking test and play it back (see mockexam/api.py)
  GET  /api/history[?clientId=<uuid>][&offset=N]  recent attempts, 20 at a time: the account's, or this browser's
  GET  /api/admin/stats                totals (admin session or ADMIN_TOKEN)
  POST /api/admin/refresh              reload test content (admin session or ADMIN_TOKEN)
  POST /api/admin/sync-content         upload new and changed tests from content/ to Supabase; GET shows progress
  /api/auth, /api/me, /api/orders, /api/pay, /api/examiners, /api/checks, /api/examiner, /api/admin/*
                                       accounts, payments and examiner checks (see mockexam/api.py)

Free tests (the first of each module) are open to everyone. Other tests, and
their audio, need the monthly plan.

Configuration is entirely through environment variables – see .env.example.
"""

import asyncio
import collections
import concurrent.futures
import datetime
import hashlib
import hmac
import html
import json
import logging
import mimetypes
import os
import re
import secrets
import sys
import threading
import time

import tornado.ioloop
import tornado.web

mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("font/woff", ".woff")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/manifest+json", ".webmanifest")


def load_dotenv(path):
    """Minimal .env support for local development (real env vars always win)."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

from mockexam import accounts, ai, ai_safety, ai_usage, analytics, dbcache, guard, telegram_bot, api, auth, billing, content, content_sync, google_signin, instagram, instagram_reels, notify, pool, practice, scoring, seo, speaking, speaking_adaptive, speaking_ai, storage, writing, youtube_shorts  # noqa: E402
from mockexam.web import (  # noqa: E402
    ADMIN_TOKEN, MAX_BODY_BYTES, SECURITY_HEADERS, SESSION_COOKIE, SESSION_DAYS, BaseHandler, in_thread,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("mockexam")

PORT = int(os.environ.get("PORT", 8080))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PUBLIC_DIR = os.path.join(BASE_DIR, "public")
SITE_NAME = os.environ.get("SITE_NAME", "TestDay")
# Support address on the legal pages and receipts: CONTACT_EMAIL, or until it is set the first address in ADMIN_EMAILS (the
# owner's, from the environment: no personal address is kept in the source).
CONTACT_EMAIL = (os.environ.get("CONTACT_EMAIL", "").strip()
                 or next((e.strip() for e in os.environ.get("ADMIN_EMAILS", "").split(",") if e.strip()), ""))
# The public address of the site, for links that must be absolute: canonical, share image, sitemap.
PUBLIC_URL = (os.environ.get("SITE_URL") or "https://testday.uz").strip().rstrip("/")
# Social links in the footer, in this order. Each shows only when its env var holds an https:// address.
SOCIAL_NETWORKS = (("telegram", "Telegram"), ("instagram", "Instagram"), ("youtube", "YouTube"), ("tiktok", "TikTok"))
SOCIAL_LINKS = [
    {"key": key, "name": name, "url": url}
    for key, name in SOCIAL_NETWORKS
    for url in [os.environ.get(f"SOCIAL_{key.upper()}", "").strip()]
    if url.startswith("https://")
]

AI_PER_IP_PER_HOUR = int(os.environ.get("AI_PER_IP_PER_HOUR", 6))
AI_DAILY_LIMIT = int(os.environ.get("AI_DAILY_LIMIT", 300))
AI_MAX_CONCURRENT = int(os.environ.get("AI_MAX_CONCURRENT", 4))
MAX_ESSAY_CHARS = 12000

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
TEST_ID_PATTERN = r"([a-z0-9][a-z0-9\-]{0,80})"

MODULES = {
    "reading": {"name": "Reading", "status": "active"},
    "writing": {"name": "Writing", "status": "active"},
    "listening": {"name": "Listening", "status": "active"},
    "speaking": {"name": "Speaking", "status": "active"},
}

STORE = storage.create_store()
GOOGLE = google_signin.GoogleSignIn(google_signin.configured())


def create_auth():
    supabase = None
    if STORE.name == "supabase":
        key = (os.environ.get("SUPABASE_KEY") or os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
        supabase = auth.SupabaseAuth(os.environ["SUPABASE_URL"].strip(), key)
    if notify.email_enabled() and os.environ.get("AUTH_DEV_CODES") != "1":
        # Our own branded code emails through Resend; Google still goes through Supabase.
        return auth.EmailCodeAuth(STORE.db, cookie_secret(), fallback=supabase)
    if supabase:
        return supabase
    log.warning("Sign-in runs in development mode: codes are written to this log instead of being emailed.")
    return auth.DevAuth()


_CACHED_COOKIE_SECRET = None


def cookie_secret():
    """Secret that signs session cookies. Stable across restarts when a server secret is configured."""
    global _CACHED_COOKIE_SECRET
    if _CACHED_COOKIE_SECRET is not None:
        return _CACHED_COOKIE_SECRET
    explicit = os.environ.get("SESSION_SECRET", "").strip()
    if explicit:
        _CACHED_COOKIE_SECRET = explicit
        return _CACHED_COOKIE_SECRET
    base = os.environ.get("SUPABASE_APP_SECRET", "").strip() or ADMIN_TOKEN
    if base:
        _CACHED_COOKIE_SECRET = hmac.new(base.encode("utf-8"), b"mockexam-session-v1", hashlib.sha256).hexdigest()
        return _CACHED_COOKIE_SECRET
    log.warning("No SESSION_SECRET: sign-ins will not survive a restart.")
    _CACHED_COOKIE_SECRET = secrets.token_hex(32)
    return _CACHED_COOKIE_SECRET


AUTH = create_auth()


# --------------------------------------------------------------------------
# Rate limiting for paid AI calls
# --------------------------------------------------------------------------

class AiLimiter:
    """In-memory limits: N assessments per IP per hour, and a global daily cap."""

    def __init__(self, per_ip_per_hour, daily_limit):
        self.per_ip = per_ip_per_hour
        self.daily = daily_limit
        self.hits = collections.defaultdict(collections.deque)
        self.day = datetime.date.today()
        self.day_count = 0
        self.lock = threading.Lock()

    def try_acquire(self, ip):
        now = time.time()
        with self.lock:
            today = datetime.date.today()
            if today != self.day:
                self.day, self.day_count = today, 0
                self.hits.clear()
            if len(self.hits) > 2000:
                expired = [k for k, v in self.hits.items() if not v or now - v[-1] > 3600]
                for k in expired:
                    self.hits.pop(k, None)
            if self.day_count >= self.daily:
                return "The daily limit for AI marking has been reached. Please try again tomorrow."
            q = self.hits[ip]
            while q and now - q[0] > 3600:
                q.popleft()
            if len(q) >= self.per_ip:
                return f"You can request AI marking {self.per_ip} times per hour. Please try again later."
            q.append(now)
            self.day_count += 1
            return None


AI_LIMITER = AiLimiter(AI_PER_IP_PER_HOUR, AI_DAILY_LIMIT)
AI_SEMAPHORE = asyncio.Semaphore(AI_MAX_CONCURRENT)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def clean_name(value):
    name = re.sub(r"\s+", " ", str(value or "")).strip()
    return name[:80] or "Candidate"


def clean_client_id(value):
    value = str(value or "").strip().lower()
    return value if UUID_RE.match(value) else None


def clean_seconds(value):
    try:
        return max(0, min(int(value), 4 * 3600))
    except (TypeError, ValueError):
        return 0


class PlanCache:
    """Plan status per user for a minute, so audio range requests do not each hit the database."""

    TTL = 60

    def __init__(self):
        self.items = {}
        self.lock = threading.Lock()

    def get(self, db, user_id):
        now = time.time()
        with self.lock:
            hit = self.items.get(user_id)
            if hit and hit[1] > now:
                return hit[0]
        plan = accounts.plan_status(db, user_id)
        if plan["active"]:  # never cache "no plan", so a new payment unlocks tests at once
            with self.lock:
                if len(self.items) > 5000:
                    self.items.clear()
                self.items[user_id] = (plan, now + self.TTL)
        return plan

    def forget(self, user_id):
        with self.lock:
            self.items.pop(user_id, None)


PLAN_CACHE = PlanCache()
accounts.PLAN_LISTENERS.append(PLAN_CACHE.forget)  # a payment or a refund takes effect at once


class ProfileCache:
    """Profiles for a minute, for audio: a recording is fetched in many range requests."""

    TTL = 60

    def __init__(self):
        self.items = {}
        self.lock = threading.Lock()

    def get(self, db, user_id):
        now = time.time()
        with self.lock:
            hit = self.items.get(user_id)
            if hit and hit[1] > now:
                return hit[0]
        profile = accounts.get_profile(db, user_id)
        if profile:
            with self.lock:
                if len(self.items) > 5000:
                    self.items.clear()
                self.items[user_id] = (profile, now + self.TTL)
        return profile


PROFILE_CACHE = ProfileCache()


# --------------------------------------------------------------------------
# Content: prepared once per load, with hashed asset URLs
# --------------------------------------------------------------------------

def versioned(path):
    """`path` under public/ with a content hash appended, so browsers can cache it for a year."""
    version = tornado.web.StaticFileHandler.get_version({"static_path": PUBLIC_DIR}, path)
    return f"{path}?v={version[:12]}" if version else path


class Catalog:
    """
    The current tests plus the JSON the API serves for them, built once per content
    load instead of on every request.
    """

    def __init__(self, tests):
        self.tests = tests
        self.by_id = {t["id"]: t for t in tests}
        summaries = []
        for t in tests:
            summary = content.summarize_test(t)
            summary["access"] = accounts.test_access(t)
            summaries.append(summary)
        summaries.sort(key=lambda s: (s["module"], s["sortOrder"], s["id"]))
        self.index_json = json.dumps({"modules": MODULES, "tests": summaries}, ensure_ascii=False)
        self._public_json = {}
        self._versions = {}

    def public_json(self, test):
        cached = self._public_json.get(test["id"])
        if cached is None:
            public = self.with_audio_versions(content.public_test(test))
            cached = self._public_json[test["id"]] = json.dumps(public, ensure_ascii=False, default=str)
        return cached

    def with_audio_versions(self, value):
        """A copy of `value` in which every {"audio": {"src": ...}} points at a hashed URL."""
        if isinstance(value, list):
            return [self.with_audio_versions(v) for v in value]
        if not isinstance(value, dict):
            return value
        out = {k: self.with_audio_versions(v) for k, v in value.items()}
        audio = out.get("audio")
        if isinstance(audio, dict) and isinstance(audio.get("src"), str) and audio["src"].startswith("audio/"):
            src = audio["src"]
            if src not in self._versions:
                self._versions[src] = versioned(src)
            out["audio"] = {**audio, "src": self._versions[src]}
        return out


_CATALOG = Catalog([])


async def catalog():
    global _CATALOG
    tests = await in_thread(STORE.list_tests)
    if tests is not _CATALOG.tests:
        _CATALOG = await in_thread(Catalog, tests)
    return _CATALOG


async def allowed_to_open(test, profile):
    """(ok, error_status, error_code) for a signed-in (or anonymous) user and a test."""
    access = accounts.test_access(test)
    if access == "free":
        return True, None, None
    if access == "soon":  # not open yet: only admins and examiners may preview it, and signing in does not help
        if profile and accounts.profile_role(profile) in ("admin", "examiner"):
            return True, None, None
        return False, 403, "coming_soon"
    if not profile:
        return False, 401, "login_required"
    plan = await in_thread(PLAN_CACHE.get, STORE.db, profile["id"])
    if accounts.can_open_test(test, profile, plan):
        return True, None, None
    return False, 402, "plan_required"


async def require_test_access(handler, test):
    """The signed-in profile (or None for a free test); raises 401/402 if the test is locked."""
    profile = await handler.load_profile()
    ok, status, code = await allowed_to_open(test, profile)
    if not ok:
        message = {"login_required": "Sign in to open this test.",
                   "coming_soon": "This test is coming soon."}.get(code, "This test is part of the monthly plan.")
        raise api.ApiError(status, message, code)
    return profile


async def refuse_retake(handler, test, profile):
    """Raises 409 already_taken when a free test was finished before and this visitor cannot retake tests."""
    if accounts.test_access(test) != "free":
        return
    plan = await in_thread(PLAN_CACHE.get, STORE.db, profile["id"]) if profile else None
    if accounts.retakes_allowed(profile, plan, test.get("module")):
        return
    client_id = None if profile else clean_client_id(handler.get_query_argument("clientId", ""))
    taken = await in_thread(accounts.already_taken, STORE.db, test, profile["id"] if profile else None, client_id)
    if taken:
        raise api.ApiError(409, "You have already taken this test. Each free test can be taken once.", "already_taken")


# --------------------------------------------------------------------------
# Handlers
# --------------------------------------------------------------------------

class HealthHandler(BaseHandler):
    def get(self):
        self.send_json({
            "status": "healthy",
            "service": "mock-exam",
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        })


class ConfigHandler(BaseHandler):
    async def get(self):
        google = self.application.settings["google"]
        self.send_json({
            "siteName": SITE_NAME,
            "aiMarking": writing.ai_configured(),
            "aiSpeaking": speaking_ai.configured(),
            "aiAllowances": ai_usage.allowances(),
            "aiSpeakingAdaptive": speaking_adaptive.enabled(),
            "contactEmail": CONTACT_EMAIL,
            "social": SOCIAL_LINKS,
            "storage": STORE.name,
            # googleClientId: the page shows Google's own button (api.AuthGoogleHandler.post). Without it, "google" says
            # whether the older way, through Supabase, is switched on.
            "auth": {"email": True, "dev": AUTH.name == "dev", "googleClientId": google.client_id or None,
                     "google": google.enabled or await in_thread(AUTH.google_enabled)},
            "turnstileSiteKey": guard.turnstile_site_key() if guard.turnstile_on() else None,
            "speakingKeepDays": speaking.KEEP_DAYS,
            "commerce": accounts.commerce_enabled(),
            "checks": accounts.checks_enabled(),
        })


def send_cached_json(handler, text):
    """Prepared JSON that the browser may keep and revalidate (304 via the ETag)."""
    handler.set_header("Content-Type", "application/json; charset=utf-8")
    handler.set_header("Cache-Control", "private, no-cache")
    handler.finish(text)


class TestsHandler(BaseHandler):
    async def get(self):
        send_cached_json(self, (await catalog()).index_json)


class TestHandler(BaseHandler):
    async def get(self, test_id):
        cat = await catalog()
        test = cat.by_id.get(test_id)
        if not test:
            return self.send_error_json(404, "Test not found")
        profile = await require_test_access(self, test)
        await refuse_retake(self, test, profile)
        send_cached_json(self, cat.public_json(test))


def check_submit_rate(handler, profile):
    """Raises 429 when this account (or, signed out, this address) has sent too many answers in the last hour."""
    ok = guard.SUBMITS_USER.allow(profile["id"]) if profile else guard.SUBMITS_IP.allow(handler.client_ip())
    if not ok:
        raise api.ApiError(429, "Too many answers sent in a short time. Please wait a few minutes and send again.",
                           "too_many")


def worth_saving(profile):
    """Signed-out attempts are saved up to a number a day for the whole site; the result is shown either way."""
    return bool(profile) or guard.DAY.take("anon_save")


class ScoredSubmitHandler(BaseHandler):
    """Marks a reading or listening test, stores the attempt and returns the results."""

    MODULE = "reading"

    def evaluate(self, test, answers, name, seconds):
        return scoring.evaluate_reading(test, answers, name, seconds)

    def breakdown(self, result):
        return {"passages": result["passageBreakdown"], "types": result["typeBreakdown"]}

    def save(self, record):
        return STORE.save_reading_attempt(record)

    async def post(self, test_id):
        cat = await catalog()
        test = cat.by_id.get(test_id)
        if not test or test.get("module") != self.MODULE:
            return self.send_error_json(404, f"{self.MODULE.title()} test not found")
        profile = await require_test_access(self, test)
        check_submit_rate(self, profile)
        body = self.body_json()

        raw_answers = body.get("answers") or {}
        answers = {}
        if isinstance(raw_answers, dict):
            for k, v in raw_answers.items():
                if str(k).isdigit() and isinstance(v, str) and v.strip():
                    answers[str(int(k))] = v.strip()[:100]

        name = clean_name(body.get("candidateName"))
        seconds = clean_seconds(body.get("timeSpentSeconds"))
        mode = "practice" if body.get("mode") == "practice" else "exam"
        result = self.evaluate(test, answers, name, seconds)
        result["mode"] = mode
        if "transcript" in result:
            result["transcript"] = cat.with_audio_versions(result["transcript"])

        record = {
            "test_id": test["id"],
            "client_id": clean_client_id(body.get("clientId")),
            "user_id": profile["id"] if profile else None,
            "candidate_name": name,
            "mode": mode,
            "raw_score": result["rawScore"],
            "total_questions": result["totalQuestions"],
            "band_score": result["bandScore"],
            "time_spent_seconds": seconds,
            "answers": answers,
            "breakdown": self.breakdown(result),
        }
        try:
            result["attemptId"] = await in_thread(self.save, record) if worth_saving(profile) else None
        except Exception:
            log.exception("Could not save %s attempt", self.MODULE)
            result["attemptId"] = None
        self.send_json(result)
        self.track("test_finished", client_id=record["client_id"], user_id=record["user_id"],
                   module=self.MODULE, test_id=test["id"], detail=mode)


class ReadingSubmitHandler(ScoredSubmitHandler):
    MODULE = "reading"


class ListeningSubmitHandler(ScoredSubmitHandler):
    MODULE = "listening"

    def evaluate(self, test, answers, name, seconds):
        return scoring.evaluate_listening(test, answers, name, seconds)

    def breakdown(self, result):
        return {"parts": result["partBreakdown"], "types": result["typeBreakdown"]}

    def save(self, record):
        return STORE.save_listening_attempt(record)


class WritingSubmitHandler(BaseHandler):
    async def post(self, test_id):
        test = (await catalog()).by_id.get(test_id)
        if not test or test.get("module") != "writing":
            return self.send_error_json(404, "Writing test not found")
        profile = await require_test_access(self, test)
        check_submit_rate(self, profile)
        body = self.body_json()

        raw = body.get("responses") or {}
        responses = {}
        for n in (1, 2):
            text = (raw.get(str(n)) if raw.get(str(n)) is not None else raw.get(n, "")) if isinstance(raw, dict) else ""
            text = text if isinstance(text, str) else ""
            if len(text) > MAX_ESSAY_CHARS:
                return self.send_error_json(413, f"Task {n} is too long.")
            # Invisible characters (which can hide instructions to the AI) are taken out; nothing visible changes.
            responses[n] = ai_safety.clean_text(text.replace("\r\n", "\n"))[0].strip()

        tasks = {t["taskNumber"]: t for t in test["tasks"]}
        analyses = {
            n: writing.analyse_text(responses[n], n, tasks[n]["minWords"], tasks[n].get("essayType"))
            for n in (1, 2)
        }
        name = clean_name(body.get("candidateName"))
        seconds = clean_seconds(body.get("timeSpentSeconds"))

        assessment, status, message, code = None, "not_requested", "", None
        if not writing.ai_configured():
            status, message = "not_configured", "AI marking is not enabled on this site yet."
        elif body.get("requestAssessment", True):
            if not profile:
                # AI marking costs money: only signed-in students (and their monthly allowance) get it. The analysis
                # and model answers are still returned, so nobody loses their essay.
                status, message = "login_required", "Sign in to get your script marked by the AI examiner."
            elif all(analyses[n]["wordCount"] < writing.MIN_WORDS_FOR_AI for n in (1, 2)):
                status, message = "too_short", "Both responses are too short to be marked."
            else:
                assessment, status, message, code = await self.assess(test, responses, analyses, profile)

        result = {
            "testId": test["id"],
            "title": test["title"],
            "candidateName": name,
            "timeSpentSeconds": seconds,
            "tasks": [
                {
                    "taskNumber": n,
                    "title": tasks[n].get("title", f"Task {n}"),
                    "prompt": tasks[n]["prompt"],
                    "minWords": tasks[n]["minWords"],
                    "visual": tasks[n].get("visual"),
                    "response": responses[n],
                    "analysis": analyses[n],
                    "modelAnswer": tasks[n].get("modelAnswer", ""),
                }
                for n in (1, 2)
            ],
            "assessment": writing.public_assessment(assessment),
            "assessmentStatus": status,
            "assessmentMessage": message,
            "assessmentCode": code,
            "overallBand": assessment["overallBand"] if assessment else None,
            "signedIn": bool(profile),
        }

        record = {
            "test_id": test["id"],
            "client_id": clean_client_id(body.get("clientId")),
            "user_id": profile["id"] if profile else None,
            "candidate_name": name,
            "task1_text": responses[1],
            "task2_text": responses[2],
            "task1_words": analyses[1]["wordCount"],
            "task2_words": analyses[2]["wordCount"],
            "time_spent_seconds": seconds,
            "analysis": analyses,
            "assessment": assessment,
            "overall_band": result["overallBand"],
        }
        try:
            result["submissionId"] = await in_thread(STORE.save_writing_submission, record) if worth_saving(profile) else None
        except Exception:
            log.exception("Could not save writing submission")
            result["submissionId"] = None
        self.send_json(result)
        self.track("test_finished", client_id=record["client_id"], user_id=record["user_id"],
                   module="writing", test_id=test["id"])

    async def assess(self, test, responses, analyses, profile):
        """(assessment, status, message, code) for a signed-in student's script, within their AI allowance."""
        plan = await in_thread(PLAN_CACHE.get, STORE.db, profile["id"])
        try:
            tier = await in_thread(ai_usage.check, STORE.db, profile, plan, "writing")
        except ai_usage.Refused as e:
            return None, "rate_limited", str(e), e.code
        key = ("writing", profile["id"])
        if not ai_usage.IN_FLIGHT.take(key):   # the same student sending a script from two tabs at once
            ai_usage.release("writing", tier)
            return None, "rate_limited", "Your previous script is still with the AI examiner. Please wait for it.", "busy"
        ran = False
        try:
            limited = AI_LIMITER.try_acquire(self.client_ip())
            if limited:
                return None, "rate_limited", limited, "busy"
            async with AI_SEMAPHORE:
                assessment = await writing.assess_with_ai(test, responses, analyses)
            ran = assessment["usage"]["calls"] > 0
            assessment["usage"]["tier"] = tier
            return assessment, "complete", "", None
        except writing.AssessmentUnavailable as e:
            ran = True
            return None, "error", str(e), None
        except Exception:
            ran = True
            log.exception("AI assessment failed")
            return None, "error", "The AI examiner could not mark this script. Please try again later.", None
        finally:
            ai_usage.IN_FLIGHT.release(key)
            if not ran:
                ai_usage.release("writing", tier)


async def openable_tests(handler, tests):
    """The tests this visitor may open (free tests, or every test with the pass)."""
    profile = await handler.load_profile()
    plan = await in_thread(PLAN_CACHE.get, STORE.db, profile["id"]) if profile else None
    return [t for t in tests if accounts.can_open_test(t, profile, plan)]


class PracticeTypesHandler(BaseHandler):
    """GET /api/practice: every Reading question type, weakest first for this student."""

    async def get(self):
        cat = await catalog()
        user_id = self.current_user
        client_id = clean_client_id(self.get_query_argument("clientId", ""))
        where = {"user_id": user_id} if user_id else {"client_id": client_id} if client_id else None
        rows = []
        if where:
            try:
                rows = await in_thread(lambda: STORE.db.select("reading_attempts", where, order=[("created_at", "desc")], limit=100))
            except Exception:
                log.exception("Could not load attempts for practice")
        types = practice.types_overview(await openable_tests(self, cat.tests), rows)
        self.send_json({"types": types})


async def practice_set(handler, gtype, test_id=None, index=None, number=0):
    """(test, passage index, count) of one set the visitor may open; raises 404 if there is none."""
    if gtype not in scoring.TYPE_LABELS:
        raise api.ApiError(404, "Unknown question type.")
    cat = await catalog()
    sets = practice.sets_for(await openable_tests(handler, cat.tests), gtype)
    if test_id is not None:
        sets = [s for s in sets if s[0]["id"] == test_id and s[1] == index]
        number = 0
    if not sets:
        raise api.ApiError(404, "There are no questions of this type to practise.")
    test, i = sets[number % len(sets)]
    return test, i, len(sets)


class PracticeSetHandler(BaseHandler):
    """GET /api/practice/<type>?set=<n>: one passage with only that type of question, without answers."""

    async def get(self, gtype):
        try:
            number = max(0, int(self.get_query_argument("set", "0")))
        except ValueError:
            number = 0
        test, index, count = await practice_set(self, gtype.replace("-", "_"), number=number)
        drill = content.public_test(practice.build_set(test, index, gtype.replace("-", "_")))
        self.send_json({"test": drill, "set": number % count, "sets": count})


class PracticeCheckHandler(BaseHandler):
    """POST /api/practice/<type>/check: mark a set. Nothing is saved."""

    async def post(self, gtype):
        gtype = gtype.replace("-", "_")
        body = self.body_json()
        try:
            index = int(body.get("passage"))
        except (TypeError, ValueError):
            raise api.ApiError(400, "Missing passage.")
        test, index, _ = await practice_set(self, gtype, str(body.get("testId") or ""), index)
        raw = body.get("answers") if isinstance(body.get("answers"), dict) else {}
        answers = {str(int(k)): v.strip()[:100] for k, v in raw.items() if str(k).isdigit() and isinstance(v, str) and v.strip()}
        result = practice.mark_set(test, index, gtype, answers)
        result["timeSpentSeconds"] = clean_seconds(body.get("timeSpentSeconds"))
        self.send_json(result)


class HistoryHandler(BaseHandler):
    """The newest attempts, 20 at a time: ?offset= gives the ones after those already shown, "more" says there are more."""
    PAGE, LONGEST = 20, 500

    async def get(self):
        user_id = self.current_user
        client_id = clean_client_id(self.get_query_argument("clientId", ""))
        if not user_id and not client_id:
            return self.send_json({"items": [], "more": False})
        try:
            offset = max(0, min(int(self.get_query_argument("offset", "0")), self.LONGEST))
        except ValueError:
            offset = 0
        end = offset + self.PAGE
        limit = end + 1      # from each paper, as they are merged by date; one more says whether there is another page

        async def scored():
            try:
                return await in_thread(lambda: STORE.list_history(client_id, limit, user_id=user_id))
            except Exception:
                log.exception("Could not load history")
                return []

        async def spoken():
            if not user_id:
                return []
            try:
                return await in_thread(speaking.history_items, STORE.db, user_id, limit)
            except Exception:
                log.exception("Could not load speaking history")
                return []

        first, second = await asyncio.gather(scored(), spoken())
        items = sorted(first + second, key=lambda i: i["createdAt"] or "", reverse=True)
        self.send_json({"items": items[offset:end], "more": len(items) > end and end <= self.LONGEST})


ADMIN_STATS_SECONDS = float(os.environ.get("ADMIN_STATS_SECONDS", "60"))
# Older numbers are shown at once while new ones are counted behind them; past 15 minutes the page waits for new ones.
ADMIN_STATS = dbcache.Kept(ADMIN_STATS_SECONDS, too_old=900)


def build_admin_stats():
    """
    Everything the Admin insights tab shows. Every database read runs side by side: the database may be far
    away, and fifteen reads in a row take fifteen round trips where side by side they take about one.
    """
    jobs = {
        "stats": lambda: STORE.stats(),
        "funnel": lambda: analytics.funnels(STORE.db, (7, 30)),
        "revenue": lambda: billing.revenues(STORE.db, (7, 30)),
        "passes": lambda: accounts.pass_counts(STORE.db),
    }
    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(jobs)) as workers:
        futures = {name: workers.submit(job) for name, job in jobs.items()}
        for name, future in futures.items():
            try:
                results[name] = future.result()
            except Exception:  # noqa: BLE001 - one failing count must not hide the others
                log.exception("Admin stats: could not read %s", name)
    stats = dict(results.get("stats") or {})
    stats["storage"] = STORE.name
    stats["tests"] = len(STORE.list_tests())
    stats["funnel"] = ({"7": results["funnel"][7], "30": results["funnel"][30], "steps": list(analytics.FUNNEL)}
                       if "funnel" in results else None)
    if "revenue" in results and "passes" in results:
        stats["revenue"] = {"7": results["revenue"][7], "30": results["revenue"][30]}
        stats["passes"] = results["passes"]
    else:
        stats["revenue"] = stats["passes"] = None
    return stats


class AdminStatsHandler(api.AdminHandler):
    """The insights numbers. Kept for a minute (they are counts, not payments to confirm) and then counted again in the
    background while the kept ones are shown, so the tab opens at once; ?refresh=1 waits for new ones."""

    async def get(self):
        await self.require_admin()
        force = self.get_query_argument("refresh", "") == "1"
        stats = await in_thread(ADMIN_STATS.get, build_admin_stats, force)
        self.send_json(dict(stats, countedAt=ADMIN_STATS.wall))


class AdminRefreshHandler(api.AdminHandler):
    async def post(self):
        await self.require_admin()
        STORE.refresh()
        tests = await in_thread(STORE.list_tests)
        self.send_json({"reloaded": len(tests)})


class AdminSyncContentHandler(api.AdminHandler):
    """The Admin "Tests" tab: what the site is serving, and (only if the tests live in Supabase) the upload."""

    def describe(self, status):
        reads = content_sync.reads_tests_from_supabase(STORE)
        counts = collections.Counter(t["module"] for t in STORE.list_tests())
        return dict(status, source="supabase" if reads else "files", counts=dict(counts))

    async def get(self):
        await self.require_admin()
        self.send_json(await in_thread(lambda: self.describe(content_sync.status())))

    async def post(self):
        await self.require_admin()
        self.send_json(await in_thread(lambda: self.describe(content_sync.start(STORE))))


class ApiNotFoundHandler(BaseHandler):
    def prepare(self):
        self.send_error_json(404, "Endpoint not found")


ASSET_REF_RE = re.compile(r'((?:href|src)=")((?:css|js)/[^"?]+|favicon\.svg)(")')


class IndexHandler(BaseHandler):
    """
    The app shell, with a content hash on every CSS/JS link. The page itself is always
    revalidated, so a deploy shows up immediately, while the assets it points to are
    cached for a year and only downloaded again when they change.
    """

    _html = None
    # Files the page loads only when needed (the exam screen, results, the progress chart).
    # Their hashed addresses go into the page as data for its loader.
    LAZY_ASSETS = (
        "css/cd-ielts.css", "js/highlighter.js", "js/charts.js", "js/exam.js", "js/results.js", "js/speaking.js",
        "js/ai-examiner.js", "js/pcm-worklet.js", "js/progress.js",
    )
    ASSET_SLOT = '<script type="application/json" id="asset-versions">{}</script>'

    @classmethod
    def html(cls):
        if cls._html is None:
            with open(os.path.join(PUBLIC_DIR, "index.html"), encoding="utf-8") as f:
                page = f.read()
            page = ASSET_REF_RE.sub(lambda m: m.group(1) + versioned(m.group(2)) + m.group(3), page)
            assets = json.dumps({path: versioned(path) for path in cls.LAZY_ASSETS})
            page = page.replace(cls.ASSET_SLOT, cls.ASSET_SLOT.replace("{}", assets))
            cls._html = page.replace("%SITE_URL%", html.escape(PUBLIC_URL, quote=True))
        return cls._html

    def get(self):
        self.head()
        self.finish(self.html())

    def head(self):  # uptime monitors often ping with HEAD
        self.set_header("Content-Type", "text/html; charset=utf-8")
        self.set_header("Cache-Control", "no-cache")


class RobotsHandler(BaseHandler):
    """robots.txt, pointing crawlers at the sitemap on this site's own address."""

    def get(self):
        self.set_header("Content-Type", "text/plain; charset=utf-8")
        self.set_header("Cache-Control", "public, max-age=3600")
        # The pages load their tests, settings and sign-in state from these three answers, so a crawler that runs
        # the page (Google, Bing, Yandex) must be allowed to ask for them, or it sees an empty page. The rest of
        # the API stays closed. The longer Allow rule wins over the shorter Disallow.
        self.finish("User-agent: *\nAllow: /\nAllow: /api/tests$\nAllow: /api/config$\nAllow: /api/me$\n"
                    f"Disallow: /api/\n\nSitemap: {PUBLIC_URL}/sitemap.xml\n")


class SecurityTxtHandler(BaseHandler):
    """/.well-known/security.txt (RFC 9116): where to report a vulnerability."""

    def get(self):
        if not CONTACT_EMAIL:
            raise tornado.web.HTTPError(404)
        expires = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=330)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.set_header("Content-Type", "text/plain; charset=utf-8")
        self.set_header("Cache-Control", "public, max-age=3600")
        self.finish(f"Contact: mailto:{CONTACT_EMAIL}\nExpires: {expires}\nPreferred-Languages: en, uz, ru\n"
                    f"Canonical: {PUBLIC_URL}/.well-known/security.txt\n")


class SitemapHandler(BaseHandler):
    """
    The pages search engines should index: the home page (the app, whose sections are #/ addresses that crawlers
    treat as one URL) and the pages of mockexam/seo.py, each with links to its other-language versions.
    """

    def get(self):
        self.set_header("Content-Type", "application/xml; charset=utf-8")
        self.set_header("Cache-Control", "public, max-age=3600")
        self.finish(seo.sitemap(PUBLIC_URL))


class SeoPageHandler(BaseHandler):
    """/en/<slug>, /uz/<slug>, /ru/<slug>: a page of mockexam/seo.py, as plain HTML."""

    def get(self, lang, slug, slash=""):
        page = seo.find(lang, slug)
        if page is None:
            raise tornado.web.HTTPError(404)
        if slash:  # one address per page: /en/x/ goes to /en/x
            return self.redirect(seo.path_of(page), permanent=True)
        self.head(lang, slug)
        self.finish(seo.render(page, PUBLIC_URL, versioned))

    def head(self, lang, slug, slash=""):
        self.set_header("Content-Type", "text/html; charset=utf-8")
        self.set_header("Cache-Control", "public, max-age=600")


class SeoLanguageHandler(BaseHandler):
    """/en, /uz and /ru lead to the free-practice page of that language."""

    def get(self, lang):
        self.redirect(seo.landing_path(lang), permanent=True)


class SectionRedirectHandler(BaseHandler):
    """/pricing, /terms and the like lead to the same section of the app, so a plain address can be given out."""

    def get(self, name):
        self.redirect(f"/#/{name}")


class StaticHandler(tornado.web.StaticFileHandler):
    """
    Serves public/ with security headers. Hash-versioned URLs (?v=...) never change, so
    they are cached for a year; anything else is revalidated on every use.
    """

    CACHE_SCOPE = "public"

    def prepare(self):
        if not guard.origin_allowed(self.request.headers, self.request.path):
            raise tornado.web.HTTPError(403)

    def set_default_headers(self):
        for k, v in SECURITY_HEADERS.items():
            self.set_header(k, v)
        if self.request.path.endswith((".woff2", ".woff", ".svg")):
            self.set_header("Access-Control-Allow-Origin", "*")
        # Errors (a 404 for a file a deploy has not brought yet) are never kept: without this Cloudflare holds a
        # 404 for hours, and Instagram, fetching a new reel, got that instead of the video. A file that is served
        # replaces this in set_extra_headers.
        self.set_header("Cache-Control", "no-store")

    def set_extra_headers(self, path):
        if self.get_query_argument("v", None):
            self.set_header("Cache-Control", f"{self.CACHE_SCOPE}, max-age=31536000, immutable")
        elif path.startswith("img/orn/") and self.CACHE_SCOPE == "public":
            # The ornament tiles are named in the stylesheet, which cannot carry a hash, and change only when
            # the design does: a day in the cache saves four requests on every page view.
            self.set_header("Cache-Control", "public, max-age=86400")
        else:
            self.set_header("Cache-Control", "no-cache" if self.CACHE_SCOPE == "public" else "private, no-cache")


class AudioHandler(StaticHandler):
    """Listening recordings: open for free tests, plan-only for the others."""

    CACHE_SCOPE = "private"

    def visitor(self):
        return BaseHandler.client_ip(self)

    def on_finish(self):
        try:
            guard.audio_sent(self.visitor(), int(self._headers.get("Content-Length") or 0) if self.get_status() < 300 else 0)
        except (TypeError, ValueError):
            pass

    async def prepare(self):
        super().prepare()
        if not guard.audio_allowed(self.visitor()):
            raise tornado.web.HTTPError(429)
        test_id = (self.path_args[0] if self.path_args else "").split("/", 1)[0]
        test = (await catalog()).by_id.get(test_id) if test_id else None
        if not test or accounts.test_access(test) == "free":
            return
        user_id = None
        raw = self.get_signed_cookie(SESSION_COOKIE, max_age_days=SESSION_DAYS)
        if raw:
            try:
                user_id = json.loads(raw).get("uid")
            except (ValueError, AttributeError):
                user_id = None
        profile = await in_thread(PROFILE_CACHE.get, STORE.db, user_id) if user_id else None
        ok, status, _ = await allowed_to_open(test, profile)
        if not ok:
            raise tornado.web.HTTPError(status)


def make_app():
    telegram_bot.set_server_secret(cookie_secret())   # the bots' webhook secret and link codes derive from it
    return tornado.web.Application(
        [
            (r"/api/health", HealthHandler),
            (r"/healthz", HealthHandler),
            (r"/api/config", ConfigHandler),
            (r"/api/tests", TestsHandler),
            (rf"/api/tests/{TEST_ID_PATTERN}", TestHandler),
            (rf"/api/reading/{TEST_ID_PATTERN}/submit", ReadingSubmitHandler),
            (rf"/api/listening/{TEST_ID_PATTERN}/submit", ListeningSubmitHandler),
            (rf"/api/writing/{TEST_ID_PATTERN}/submit", WritingSubmitHandler),
            (r"/api/history", HistoryHandler),
            (r"/api/practice", PracticeTypesHandler),
            (r"/api/practice/([a-z][a-z\-]{1,40})", PracticeSetHandler),
            (r"/api/practice/([a-z][a-z\-]{1,40})/check", PracticeCheckHandler),
            (r"/api/admin/stats", AdminStatsHandler),
            (r"/api/admin/refresh", AdminRefreshHandler),
            (r"/api/admin/sync-content", AdminSyncContentHandler),
            *api.routes(),
            (r"/api/.*", ApiNotFoundHandler),
            (r"/audio/(.*)", AudioHandler, {"path": os.path.join(PUBLIC_DIR, "audio")}),
            (r"/(?:index\.html)?", IndexHandler),
            (r"/robots\.txt", RobotsHandler),
            (r"/\.well-known/security\.txt", SecurityTxtHandler),
            (r"/sitemap\.xml", SitemapHandler),
            (r"/(en|uz|ru)", SeoLanguageHandler),
            (r"/(en|uz|ru)/([a-z0-9\-]+)(/?)", SeoPageHandler),
            (r"/(pricing|about|terms|privacy|refunds)/?", SectionRedirectHandler),
            (r"/(.*)", StaticHandler, {"path": PUBLIC_DIR, "default_filename": "index.html"}),
        ],
        compress_response=True,
        cookie_secret=cookie_secret(),
        store=STORE,
        auth=AUTH,
        google=GOOGLE,
    )


async def clean_up_recordings():
    """Deletes old Speaking recordings (see speaking.cleanup); runs a few times a day."""
    try:
        abandoned, removed = await in_thread(speaking.cleanup, STORE.db, STORE.files)
        if abandoned or removed:
            log.info("Speaking clean-up: %d unfinished tests and %d recordings deleted", abandoned, removed)
    except Exception:
        log.exception("Speaking clean-up failed")


def _pass_ending(db, user_id, ends_at):
    """A pass ends soon: email, and Telegram if the student connected it."""
    if notify.email_enabled():
        notify.plan_ending(db, user_id, ends_at)
    telegram_bot.pass_ending(db, user_id, ends_at)


async def send_plan_reminders():
    """Tells students whose pass ends within 3 days (see accounts.send_plan_reminders); runs every hour."""
    if not notify.email_enabled() and not telegram_bot.configured("student"):
        return
    if telegram_bot.configured("student"):
        try:
            sent = await in_thread(telegram_bot.exam_reminders, STORE.db)
            if sent:
                log.info("Sent %d exam reminders on Telegram", sent)
        except Exception:
            log.exception("Exam reminders failed")
    try:
        sent = await in_thread(accounts.send_plan_reminders, STORE.db, _pass_ending)
        if sent:
            log.info("Sent %d pass reminders", sent)
    except Exception:
        log.exception("Pass reminders failed")


def _reel_posted(posted):
    """Tells the owner on Telegram (the support bot) that today's Instagram reel is up."""
    chat = telegram_bot.owner_chat()
    if chat and telegram_bot.configured("support"):
        text = f"Instagram'ga reel joylandi ({posted['n']}/{posted['of']}): {posted['title']}"
        telegram_bot.quietly("support", "sendMessage", {"chat_id": chat, "text": f"{text}\n{posted.get('link') or ''}".strip()})


async def post_instagram_reel():
    """Today's Instagram reel when it is time (see instagram_reels.run_due); runs every 10 minutes."""
    if not (instagram_reels.enabled() and instagram.configured()):
        return
    try:
        await in_thread(instagram_reels.run_due, None, _reel_posted)
    except Exception:
        log.exception("Instagram reel failed")


def _short_posted(posted):
    """Tells the owner on Telegram (the support bot) that today's YouTube Short is up."""
    chat = telegram_bot.owner_chat()
    if chat and telegram_bot.configured("support"):
        note = " (Private: Google audit hali o'tmagan)" if posted.get("privacy") == "private" else ""
        text = f"YouTube'ga Short joylandi ({posted['n']}/{posted['of']}){note}: {posted['title']}\n{posted['link']}"
        telegram_bot.quietly("support", "sendMessage", {"chat_id": chat, "text": text})


def _long_posted(job):
    """Tells the owner on Telegram that the long video is on YouTube (and when it comes out)."""
    chat = telegram_bot.owner_chat()
    if chat and telegram_bot.configured("support"):
        when = f", chiqadi: {job['publishAt']} (UTC)" if job.get("publishAt") else ""
        text = f"YouTube'ga uzun video yuklandi{when}: {job.get('title')}\n{job.get('link')}"
        telegram_bot.quietly("support", "sendMessage", {"chat_id": chat, "text": text})


async def post_youtube_short():
    """Today's YouTube Short when it is time (see youtube_shorts.run_due); runs every 10 minutes."""
    if not (youtube_shorts.enabled() and youtube_shorts.configured()):
        return
    try:
        await in_thread(youtube_shorts.run_due, STORE.db, None, _short_posted)
    except Exception:
        log.exception("YouTube Short failed")


def refuse_unsafe_production():
    """
    A live site must never run with AUTH_DEV_CODES=1: the sign-in API would return each one-time code in its answer, so
    anyone could sign in as anyone. "Live" means a real https SITE_URL or a Render service.
    """
    site = os.environ.get("SITE_URL", "").strip().lower()
    live = bool(os.environ.get("RENDER")) or (site.startswith("https://") and not any(h in site for h in ("localhost", "127.0.0.1")))
    if live and os.environ.get("AUTH_DEV_CODES", "").strip() == "1":
        raise SystemExit("Refusing to start: AUTH_DEV_CODES=1 on a live site would return sign-in codes to anyone. "
                         "Remove AUTH_DEV_CODES from the environment.")
    if live and AUTH.name == "dev":
        log.error("Sign-in is in development mode on a live site: nobody can receive a code. Set RESEND_API_KEY and EMAIL_FROM.")


def main():
    global _CATALOG
    refuse_unsafe_production()
    logging.getLogger().addHandler(notify.ErrorAlerts())  # errors reach the owner on Telegram (if configured)
    tests = STORE.list_tests()
    # Build the API responses and asset hashes before taking traffic.
    _CATALOG = Catalog(tests)
    for test in tests:
        _CATALOG.public_json(test)
    IndexHandler.html()
    counts = collections.Counter(t.get("module") for t in tests)
    app = make_app()
    server_max_body = max(MAX_BODY_BYTES, speaking.MAX_RECORDING_BYTES + 64 * 1024)
    app.listen(PORT, address="0.0.0.0", max_body_size=server_max_body)
    log.info("%s running on http://0.0.0.0:%d (storage=%s, sign-in=%s, AI marking=%s)",
             SITE_NAME, PORT, STORE.name, AUTH.name, f"on (writing {ai.model_name('writing')}, listening {ai.model_name('listen')}, rating {ai.model_name('rate')})" if writing.ai_configured() else "off")
    log.info("Loaded %d reading, %d listening, %d writing and %d speaking tests",
             counts["reading"], counts["listening"], counts["writing"], counts["speaking"])
    if STORE.name == "supabase" and os.environ.get("DB_KEEP_WARM", "1") != "0":
        # The database is far away: keep a few connections open so no visitor waits for a handshake.
        pool.keep_warm(STORE.db.ping_request)
    loop = tornado.ioloop.IOLoop.current()
    # Every database call waits a long round trip in a thread: allow many at once, so one
    # visitor's slow request never queues behind another's (the default is only a handful).
    asyncio.get_event_loop().set_default_executor(
        concurrent.futures.ThreadPoolExecutor(max_workers=int(os.environ.get("WORKER_THREADS", "48")), thread_name_prefix="io"))
    threading.Thread(target=AUTH.google_enabled, name="google-settings", daemon=True).start()  # warm it up
    if content_sync.reads_tests_from_supabase(STORE) and os.environ.get("AUTO_PUBLISH_NEW_TESTS", "1") != "0":
        # Only when TESTS_SOURCE=supabase: tests added to content/ in this deploy go to Supabase; existing ones are never overwritten.
        threading.Thread(target=lambda: log.info("New tests: %s", content_sync.start(STORE, only_new=True)["message"]),
                         name="publish-new-tests", daemon=True).start()
    loop.call_later(60, clean_up_recordings)
    tornado.ioloop.PeriodicCallback(clean_up_recordings, 6 * 3600 * 1000).start()
    loop.call_later(120, send_plan_reminders)
    # Point the Telegram bots at this server (safe to repeat; does nothing without their tokens).
    speaking_ai.RESULT_HOOKS.append(telegram_bot.speaking_result_ready)
    if telegram_bot.configured("student") or telegram_bot.configured("support"):
        loop.call_later(20, lambda: loop.run_in_executor(None, telegram_bot.setup, PUBLIC_URL))
    tornado.ioloop.PeriodicCallback(send_plan_reminders, 3600 * 1000).start()
    # The first look waits a few minutes, so during a deploy only one server (the new one) ever posts.
    loop.call_later(300, post_instagram_reel)
    tornado.ioloop.PeriodicCallback(post_instagram_reel, 600 * 1000).start()
    tornado.ioloop.PeriodicCallback(post_youtube_short, 600 * 1000).start()
    api.AdminYouTubeLongHandler.on_done = _long_posted
    loop.start()


if __name__ == "__main__":
    if sys.version_info < (3, 10):
        sys.exit("Python 3.10 or newer is required.")
    main()
