"""
TestDay's two Telegram bots, run by the website itself (webhooks; no extra service). docs/TELEGRAM.md has the setup.

  @testdayuzbot (TELEGRAM_STUDENT_BOT_TOKEN)
    /start                the menu: band calculator, my results, connect my TestDay account, open the site
    /start <link code>    connects the Telegram account to a TestDay account (the code comes from the site's Account page)
    the band calculator   a message whose buttons change the numbers in place (or a widget, when Telegram allows it)
    my results            the latest bands, the target and the days to the exam (a message, or a widget that asks
                          the bot for fresh numbers when it comes on screen)
    messages it sends     a Speaking result ready, a pass ending soon, the exam in 7 days and tomorrow

  @testdaysupportbot (TELEGRAM_SUPPORT_BOT_TOKEN)
    a student writes      the message goes to the owner's chat (TELEGRAM_ADMIN_CHAT_ID), with a line naming the sender
    the owner replies     to that line (or to the copied message), and the reply goes back to the student

Telegram calls /api/telegram/hook/student and /api/telegram/hook/support with a secret header (TELEGRAM_WEBHOOK_SECRET,
or one derived from the server's own secret), so nobody else can feed the bots fake updates. Every update is answered
quickly; anything a user sends is treated as untrusted text.
"""

import base64
import secrets
import datetime
import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request

from . import guard, support_ai, telegram_widgets
from .db import now

log = logging.getLogger("mockexam.telegram")

SITE = telegram_widgets.SITE
LINK_DAYS = 2   # a link code from the site works this long


def _env(name, default=""):
    return os.environ.get(name, default).strip()


def token(bot):
    return _env("TELEGRAM_STUDENT_BOT_TOKEN" if bot == "student" else "TELEGRAM_SUPPORT_BOT_TOKEN")


def student_username():
    return _env("TELEGRAM_STUDENT_BOT_USERNAME", "testdayuzbot").lstrip("@")


def configured(bot="student"):
    return bool(token(bot))


def owner_chat():
    value = _env("TELEGRAM_ADMIN_CHAT_ID")
    return int(value) if re.fullmatch(r"-?\d+", value) else None


_secret = None


def set_server_secret(secret):
    """The server's own secret, from which the webhook secret and link codes are derived when not set separately."""
    global _secret
    _secret = secret


def webhook_secret():
    explicit = _env("TELEGRAM_WEBHOOK_SECRET")
    if explicit:
        return explicit
    base = _secret or _env("SESSION_SECRET") or "testday-dev"
    return hmac.new(base.encode(), b"telegram-webhook", hashlib.sha256).hexdigest()[:48]


def secret_ok(header):
    return bool(header) and hmac.compare_digest(str(header), webhook_secret())


# --------------------------------------------------------------------------
# The Bot API
# --------------------------------------------------------------------------

class TelegramError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def call(bot, method, payload=None, timeout=10):
    """One Bot API call; returns its result or raises TelegramError. The token never appears in logs."""
    tok = token(bot)
    if not tok:
        raise TelegramError(f"the {bot} bot has no token")
    req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/{method}", method="POST",
                                 data=json.dumps(payload or {}).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            data = json.loads(e.read() or b"{}")
        except ValueError:
            data = {}
        raise TelegramError(f"{method}: {data.get('description') or e.code}", e.code) from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise TelegramError(f"{method}: {e}") from None
    if not data.get("ok"):
        raise TelegramError(f"{method}: {data.get('description')}", data.get("error_code"))
    return data.get("result")


def quietly(bot, method, payload):
    try:
        return call(bot, method, payload)
    except TelegramError as e:
        log.warning("Telegram %s bot: %s", bot, e)
        return None


# --------------------------------------------------------------------------
# Setting the bots up (at start and from Admin)
# --------------------------------------------------------------------------

COMMANDS = {
    "uz": [("start", "Menyu"), ("calc", "IELTS ball kalkulyatori"), ("results", "Natijalarim")],
    "ru": [("start", "Меню"), ("calc", "Калькулятор баллов IELTS"), ("results", "Мои результаты")],
    "en": [("start", "Menu"), ("calc", "IELTS band calculator"), ("results", "My results")],
}


