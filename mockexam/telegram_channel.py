"""
The TestDay Telegram channel (@testdayuz), run by @testdayuzbot.

  posting      POST /api/admin/telegram/post (admin token) puts a text, or a photo with a caption, and an optional
               button into the channel. The daily scheduled task writes the post and calls this.
  comments     Comments under channel posts arrive in the channel's discussion group. The bot (an admin there, so it
               sees every message) answers questions with the support agent, briefly and in public; anything a
               person must act on goes to the owner like a support problem, and the student is pointed to
               @testdaysupportbot (no emails or order numbers in public). Other comments ("rahmat", "🔥") get a 👍.
  the log      The last COMMENTS_KEPT comments and the bot's replies, kept in memory (a deploy clears it), for
               GET /api/admin/telegram/comments, which the daily report reads.

Setup (docs/TELEGRAM.md): make @testdayuzbot an admin of the channel (Post messages) and of its discussion group.
"""

import collections
import logging
import os
import re
import threading
import time

from . import support_ai

log = logging.getLogger("mockexam.telegram")

COMMENTS_KEPT = 300
MAX_TEXT = 4096
MAX_CAPTION = 1024

_comments = collections.deque(maxlen=COMMENTS_KEPT)
_lock = threading.Lock()
_groups = set()          # discussion groups seen carrying our channel's posts
_threads = {}            # (group id, the post's copy in the group) -> the channel post id


def channel():
    """The channel's @username (or numeric id), from TELEGRAM_CHANNEL; @testdayuz by default."""
    value = os.environ.get("TELEGRAM_CHANNEL", "").strip() or "@testdayuz"
    return value if value.lstrip("-").isdigit() or value.startswith("@") else "@" + value


def _as_channel(value):
    value = str(value or "").strip()
    return value if value.lstrip("-").isdigit() or value.startswith("@") else "@" + value


def channels():
    """Channels the bot may post to: TELEGRAM_CHANNEL and TELEGRAM_EXTRA_CHANNELS (comma separated; default
    @testdayofficial). Comments are answered only under the main channel's posts."""
    extra = os.environ.get("TELEGRAM_EXTRA_CHANNELS", "@testdayofficial")
    out = [channel()] + [_as_channel(c) for c in extra.split(",") if c.strip()]
    return list(dict.fromkeys(c.lower() if c.startswith("@") else c for c in out))


def pick_channel(value):
    """The channel a post goes to: the main one by default, or another allowed one; PostError otherwise."""
    if not value:
        return channel()
    wanted = _as_channel(value)
    wanted = wanted.lower() if wanted.startswith("@") else wanted
    if wanted not in channels():
        raise PostError(f"The bot may post only to {', '.join(channels())}.")
    return wanted


def _is_our_channel(chat):
    chat = chat or {}
    ours = channel()
    if ours.lstrip("-").isdigit():
        return str(chat.get("id")) == ours
    return str(chat.get("username") or "").lower() == ours[1:].lower()


# --------------------------------------------------------------------------
# Posting
# --------------------------------------------------------------------------

_ALLOWED_BUTTON = re.compile(r"^https://(?:www\.)?(?:testday\.uz|t\.me)(?:/\S*)?$", re.IGNORECASE)


class PostError(ValueError):
    pass


def check_post(body):
    """The post the admin endpoint was sent, checked: {"text", "photo_url", "button"} or PostError."""
    if not isinstance(body, dict):
        raise PostError("Send a JSON object.")
    text = str(body.get("text") or "").strip()
    photo = str(body.get("photo_url") or "").strip()
    if not text:
        raise PostError("The post needs a text.")
    limit = MAX_CAPTION if photo else MAX_TEXT
    if len(text) > limit:
        raise PostError(f"The text is {len(text)} characters; Telegram allows {limit}"
                        f"{' under a photo' if photo else ''}.")
    if photo and not photo.startswith("https://"):
        raise PostError("photo_url must be an https:// address.")
    button = None
    label, url = str(body.get("button_text") or "").strip(), str(body.get("button_url") or "").strip()
    if label or url:
        if not (label and url):
            raise PostError("A button needs both button_text and button_url.")
        if len(label) > 64:
            raise PostError("button_text is too long (64 characters at most).")
        if not _ALLOWED_BUTTON.match(url):
            raise PostError("button_url must be a testday.uz or t.me address.")
        button = {"text": label, "url": url}
    return {"text": text, "photo_url": photo, "button": button, "channel": pick_channel(body.get("channel"))}


