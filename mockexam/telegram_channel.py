"""
The TestDay Telegram channel (@testdayuz), run by @testdayuzbot.

  posting      POST /api/admin/telegram/post (admin token) puts a text, or a photo with a caption, and an optional
               button into a channel. The daily scheduled task writes the post and calls this.
  review       Posts go to the test channel first (TELEGRAM_REVIEW_CHANNEL, @testdayofficial). The owner then gets a
               message from @testdaysupportbot with Publish and Skip buttons; Publish copies the test post, as it
               looks then (edits included), into @testdayuz. Posting straight to @testdayuz is refused unless
               TELEGRAM_REVIEW=off. The last POSTS_KEPT posts and what happened to them are kept in memory.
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
POSTS_KEPT = 60
MAX_TEXT = 4096
MAX_CAPTION = 1024

_comments = collections.deque(maxlen=COMMENTS_KEPT)
_posts = collections.deque(maxlen=POSTS_KEPT)
_lock = threading.Lock()
_publish_lock = threading.Lock()
_published = {}          # test post id -> the link of its copy in the main channel
_groups = set()          # discussion groups seen carrying our channel's posts
_threads = {}            # (group id, the post's copy in the group) -> the channel post id


def channel():
    """The channel's @username (or numeric id), from TELEGRAM_CHANNEL; @testdayuz by default."""
    value = os.environ.get("TELEGRAM_CHANNEL", "").strip() or "@testdayuz"
    return value if value.lstrip("-").isdigit() or value.startswith("@") else "@" + value


def _as_channel(value):
    value = str(value or "").strip()
    return value if value.lstrip("-").isdigit() or value.startswith("@") else "@" + value


def _norm(value):
    return value.lower() if value.startswith("@") else value


def review_channel():
    """The test channel posts go to first, from TELEGRAM_REVIEW_CHANNEL; @testdayofficial by default."""
    return _norm(_as_channel(os.environ.get("TELEGRAM_REVIEW_CHANNEL", "").strip() or "@testdayofficial"))


def review_on():
    """Whether posts must go through the test channel first (TELEGRAM_REVIEW=off turns it off)."""
    return os.environ.get("TELEGRAM_REVIEW", "").strip().lower() not in ("off", "0", "no", "false")


def channels():
    """Channels the bot may post to: TELEGRAM_CHANNEL, the test channel and TELEGRAM_EXTRA_CHANNELS (comma separated;
    default @testdayofficial). Comments are answered only under the main channel's posts."""
    extra = os.environ.get("TELEGRAM_EXTRA_CHANNELS", "@testdayofficial")
    out = [channel(), review_channel()] + [_as_channel(c) for c in extra.split(",") if c.strip()]
    return list(dict.fromkeys(_norm(c) for c in out))


def pick_channel(value):
    """The channel a post goes to: the test channel by default while review is on (the main one otherwise), or another
    allowed one; PostError otherwise."""
    if not value:
        return review_channel() if review_on() else _norm(channel())
    wanted = _norm(_as_channel(value))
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


class ReviewFirst(PostError):
    """A post sent straight to the main channel while review is on."""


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
    target = pick_channel(body.get("channel"))
    if review_on() and target == _norm(channel()) and target != review_channel():
        raise ReviewFirst(f"Posts go to {review_channel()} first. The owner checks it there and publishes it to "
                          f"{channel()} with the Publish button that @testdaysupportbot sends them.")
    return {"text": text, "photo_url": photo, "button": button, "channel": target}


def _link(chat, message_id):
    return f"https://t.me/{chat[1:]}/{message_id}" if message_id and str(chat).startswith("@") else None


def post(call, body, owner=None):
    """Puts one checked post into a channel through `call(bot, method, payload)`. A post in the test channel is then
    sent to the owner's chat (`owner`) with Publish and Skip buttons. Returns {"message_id", "link", "review"?}."""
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
    link = _link(p["channel"], message_id)
    log.info("Telegram channel: posted message %s to %s", message_id, p["channel"])
    row = {"at": time.time(), "channel": p["channel"], "message_id": message_id, "link": link, "text": p["text"],
           "photo": bool(p["photo_url"]), "review": None, "published": None, "skipped": False}
    out = {"message_id": message_id, "link": link}
    if p["channel"] == review_channel() and message_id and review_on():
        row["review"] = out["review"] = _ask_owner(call, owner, message_id, link, p["text"])
    with _lock:
        _posts.append(row)
    return out