def setup(site_url):
    """Point both bots at this server and set the student bot's commands. Returns {bot: "ok" | an error}."""
    out = {}
    if not site_url.startswith("https://"):
        return {"student": "skipped: the site has no https address", "support": "skipped"}
    for bot in ("student", "support"):
        if not configured(bot):
            out[bot] = "no token"
            continue
        try:
            call(bot, "setWebhook", {"url": f"{site_url}/api/telegram/hook/{bot}", "secret_token": webhook_secret(),
                                     "allowed_updates": ["message", "callback_query", "widget_query"],
                                     "drop_pending_updates": False, "max_connections": 10})
            if bot == "student":
                for lang, cmds in COMMANDS.items():
                    payload = {"commands": [{"command": c, "description": d} for c, d in cmds]}
                    if lang != "uz":
                        payload["language_code"] = lang
                    call(bot, "setMyCommands", payload)
            else:
                call(bot, "setMyCommands", {"commands": [{"command": "start", "description": "Savol yozish / Написать / Ask"}]})
            out[bot] = "ok"
        except TelegramError as e:
            out[bot] = str(e)
    log.info("Telegram bots set up: %s", out)
    return out


# --------------------------------------------------------------------------
# Linking a Telegram account to a TestDay account
# --------------------------------------------------------------------------

