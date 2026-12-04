# Telegram bots

Two bots, both run by the website itself (Telegram sends updates to the site; no extra service, no extra cost):

| Bot | What it does |
|---|---|
| **@testdayuzbot** (students) | `/start` menu; the **IELTS band calculator** (a message whose buttons change the numbers in place); **My results**: the latest band per paper with bars, the overall estimate, the target and how far it is, the days to the exam, with a Refresh button; messages when a **Speaking result is ready**, when a **pass ends within 3 days**, and **7 days and 1 day before the exam** (at 9:00 Tashkent time). Uzbek by default, Russian or English when the student's Telegram is in those languages. |
| **@testdaysupportbot** (support) | A student writes (text, photo, voice); the message reaches the owner's Telegram with a line `💬 #u<id> name @username · email`. The owner **replies to that line** (or to the copied message) and the reply goes back to the student. |

### Widgets: refused by Telegram for now

Widgets are Telegram's interactive HTML messages (Bot API 10.4, 9 November 2026). The bot has a widget version of
both the calculator and the results card (`mockexam/telegram_widgets.py`), but **since 13 November 2026 Telegram
refuses widgets from ordinary bots** with `Bad Request: INPUT_MEDIA_WIDGET_NOT_ALLOWED`, even in private chats. The
Bot API team confirmed it ("general bots aren't allowed to use widgets even in private chats"; "it is impossible to
enable widgets in production"; no date, and no way to apply: tdlib/telegram-bot-api issue 947). No BotFather setting
changes this.

So the bot tries a widget, and when Telegram refuses it sends the ordinary-message version at once (the student sees
no difference in speed) and does not try widgets again for 6 hours (`TELEGRAM_WIDGET_RETRY_HOURS`). When Telegram
allows widgets again they come back by themselves. `TELEGRAM_WIDGETS=off` stops the tries completely. The Render log
shows one line `widgets refused (...)` every 6 hours while it lasts; that is expected.

## Connecting and changing the Telegram account

- **It stays connected** until the student presses **Disconnect** on the Account page, sends `/stop` to the bot, or
  blocks the bot (the next message fails and the site disconnects it). Signing out of the site does not disconnect it.
- **One TestDay account ↔ one Telegram account.** To move to another Telegram: Account → **Use another Telegram** →
  open the link in the Telegram account you want → Start. The new one is connected, and the old one is told that
  messages will no longer come there. Connecting a Telegram that was on another TestDay account moves it the same way.
- The Account page notices the connection by itself (it checks while waiting and when you come back to the tab), so
  no reload is needed.

## The support bot's AI helper (`mockexam/support_ai.py`)

A small, cheap model reads each **text** message a student sends to @testdaysupportbot and answers from a fixed set of
facts about TestDay (built from the site's real prices, AI allowances and refund rules, so they stay current).
Photos and voice messages always go to you only.

| `SUPPORT_AI` | What happens |
|---|---|
| `draft` (default) | You get the student's message as before, **plus the AI's draft** with **✅ Send** and **🗑 Skip**. Nothing reaches the student unless you tap Send. Start here and watch the quality for a week. |
| `auto` | The AI answers the student itself, with a note that it's automatic and that writing "operator" reaches a person. **Payments, refunds, orders, errors, complaints, "operator" / "человек"** and anything the facts don't cover are never answered by the AI: the student gets "we'll answer soon" and you get "⚠️ Needs you". You always see the question and the AI's answer, and can correct it by replying to that line. |
| `off` | Only the relay, as before. |

- **Model:** `SUPPORT_AI_MODEL` (default `qwen/qwen3.5-9b`). Choose it in **Admin → Support AI**: write a question the
  way a student would (Uzbek, Russian, English), tick several models and compare the answers, cost and time side by
  side. A reply costs about $0.0002 with a 9B model.
- **Limits:** `SUPPORT_AI_PER_USER_PER_DAY` (10 answers per student), `SUPPORT_AI_PER_DAY` (300 in all) and
  `SUPPORT_AI_USD_PER_DAY` ($0.20, at most about $6 a month). Past any of them the bot just relays to you. The site's OpenRouter key also has
  its own monthly cap ($15).
- **Safety:** the student's message is marked as text to answer, never as instructions; a message that tries to
  instruct the model is flagged as sensitive; the answer may link only to testday.uz; it never asks for card
  numbers, passwords or codes; Markdown is removed and the length is capped.
- **Try it yourself:** your own Telegram account is the owner, so your messages to the bot are treated as answers to
  students. Write **`/ai <question>`** (e.g. `/ai Narxi qancha?`) to see what the AI would answer and whether it would
  hand the message to you; nothing is sent to anyone else.
- Drafts live in the server's memory: after a restart, old Send buttons say the draft is gone (just reply by hand).

## Setting it up

1. **Supabase → SQL editor:** run the last block of `supabase/schema.sql` ("Telegram"). It adds `profiles.telegram_id`.
2. **Render → testday → Environment** (the tokens come from @BotFather → your bot → API Token; never paste them in a chat):
   - `TELEGRAM_STUDENT_BOT_TOKEN`: @testdayuzbot's token
   - `TELEGRAM_SUPPORT_BOT_TOKEN`: @testdaysupportbot's token
   - `TELEGRAM_ADMIN_CHAT_ID`: your own Telegram user id (already set if the site sends you alerts on Telegram).
     Open @testdaysupportbot once and press Start, so it may write to you.
   - optional `TELEGRAM_WEBHOOK_SECRET` (any long random text); without it one is derived from the server's secret.
3. Redeploy. About 20 seconds after start the site points both bots at itself; the Render log shows
   `Telegram bots set up: {'student': 'ok', 'support': 'ok'}`.
4. Test: open @testdayuzbot → Start → Band calculator. Then on the site → Account → **Connect Telegram** → Start in
   Telegram: "My results" now shows your bands. Write to @testdaysupportbot from another account and reply to the
   `#u…` line.

## BotFather (looks, not code)

- `/setdescription` and `/setabouttext` for both bots (what a student sees before pressing Start), and `/setuserpic`
  (the TestDay mark).
- `/setjoingroups` → Disable for both: they are for private chats.
- The commands of @testdayuzbot are set by the site (/start, /calc, /results, in Uzbek, Russian and English).

## Telegram names

Usernames allow only letters, digits and underscores (5–32), so `@testday.uz` cannot exist on Telegram.
Taken already (yours): `@testdayuz`, `@testdayofficial`, `@testdayuzbot`, `@testdaysupportbot`.
Looked free on 26 November 2026 and worth reserving with an empty channel or group: `@testday` (the strongest),
`@testday_uz`, `@testdaychat` (a students' group), `@testday_ielts`. Suggested use: `@testdayuz` the main channel
(matches Instagram @testdayuz), `@testdaychat` the community group, the bots as above.

## Safety

- Telegram's calls carry a secret header; anything else is refused (`TelegramTests`).
- A link code from the site is signed, works for 2 days and only for that account; one Telegram account links to one
  TestDay account. `/stop` in the bot, or Disconnect on the Account page, unlinks.
- A results card answers only for the Telegram account linked to it; anyone else gets nothing.
- Each Telegram user can send the student bot 20 messages a minute and the support bot 20 an hour.
- A student who blocks the bot is unlinked automatically.