def post(call, body):
    """Puts one checked post into the channel through `call(bot, method, payload)`. Returns {"message_id", "link"}."""
    p = check_post(body)
    payload = {"chat_id": p["channel"]}
    if p["button"]:
        payload["reply_markup"] = {"inline_keyboard": [[p["button"]]]}
    if p["photo_url"]:
        sent = call("student", "sendPhoto", {**payload, "photo": p["photo_url"], "caption": p["text"]})
    else:
        sent = call("student", "sendMessage", {**payload, "text": p["text"],
                                               "link_preview_options": {"is_disabled": not p["button"]}})
    message_id = (sent or {}).get("message_id")
    ours = p["channel"]
    link = f"https://t.me/{ours[1:]}/{message_id}" if message_id and ours.startswith("@") else None
    log.info("Telegram channel: posted message %s", message_id)
    return {"message_id": message_id, "link": link}


def status(call, which=None):
    """Whether the bot can post: the channel's subscriber count and the bot's rights there."""
    try:
        target = pick_channel(which)
    except PostError as e:
        return {"channel": which, "problem": str(e)}
    out = {"channel": target, "channels": channels(), "subscribers": None, "bot_is_admin": False, "can_post": False,
           "discussion_groups_seen": len(_groups)}
    try:
        out["subscribers"] = call("student", "getChatMemberCount", {"chat_id": target})
        me = call("student", "getMe", {})
        member = call("student", "getChatMember", {"chat_id": target, "user_id": me["id"]})
        out["bot_is_admin"] = member.get("status") in ("administrator", "creator")
        out["can_post"] = member.get("status") == "creator" or bool(member.get("can_post_messages"))
    except Exception as e:  # noqa: BLE001 — the status says what failed instead
        out["problem"] = str(e)
    return out


# --------------------------------------------------------------------------
# Comments in the discussion group
# --------------------------------------------------------------------------

_QUESTION = re.compile(
    r"\?|\b(?:qanday|qanaqa|qancha|necha|nima|nimaga|nega|qayer|qachon|qaysi|bormi|mumkinmi|bo'ladimi|"
    r"как|сколько|где|почему|когда|какой|можно|есть ли|how|what|where|when|why|which|is there)\b",
    re.IGNORECASE)
_PROBLEM = re.compile(
    r"ishlamay|ochilmadi|ochilmayapti|xato|muammo|yordam|не работает|не открывается|ошибк|проблем|помогите|"
    r"doesn'?t work|not working|error|problem|help",
    re.IGNORECASE)

PUBLIC_NOTE = ("This is a PUBLIC comment under a post in TestDay's Telegram channel; everyone can read your answer. "
               "Answer in 1–2 short sentences. Never ask for an email, an order number or any personal detail here: "
               "for a payment, refund or account problem, say kindly that they should write to @testdaysupportbot "
               "and the team will help there (and set escalate).")

SUPPORT_HINT = {"uz": "Iltimos, @testdaysupportbot ga yozing, u yerda yordam beramiz 🙂",
                "ru": "Пожалуйста, напишите в @testdaysupportbot, там поможем 🙂",
                "en": "Please write to @testdaysupportbot and we'll help you there 🙂"}


def needs_answer(text):
    """A question, a problem or anything about money gets an answer; "rahmat" or "🔥" gets a 👍."""
    text = text or ""
    return bool(_QUESTION.search(text) or _PROBLEM.search(text) or support_ai.SENSITIVE.search(text))