def _b64(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def link_code(user_id, at=None):
    """A code for t.me/<bot>?start=<code> (at most 64 characters of A-Z a-z 0-9 _ -), valid LINK_DAYS days."""
    raw_id = bytes.fromhex(str(user_id).replace("-", ""))
    expires = int((at or time.time()) + LINK_DAYS * 86400).to_bytes(5, "big")
    body = raw_id + expires
    sig = hmac.new(webhook_secret().encode(), b"link:" + body, hashlib.sha256).digest()[:12]
    return _b64(body + sig)


def user_from_code(code, at=None):
    """The TestDay user id in a valid, unexpired link code, else None."""
    try:
        raw = _unb64(code)
    except (ValueError, TypeError):
        return None
    if len(raw) != 16 + 5 + 12:
        return None
    body, sig = raw[:21], raw[21:]
    if not hmac.compare_digest(sig, hmac.new(webhook_secret().encode(), b"link:" + body, hashlib.sha256).digest()[:12]):
        return None
    if int.from_bytes(body[16:], "big") < (at or time.time()):
        return None
    h = body[:16].hex()
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def link_url(user_id):
    return f"https://t.me/{student_username()}?start={link_code(user_id)}"


def profile_for_chat(db, chat_id):
    rows = db.select("profiles", {"telegram_id": int(chat_id)}, limit=1)
    return rows[0] if rows else None


def chat_ref(chat_id):
    """A short mark that changes when the account is connected to another Telegram (the site shows "connected" again
    without giving the browser the Telegram id itself)."""
    if not chat_id:
        return None
    return hmac.new(webhook_secret().encode(), f"ref:{int(chat_id)}".encode(), hashlib.sha256).hexdigest()[:10]


def connect(db, user_id, chat_id):
    """Link the Telegram user to the TestDay account: one Telegram account to one TestDay account, both ways. A TestDay
    account that was connected to another Telegram moves to this one, and the old chat is told."""
    for other in db.select("profiles", {"telegram_id": int(chat_id)}, limit=5):
        if other["id"] != user_id:
            db.update("profiles", {"id": other["id"]}, {"telegram_id": None})
    before = db.select("profiles", {"id": user_id}, limit=1)
    old_chat = before[0].get("telegram_id") if before else None
    rows = db.update("profiles", {"id": user_id}, {"telegram_id": int(chat_id)})
    if old_chat and int(old_chat) != int(chat_id):
        quietly("student", "sendMessage", {"chat_id": int(old_chat), "text": WORDS["uz"]["moved"]})
    return rows[0] if rows else None


def disconnect(db, user_id):
    db.update("profiles", {"id": user_id}, {"telegram_id": None})


# --------------------------------------------------------------------------
# Words
# --------------------------------------------------------------------------

WORDS = {
    "uz": {
        "hello": "Assalomu alaykum! Bu TestDay boti: IELTS Listening, Reading, Writing va Speaking mashqlari.\n\n"
                 "Bu yerda ball kalkulyatori va natijalaringiz bor. Natija tayyor bo'lganda va imtihon yaqinlashganda xabar beraman.",
        "linked": "Telegram TestDay hisobingizga ulandi ✅ Endi natijalaringiz shu yerda.",
        "bad_link": "Bu havola eskirgan yoki noto'g'ri. Saytdagi Hisob sahifasida \"Telegramni ulash\"ni qayta bosing.",
        "not_linked": "Natijalarni ko'rish uchun TestDay hisobingizni ulang: saytdagi Hisob sahifasida \"Telegramni ulash\" tugmasini bosing.",
        "calc": "📊 Ball kalkulyatori", "results": "📈 Natijalarim", "connect": "🔗 Hisobni ulash", "site": "🌐 Saytni ochish",
        "unlinked": "Telegram hisobingizdan uzildi. Qayta ulash uchun saytdagi Hisob sahifasidan foydalaning.",
        "speaking_ready": "🎙 Speaking natijangiz tayyor: taxminiy ball {band}.", "open_result": "Natijani ochish",
        "pass_ending": "⏳ Passingiz {date} kuni tugaydi. Mashqni to'xtatmaslik uchun uzaytiring.", "renew": "Uzaytirish",
        "exam_7": "📅 IELTS imtihoningizga 7 kun qoldi. Bugun bitta to'liq test ishlab ko'ring!",
        "exam_1": "📅 Imtihon ertaga! Yaxshi dam oling. Omad! 🍀", "practice": "Mashq qilish",
        "slow": "Biroz sekinroq, iltimos 🙂",
        "moved": "Bu TestDay hisobi endi boshqa Telegram akkauntiga ulandi, shuning uchun bu yerga xabar kelmaydi. Qayta ulash uchun saytdagi Hisob sahifasidan foydalaning.",
    },
    "ru": {
        "hello": "Здравствуйте! Это бот TestDay: тренировка IELTS Listening, Reading, Writing и Speaking.\n\n"
                 "Здесь калькулятор баллов и ваши результаты. Я напишу, когда будет готов результат и когда приблизится экзамен.",
        "linked": "Telegram подключён к вашему аккаунту TestDay ✅ Теперь результаты здесь.",
        "bad_link": "Ссылка устарела или неверна. Нажмите «Подключить Telegram» на странице аккаунта на сайте ещё раз.",
        "not_linked": "Чтобы видеть результаты, подключите аккаунт TestDay: на сайте, на странице аккаунта, нажмите «Подключить Telegram».",
        "calc": "📊 Калькулятор баллов", "results": "📈 Мои результаты", "connect": "🔗 Подключить аккаунт", "site": "🌐 Открыть сайт",
        "unlinked": "Telegram отключён от аккаунта. Подключить снова можно на странице аккаунта на сайте.",
        "speaking_ready": "🎙 Результат Speaking готов: примерно {band}.", "open_result": "Открыть результат",
        "pass_ending": "⏳ Ваш пропуск заканчивается {date}. Продлите, чтобы не прерывать занятия.", "renew": "Продлить",
        "exam_7": "📅 До экзамена IELTS 7 дней. Пройдите сегодня один полный тест!",
        "exam_1": "📅 Экзамен завтра! Хорошо отдохните. Удачи! 🍀", "practice": "Тренироваться",
        "slow": "Чуть помедленнее, пожалуйста 🙂",
        "moved": "Этот аккаунт TestDay теперь подключён к другому Telegram, поэтому сюда сообщения больше не придут. Подключить снова можно на странице аккаунта на сайте.",
    },
    "en": {
        "hello": "Hello! This is the TestDay bot: IELTS Listening, Reading, Writing and Speaking practice.\n\n"
                 "Here you have the band calculator and your results. I will message you when a result is ready and when your exam is near.",
        "linked": "Telegram is now connected to your TestDay account ✅ Your results are here.",
        "bad_link": "This link has expired or is not right. Press \"Connect Telegram\" on the site's Account page again.",
        "not_linked": "To see your results, connect your TestDay account: on the site's Account page, press \"Connect Telegram\".",
        "calc": "📊 Band calculator", "results": "📈 My results", "connect": "🔗 Connect my account", "site": "🌐 Open the site",
        "unlinked": "Telegram is disconnected from your account. You can connect it again on the site's Account page.",
        "speaking_ready": "🎙 Your Speaking result is ready: about band {band}.", "open_result": "Open the result",
        "pass_ending": "⏳ Your pass ends on {date}. Renew it to keep practising.", "renew": "Renew",
        "exam_7": "📅 Your IELTS exam is in 7 days. Take one full test today!",
        "exam_1": "📅 Your exam is tomorrow! Rest well. Good luck! 🍀", "practice": "Practise",
        "slow": "A little slower, please 🙂",
        "moved": "This TestDay account is now connected to another Telegram account, so messages will no longer come here. You can connect this one again on the site's Account page.",
    },
}

SUPPORT_WORDS = {
    "uz": {"hello": "Assalomu alaykum! TestDay yordam xizmati. Savolingizni yozing (matn, rasm yoki ovozli xabar), tez orada javob beramiz.",
           "got": "Rahmat, xabaringiz yuborildi. Tez orada javob beramiz.", "slow": "Juda ko'p xabar. Birozdan keyin yozing, iltimos.",
           "off": "Yordam xizmati hozir ishlamayapti. Iltimos, saytdagi Feedback tugmasidan foydalaning.",
           "ai_note": "🤖 Bu avtomatik javob. Odam bilan gaplashish uchun «operator» deb yozing."},
    "ru": {"hello": "Здравствуйте! Поддержка TestDay. Напишите вопрос (текст, фото или голосовое), мы скоро ответим.",
           "got": "Спасибо, сообщение отправлено. Скоро ответим.", "slow": "Слишком много сообщений. Напишите чуть позже, пожалуйста.",
           "off": "Поддержка сейчас не работает. Пожалуйста, воспользуйтесь кнопкой Feedback на сайте.",
           "ai_note": "🤖 Это автоматический ответ. Чтобы поговорить с человеком, напишите «оператор»."},
    "en": {"hello": "Hello! This is TestDay support. Write your question (text, photo or voice message) and we will answer soon.",
           "got": "Thank you, your message has been sent. We will answer soon.", "slow": "Too many messages. Please write again a little later.",
           "off": "Support is not available right now. Please use the Feedback button on the site.",
           "ai_note": "🤖 This is an automatic answer. To talk to a person, write \"operator\"."},
}


def lang_of(user):
    code = str((user or {}).get("language_code") or "").lower()
    return "ru" if code.startswith(("ru", "be", "kk", "uk")) else "en" if code.startswith("en") else "uz"


def menu(lang, linked):
    w = WORDS[lang]
    rows = [[{"text": w["calc"], "callback_data": "calc"}, {"text": w["results"], "callback_data": "results"}]]
    if not linked:
        rows.append([{"text": w["connect"], "url": f"{SITE}/#/account"}])
    rows.append([{"text": w["site"], "url": f"{SITE}/"}])
    return {"inline_keyboard": rows}


# --------------------------------------------------------------------------
# The student bot
# --------------------------------------------------------------------------

STUDENT_MESSAGES = guard.Window("TELEGRAM_MESSAGES_PER_USER_PER_MINUTE", 20, 60)
CALC_TAPS = guard.Window("TELEGRAM_CALC_TAPS_PER_USER_PER_MINUTE", 90, 60)

# Since 13 November 2026 Telegram refuses widgets from ordinary bots (INPUT_MEDIA_WIDGET_NOT_ALLOWED), with no date for
# their return. After a refusal the bot sends ordinary messages and tries a widget again WIDGET_RETRY_HOURS later, so
# widgets come back by themselves once Telegram allows them. TELEGRAM_WIDGETS=off never tries.
_widgets_off_until = 0.0


def widgets_on():
    if _env("TELEGRAM_WIDGETS", "auto").lower() in ("off", "0", "no", "false"):
        return False
    return time.time() >= _widgets_off_until


def send_widget(payload):
    """sendWidget, or None when Telegram refuses it (the caller then sends the ordinary message)."""
    global _widgets_off_until
    if not widgets_on():
        return None
    try:
        return call("student", "sendWidget", payload)
    except TelegramError as e:
        if e.code in (400, 403) or "WIDGET" in str(e):
            hours = float(_env("TELEGRAM_WIDGET_RETRY_HOURS", "6") or 6)
            _widgets_off_until = time.time() + hours * 3600
            log.info("Telegram: widgets refused (%s); ordinary messages for the next %g hours", e, hours)
        else:
            log.warning("Telegram: widget not sent: %s", e)
        return None


def send_calculator(chat_id, lang):
    t = telegram_widgets.words(lang)
    sent = send_widget({"chat_id": chat_id, "html": telegram_widgets.calculator_html(lang), "caption": f"📊 {t['calc']}"})
    if sent:
        return sent
    return call("student", "sendMessage", {"chat_id": chat_id, "text": telegram_widgets.calc_text(lang),
                                           "parse_mode": "HTML", "reply_markup": telegram_widgets.calc_keyboard(lang)})


def results_keyboard(lang):
    t, w = telegram_widgets.words(lang), WORDS[lang]
    return {"inline_keyboard": [[{"text": f"🔄 {t['refresh']}", "callback_data": "rr"}, {"text": w["calc"], "callback_data": "calc"}],
                                [{"text": f"🌐 {t['open']}", "url": f"{SITE}/#/account"}]]}


def send_results(db, progress, chat_id, lang):
    profile = profile_for_chat(db, chat_id)
    if not profile:
        return call("student", "sendMessage", {"chat_id": chat_id, "text": WORDS[lang]["not_linked"],
                                               "reply_markup": menu(lang, False)})
    state = results_state(db, progress, profile)
    sent = send_widget({"chat_id": chat_id, "html": telegram_widgets.progress_html(lang), "chat_data": state,
                        "allow_queries": True, "caption": f"📈 {telegram_widgets.words(lang)['card']}"})
    if sent:
        return sent
    return call("student", "sendMessage", {"chat_id": chat_id, "text": telegram_widgets.progress_text(lang, state),
                                           "parse_mode": "HTML", "reply_markup": results_keyboard(lang)})


def _edit(chat_id, message_id, text, keyboard):
    """Change a message in place; "not modified" (the same numbers) is not an error."""
    try:
        call("student", "editMessageText", {"chat_id": chat_id, "message_id": message_id, "text": text,
                                            "parse_mode": "HTML", "reply_markup": keyboard})
    except TelegramError as e:
        if "not modified" not in str(e):
            log.warning("Telegram: could not update a message: %s", e)


def results_state(db, progress, profile):
    points, _ = progress(profile["id"])
    return telegram_widgets.progress_state(profile, points, now().date())


def handle_student(db, progress, update):
    """One update for @testdayuzbot. `progress(user_id)` gives (points, activity) as on the Account page."""
    if "widget_query" in update:
        q = update["widget_query"]
        chat_id = (q.get("chat") or {}).get("id")
        profile = profile_for_chat(db, chat_id) if chat_id else None
        data = results_state(db, progress, profile) if profile and q.get("data") == "r" else ""
        quietly("student", "answerWidgetQuery", {"widget_query_id": q["id"], **({"data": data} if data else {})})
        if data and q.get("message_id"):
            try:
                call("student", "editMessageWidgetData", {"chat_id": chat_id, "message_id": q["message_id"], "chat_data": data})
            except TelegramError as e:
                if "not modified" not in str(e):
                    log.warning("Telegram: could not refresh a results card: %s", e)
        return
    if "callback_query" in update:
        cb = update["callback_query"]
        lang = lang_of(cb.get("from"))
        message = cb.get("message") or {}
        chat_id = (message.get("chat") or {}).get("id") or (cb.get("from") or {}).get("id")
        data = str(cb.get("data") or "")
        if data.startswith("k") or data == "rr":     # a calculator button, or "refresh" on a results message
            state = telegram_widgets.calc_parse(data)
            refresh = data == "rr" and message.get("message_id")
            profile = profile_for_chat(db, chat_id) if refresh else None
            note = telegram_widgets.words(lang)["updated"] + " ✓" if profile else None
            quietly("student", "answerCallbackQuery", {"callback_query_id": cb["id"], **({"text": note} if note else {})})
            if not message.get("message_id") or not CALC_TAPS.allow(chat_id):
                return
            if state:
                _edit(chat_id, message["message_id"], telegram_widgets.calc_text(lang, state),
                      telegram_widgets.calc_keyboard(lang, state))
            elif profile:
                _edit(chat_id, message["message_id"],
                      telegram_widgets.progress_text(lang, results_state(db, progress, profile)), results_keyboard(lang))
            return
        quietly("student", "answerCallbackQuery", {"callback_query_id": cb["id"]})
        if not STUDENT_MESSAGES.allow(chat_id):
            return
        if cb.get("data") == "calc":
            send_calculator(chat_id, lang)
        elif cb.get("data") == "results":
            send_results(db, progress, chat_id, lang)
        return
    msg = update.get("message") or {}
    chat = msg.get("chat") or {}
    if chat.get("type") != "private":
        return
    chat_id, lang = chat["id"], lang_of(msg.get("from"))
    if not STUDENT_MESSAGES.allow(chat_id):
        return
    text = str(msg.get("text") or "").strip()
    command, _, arg = text.partition(" ")
    command = command.split("@")[0].lower()
    if command == "/start" and arg:
        user_id = user_from_code(arg.strip())
        if not user_id or not db.select("profiles", {"id": user_id}, limit=1):
            call("student", "sendMessage", {"chat_id": chat_id, "text": WORDS[lang]["bad_link"], "reply_markup": menu(lang, False)})
            return
        connect(db, user_id, chat_id)
        call("student", "sendMessage", {"chat_id": chat_id, "text": WORDS[lang]["linked"], "reply_markup": menu(lang, True)})
        send_results(db, progress, chat_id, lang)
        return
    if command in ("/calc", "/calculator"):
        send_calculator(chat_id, lang)
    elif command in ("/results", "/progress"):
        send_results(db, progress, chat_id, lang)
    elif command in ("/stop", "/unlink"):
        profile = profile_for_chat(db, chat_id)
        if profile:
            disconnect(db, profile["id"])
        call("student", "sendMessage", {"chat_id": chat_id, "text": WORDS[lang]["unlinked"]})
    else:
        linked = profile_for_chat(db, chat_id) is not None
        call("student", "sendMessage", {"chat_id": chat_id, "text": WORDS[lang]["hello"], "reply_markup": menu(lang, linked)})


# --------------------------------------------------------------------------
# Messages to a student (results, reminders)
# --------------------------------------------------------------------------

def notify(db, user_id, key, button=None, **values):
    """Send one of WORDS[...][key] to the student's Telegram if it is connected. True if sent."""
    if not configured("student"):
        return False
    rows = db.select("profiles", {"id": user_id}, limit=1)
    profile = rows[0] if rows else None
    chat_id = profile.get("telegram_id") if profile else None
    if not chat_id:
        return False
    lang = "uz"
    text = WORDS[lang][key].format(**values)
    payload = {"chat_id": chat_id, "text": text}
    if button:
        payload["reply_markup"] = {"inline_keyboard": [[{"text": WORDS[lang][button[0]], "url": button[1]}]]}
    try:
        call("student", "sendMessage", payload)
        return True
    except TelegramError as e:
        if e.code == 403:   # the student blocked the bot: stop writing to them
            disconnect(db, user_id)
        log.warning("Telegram: could not message a student: %s", e)
        return False


def speaking_result_ready(db, sub, result):
    band = result.get("overallBand")
    if band is None:
        return
    notify(db, sub["user_id"], "speaking_ready", ("open_result", f"{SITE}/#/speaking/{sub['id']}"), band=f"{float(band):.1f}")


def pass_ending(db, user_id, ends_at):
    date = str(ends_at)[:10]
    notify(db, user_id, "pass_ending", ("renew", f"{SITE}/#/pricing"), date=date)


_reminded = set()


def exam_reminders(db, at=None):
    """At about 9:00 in Tashkent, remind students whose exam is in 7 days or tomorrow. Returns how many were sent."""
    at = at or now()
    local = at + datetime.timedelta(hours=5)
    if local.hour != 9:
        return 0
    sent = 0
    for days, key in ((7, "exam_7"), (1, "exam_1")):
        day = (local.date() + datetime.timedelta(days=days)).isoformat()
        for p in db.select("profiles", {"exam_date": day}, limit=2000):
            mark = (p["id"], day, key)
            if not p.get("telegram_id") or mark in _reminded:
                continue
            _reminded.add(mark)
            if notify(db, p["id"], key, ("practice", f"{SITE}/")):
                sent += 1
    return sent


# --------------------------------------------------------------------------
# The support bot: students write, the owner answers
# --------------------------------------------------------------------------

SUPPORT_MESSAGES = guard.Window("TELEGRAM_SUPPORT_PER_USER_PER_HOUR", 20, 3600)
_thanked = {}
_threads = {}            # message id in the owner's chat -> the student's chat id (the header line carries it too)
_threads_lock = threading.Lock()
MARK = re.compile(r"#u(\d{3,15})\b")


def _remember(owner_message_id, student_id):
    with _threads_lock:
        _threads[owner_message_id] = student_id
        if len(_threads) > 5000:
            for k in list(_threads)[:2500]:
                del _threads[k]


def run_later(fn):
    """The AI answer runs after Telegram has been answered, so a slow model never makes Telegram send the update
    again. Tests replace this to run it at once."""
    threading.Thread(target=fn, daemon=True).start()


_drafts = {}             # draft id -> (the student's chat id, the AI's text); the owner sends or skips it
_drafts_lock = threading.Lock()


def _keep_draft(student_id, text):
    draft_id = secrets.token_hex(4)
    with _drafts_lock:
        _drafts[draft_id] = (student_id, text)
        if len(_drafts) > 500:
            for k in list(_drafts)[:250]:
                del _drafts[k]
    return draft_id


def _thank(chat_id, words):
    if _thanked.get(chat_id, 0) < time.time() - 1800:   # one thank-you per half hour, not one per message
        _thanked[chat_id] = time.time()
        call("support", "sendMessage", {"chat_id": chat_id, "text": words["got"]})


def support_ai_reply(student_id, lang, text, header_id, mode):
    """Ask the AI about one student message; in draft mode show the owner a draft to send, in auto mode answer the
    student (or hand the message to the owner). Never raises."""
    owner = owner_chat()
    words = SUPPORT_WORDS[lang]
    try:
        r = support_ai.answer(text)
    except Exception as e:  # noqa: BLE001 — a failing model must never lose the message: the owner has it already
        log.warning("Support AI failed: %s", e)
        if mode == "auto":
            quietly("support", "sendMessage", {"chat_id": student_id, "text": words["got"]})
        return
    note = f"{r['model'].split('/')[-1]} · ${r['cost']:.5f} · {r['seconds']}s"
    flags = " · ⚠️ payment/order/complaint" if r["sensitive"] else ""
    reply_to = {"reply_to_message_id": header_id} if header_id else {}
    if mode == "draft":
        if r["handoff"] or not r["reply"]:
            sent = quietly("support", "sendMessage", {"chat_id": owner, **reply_to,
                                                      "text": f"🤖 No draft: the AI says a person should answer ({note}){flags}"})
        else:
            draft_id = _keep_draft(student_id, r["reply"])
            sent = quietly("support", "sendMessage", {
                "chat_id": owner, **reply_to, "text": f"🤖 Draft ({note}){flags}:\n\n{r['reply']}",
                "reply_markup": {"inline_keyboard": [[{"text": "✅ Send", "callback_data": f"sa:{draft_id}"},
                                                      {"text": "🗑 Skip", "callback_data": f"sx:{draft_id}"}]]}})
    elif r["handoff"] or r["sensitive"] or not r["reply"]:
        quietly("support", "sendMessage", {"chat_id": student_id, "text": words["got"]})
        sent = quietly("support", "sendMessage", {"chat_id": owner, **reply_to,
                                                  "text": f"⚠️ Needs you: the AI handed this over ({note}){flags}"})
    else:
        quietly("support", "sendMessage", {"chat_id": student_id, "text": f"{r['reply']}\n\n{words['ai_note']}"})
        sent = quietly("support", "sendMessage", {"chat_id": owner, **reply_to,
                                                  "text": f"🤖 Answered automatically ({note}):\n\n{r['reply']}"})
    if sent:
        _remember(sent["message_id"], student_id)     # the owner can reply to this line too


def support_try_text(r):
    """How the owner sees a test answer from /ai."""
    if r.get("error"):
        return f"🤖 The AI failed: {r['error']}"
    verdict = ("would hand it to you (a student would get \"we'll answer soon\")" if r["handoff"] or r["sensitive"]
               else "would answer by itself in auto mode")
    flags = " ⚠️ payment/order/complaint topic" if r["sensitive"] else ""
    return (f"🤖 {r['model'].split('/')[-1]} · ${r['cost']:.5f} · {r['seconds']}s — {verdict}{flags}\n\n"
            f"{r['reply'] or '(no answer)'}")


def support_try(owner, question, reply_to=None):
    try:
        r = support_ai.answer(question)
    except Exception as e:  # noqa: BLE001
        r = {"error": str(e)[:200]}
    quietly("support", "sendMessage", {"chat_id": owner, "text": support_try_text(r),
                                       **({"reply_to_message_id": reply_to} if reply_to else {})})


def support_callback(cb):
    """The owner's ✅ Send / 🗑 Skip on a draft. Only the owner's taps count."""
    owner = owner_chat()
    data = str(cb.get("data") or "")
    if owner is None or (cb.get("from") or {}).get("id") != owner or not re.fullmatch(r"s[ax]:[0-9a-f]{8}", data):
        quietly("support", "answerCallbackQuery", {"callback_query_id": cb["id"]})
        return
    with _drafts_lock:
        draft = _drafts.pop(data[3:], None)
    message = cb.get("message") or {}
    if not draft:
        quietly("support", "answerCallbackQuery", {"callback_query_id": cb["id"], "text": "This draft is gone (already sent or the server restarted)."})
        return
    student_id, text = draft
    if data.startswith("sa:"):
        try:
            call("support", "sendMessage", {"chat_id": student_id, "text": text})
            status = "✓ Sent"
        except TelegramError as e:
            status = f"Could not send: {e}"
    else:
        status = "Skipped"
    quietly("support", "answerCallbackQuery", {"callback_query_id": cb["id"], "text": status})
    if message.get("message_id"):
        quietly("support", "editMessageText", {"chat_id": owner, "message_id": message["message_id"],
                                               "text": f"{message.get('text') or ''}\n\n— {status}"[:4000]})


def handle_support(db, update):
    if "callback_query" in update:
        support_callback(update["callback_query"])
        return
    msg = update.get("message") or {}
    chat = msg.get("chat") or {}
    if chat.get("type") != "private":
        return
    sender = msg.get("from") or {}
    owner = owner_chat()
    lang = lang_of(sender)
    words = SUPPORT_WORDS[lang]
    text = str(msg.get("text") or "")
    if owner is not None and chat["id"] == owner:
        # "/ai <question>": the owner tries the AI helper as if a student had asked; nothing is sent to anyone else.
        command, _, question = text.partition(" ")
        if command.split("@")[0].lower() == "/ai":
            if not question.strip():
                call("support", "sendMessage", {"chat_id": owner, "text": "Write it like this: /ai Narxi qancha?"})
            elif not support_ai.available():
                call("support", "sendMessage", {"chat_id": owner, "text": "The AI helper is off (SUPPORT_AI=off, or the site has no AI key)."})
            else:
                run_later(lambda: support_try(owner, question.strip(), msg.get("message_id")))
            return
        reply = msg.get("reply_to_message") or {}
        target = None
        with _threads_lock:
            target = _threads.get(reply.get("message_id"))
        if target is None:
            found = MARK.search(str(reply.get("text") or reply.get("caption") or ""))
            target = int(found.group(1)) if found else None
        if target is None:
            if not text.startswith("/"):
                call("support", "sendMessage", {"chat_id": owner, "text": "Reply to a student's message (the line with #u…) to answer them."})
            return
        try:
            call("support", "copyMessage", {"chat_id": target, "from_chat_id": owner, "message_id": msg["message_id"]})
            call("support", "sendMessage", {"chat_id": owner, "text": "✓ Sent", "reply_to_message_id": msg["message_id"]})
        except TelegramError as e:
            call("support", "sendMessage", {"chat_id": owner, "text": f"Could not send: {e}"})
        return
    if text.split(" ")[0].split("@")[0].lower() == "/start":
        call("support", "sendMessage", {"chat_id": chat["id"], "text": words["hello"]})
        return
    if owner is None:
        call("support", "sendMessage", {"chat_id": chat["id"], "text": words["off"]})
        return
    if not SUPPORT_MESSAGES.allow(chat["id"]):
        if _thanked.get(("slow", chat["id"]), 0) < time.time() - 600:
            _thanked[("slow", chat["id"])] = time.time()
            call("support", "sendMessage", {"chat_id": chat["id"], "text": words["slow"]})
        return
    name = " ".join(x for x in (sender.get("first_name"), sender.get("last_name")) if x)[:60]
    who = f"@{sender['username']}" if sender.get("username") else ""
    profile = profile_for_chat(db, chat["id"]) if "telegram_id" in _profile_columns(db) else None
    account = f" · {profile['email']}" if profile else ""
    header = call("support", "sendMessage", {"chat_id": owner, "text": f"💬 #u{chat['id']} {name} {who}{account}".strip()})
    copied = call("support", "copyMessage", {"chat_id": owner, "from_chat_id": chat["id"], "message_id": msg["message_id"]})
    if header:
        _remember(header["message_id"], chat["id"])
    if copied:
        _remember(copied["message_id"], chat["id"])
    # The AI looks at text messages only (photos and voice messages are for a person), within its limits.
    ai_mode = support_ai.mode() if support_ai.available() else "off"
    if ai_mode != "off" and text.strip() and not text.startswith("/") and support_ai.allowed(chat["id"]):
        student_id, header_id = chat["id"], (header or {}).get("message_id")
        run_later(lambda: support_ai_reply(student_id, lang, text, header_id, ai_mode))
        if ai_mode == "auto":
            return                  # the AI's answer (or its hand-over note) is the reply
    _thank(chat["id"], words)


_columns_cache = {}


def _profile_columns(db):
    """Whether the profiles table has telegram_id yet (the Supabase SQL block may not have been run)."""
    if "profiles" not in _columns_cache:
        try:
            db.select("profiles", {"telegram_id": 0}, limit=1)
            _columns_cache["profiles"] = {"telegram_id"}
        except Exception:  # noqa: BLE001
            _columns_cache["profiles"] = set()
    return _columns_cache["profiles"]


def handle_update(bot, db, progress, update):
    """Never raises: Telegram would only send the update again."""
    try:
        if bot == "student":
            handle_student(db, progress, update)
        elif bot == "support":
            handle_support(db, update)
    except TelegramError as e:
        log.warning("Telegram %s bot: %s", bot, e)
    except Exception:  # noqa: BLE001
        log.exception("Telegram %s bot: the update could not be handled", bot)