def _ask_owner(call, owner, message_id, link, text):
    """The owner gets the test post's link with Publish and Skip buttons. Returns "sent" or why it was not sent."""
    if owner is None:
        return "not sent: TELEGRAM_ADMIN_CHAT_ID is not set"
    first = text.strip().splitlines()[0][:120] if text.strip() else ""
    note = (f"📝 New post in {review_channel()}, waiting for you:\n{link or review_channel()}\n\n"
            f"«{first}»\n\nCheck it there (you can edit it there too). "
            f"Publish copies it to {channel()} exactly as it looks then.")
    keyboard = [[{"text": f"✅ Publish to {channel()}", "callback_data": f"pub:{message_id}"},
                 {"text": "✖ Skip", "callback_data": f"skip:{message_id}"}]]
    try:
        call("support", "sendMessage", {"chat_id": owner, "text": note, "reply_markup": {"inline_keyboard": keyboard}})
    except Exception as e:  # noqa: BLE001 — the post is in the test channel; the answer says the owner was not told
        log.warning("Telegram channel: could not send the post to the owner: %s", e)
        return f"not sent: {e}"
    return "sent"


def recent_posts():
    with _lock:
        return [dict(r) for r in _posts]


def _mark(message_id, **changes):
    with _lock:
        for row in _posts:
            if row["channel"] == review_channel() and row["message_id"] == message_id:
                row.update(changes)


_REVIEW_DATA = re.compile(r"^(pub|skip):(\d{1,12})$")


def handle_review(call, owner, query):
    """A tap on Publish or Skip under a post the owner was sent. Returns False for any other button.
    Publish copies the test post into the main channel once (a second tap shows the link); only the owner's chat
    may publish."""
    found = _REVIEW_DATA.match(str(query.get("data") or ""))
    if not found:
        return False
    action, test_id = found.group(1), int(found.group(2))
    msg = query.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")

    def answer(text, alert=False):
        try:
            call("support", "answerCallbackQuery", {"callback_query_id": query.get("id"), "text": text[:200],
                                                    "show_alert": alert})
        except Exception as e:  # noqa: BLE001
            log.warning("Telegram channel: could not answer a button tap: %s", e)

    def close(line):
        """The owner's message keeps its text, loses its buttons and says what happened."""
        try:
            call("support", "editMessageText", {"chat_id": chat_id, "message_id": msg.get("message_id"),
                                                "text": f"{msg.get('text') or ''}\n\n{line}".strip()})
        except Exception as e:  # noqa: BLE001
            log.warning("Telegram channel: could not update the owner's message: %s", e)

    if owner is None or chat_id != owner:
        answer("Only the owner can publish posts.", alert=True)
        return True
    with _publish_lock:
        done = _published.get(test_id)
        if done:
            answer("Already published.")
            close(f"✅ Published: {done}")
            return True
        if action == "skip":
            _mark(test_id, skipped=True)
            answer("Skipped.")
            close(f"✖ Skipped. It stays only in {review_channel()}.")
            return True
        try:
            sent = call("student", "copyMessage", {"chat_id": channel(), "from_chat_id": review_channel(),
                                                   "message_id": test_id})
        except Exception as e:  # noqa: BLE001 — the owner sees why and can tap again
            log.warning("Telegram channel: could not publish post %s: %s", test_id, e)
            answer(f"Could not publish: {e}", alert=True)
            return True
        link = _link(_norm(channel()), (sent or {}).get("message_id")) or channel()
        _published[test_id] = link
        if len(_published) > 500:
            for k in list(_published)[:250]:
                del _published[k]
    _mark(test_id, published=link)
    log.info("Telegram channel: published test post %s as %s", test_id, link)
    answer("Published ✅")
    close(f"✅ Published: {link}")
    return True


def status(call, which=None):
    """Whether the bot can post: the channel's subscriber count and the bot's rights there."""
    try:
        target = pick_channel(which) if which else _norm(channel())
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