def _remember(row):
    with _lock:
        _comments.append(row)


def recent(hours=24):
    since = time.time() - hours * 3600
    with _lock:
        return [dict(r) for r in _comments if r["at"] >= since]


def _post_of(msg):
    """(channel post id or None, whether this message is a comment under one of our channel's posts)."""
    chat_id = (msg.get("chat") or {}).get("id")
    reply = msg.get("reply_to_message") or {}
    if reply.get("is_automatic_forward") and _is_our_channel(reply.get("sender_chat")):
        _learn(chat_id, reply)
        return _threads.get((chat_id, reply.get("message_id"))), True
    thread = msg.get("message_thread_id")
    if thread and chat_id in _groups:        # a reply to another comment, in a post's thread
        return _threads.get((chat_id, thread)), True
    return None, False


def _learn(chat_id, forwarded):
    """Our channel's post, copied into its discussion group: remember the group and which post the copy is."""
    _groups.add(chat_id)
    origin = forwarded.get("forward_origin") or {}
    post_id = origin.get("message_id") or forwarded.get("forward_from_message_id")
    with _lock:
        _threads[(chat_id, forwarded.get("message_id"))] = post_id
        if len(_threads) > 2000:
            for k in list(_threads)[:1000]:
                del _threads[k]


def handle_group(call, report_problem, run_later, msg):
    """One message in a group the bot is in. Only comments under our channel's posts are logged and answered."""
    chat = msg.get("chat") or {}
    sender = msg.get("from") or {}
    if msg.get("is_automatic_forward") and _is_our_channel(msg.get("sender_chat")):
        _learn(chat.get("id"), msg)         # our channel's post reached this group: it is the discussion group
        return
    if sender.get("is_bot") or msg.get("sender_chat"):
        return                              # other bots, the channel itself, people writing as a channel
    post_id, under_ours = _post_of(msg)
    if not under_ours:
        return
    text = str(msg.get("text") or msg.get("caption") or "").strip()
    name = " ".join(x for x in (sender.get("first_name"), sender.get("last_name")) if x)[:60]
    row = {"at": time.time(), "post": post_id, "from": name, "username": sender.get("username") or "",
           "text": text[:1000], "reply": None, "escalated": False}
    _remember(row)
    if not text:
        return
    if not needs_answer(text) or not support_ai.available():
        call("student", "setMessageReaction", {"chat_id": chat["id"], "message_id": msg["message_id"],
                                               "reaction": [{"type": "emoji", "emoji": "👍"}]})
        return
    if not support_ai.allowed(("comment", sender.get("id"))):
        return
    run_later(lambda: _answer(call, report_problem, chat["id"], msg["message_id"], sender, name, text, row))


def _answer(call, report_problem, chat_id, message_id, sender, name, text, row):
    """The support agent answers one comment in public. Never raises."""
    try:
        r = support_ai.answer(text, name=name, note=PUBLIC_NOTE)
    except Exception as e:  # noqa: BLE001 — an unanswered comment is shown in the daily report
        log.warning("Telegram channel: the AI could not answer a comment: %s", e)
        return
    reply = r["reply"]
    if r["escalate"]:
        hint = SUPPORT_HINT.get(r.get("language"), SUPPORT_HINT["uz"])
        reply = reply if "@testdaysupportbot" in (reply or "") else f"{reply}\n\n{hint}".strip()
        row["escalated"] = True
        student = {"id": sender.get("id"), "name": name, "username": sender.get("username") or "", "email": ""}
        report_problem(student, r["category"], f"(channel comment) {r['summary'] or text[:200]}", text,
                       f"Channel comment: {text}\nYou (in public): {reply}")
    if not reply:
        return
    sent = None
    try:
        sent = call("student", "sendMessage", {"chat_id": chat_id, "text": reply,
                                               "reply_parameters": {"message_id": message_id}})
    except Exception as e:  # noqa: BLE001
        log.warning("Telegram channel: could not reply to a comment: %s", e)
    if sent:
        row["reply"] = reply
