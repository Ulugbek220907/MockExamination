# Telegram bots

Two bots, both run by the website itself (Telegram sends updates to the site; no extra service, no extra cost):

| Bot | What it does |
|---|---|
| **@testdayuzbot** (students) | `/start` menu; the **IELTS band calculator** (a message whose buttons change the numbers in place); **My results**: the latest band per paper with bars, the overall estimate, the target and how far it is, the days to the exam, with a Refresh button; messages when a **Speaking result is ready**, when a **pass ends within 3 days**, and **7 days and 1 day before the exam** (at 9:00 Tashkent time). Uzbek by default, Russian or English when the student's Telegram is in those languages. |
| **@testdaysupportbot** (support) | A student writes (text, photo, voice); the message reaches the owner's Telegram with a line `💬 #u<id> name @username · email`. The owner **replies to that line** (or to the copied message) and the reply goes back to the student. |

## The channel @testdayuz (posts and comments)

@testdayuzbot also runs the channel (`mockexam/telegram_channel.py`):

- **Posts.** `POST /api/admin/telegram/post` with the admin token puts a post into a channel: `{"text": "…"}`, with
  `"photo_url"` for a photo and caption (1024 characters at most), and `"button_text"` + `"button_url"` for one button
  (testday.uz or t.me links only). `{"poll": {"question", "options": [2–10], "correct": <index>, "explanation"}}` posts a
  Telegram **quiz** instead (anonymous; the right answer and the explanation show after a tap); with `"card"` or `"photo_url"` the picture (a
  reading passage, for example) stands above the question in the same post. `{"check": true}` only
  checks the post. `GET` on the same address says whether the bot
  may post, how many subscribers the channel has, and lists the posts since the last deploy (`posts`: channel, link,
  text, `poll`, `review`, `published`, `skipped`, `auto_publish_at`). The daily scheduled task writes the day's post and calls this.
  The owner wants plain text with the link written in it and no buttons; link to `https://testday.uz/?src=tg` so
  Admin → Growth counts the visits that came from Telegram.
- **Language (the owner, 27 Dec 2026).** Posts and quizzes are in English, like the exam: students come to raise their
  band, not to learn basic English. A quiz is a real exam task: the picture shows the passage, the poll asks the
  question in the form of its type (True / False / Not Given, headings, multiple choice, gap fill). No Uzbek hook line.
- **Review first.** A post goes to the test channel **@testdayofficial** first (the default; naming `@testdayuz` gets
  409). @testdaysupportbot then sends the owner the post's link with two buttons: **✅ Publish to @testdayuz** copies
  the test post into @testdayuz exactly as it looks at that moment (edits made in @testdayofficial included; Telegram
  copies it on its side, so no link preview appears that the test post did not have), once; **✖ Skip** leaves it
  only in the test channel. Only the owner's chat (`TELEGRAM_ADMIN_CHAT_ID`) can press them. The POST answer says
  `"review": "sent"`, or why the owner was not told.
- **Goes out by itself.** If the owner does nothing, the test post is copied to @testdayuz after
  `TELEGRAM_AUTO_PUBLISH_MINUTES` (default 120; `0` waits for the button) and the owner's message changes to
  "✅ Published by itself: link". **✖ Skip** stops it. The timer lives in the server's memory: a deploy during those
  2 hours drops it, and that post then waits for the Publish button. The daily task posts at 17:42, so the post
  reaches @testdayuz at about 19:42, when the channels we compared with get the most views. Past posts can be read at `https://t.me/s/testdayuz` and
  `https://t.me/s/testdayofficial`.
- **Comments.** A comment under a post that asks something, reports a problem or mentions money gets a short public
  answer from the support agent. It never asks for an email or order number in public: a payment, refund or account
  problem is written down for you (Sheet or your chat, like support problems) and the student is sent to
  @testdaysupportbot. Other comments ("rahmat", "🔥") get a 👍. The same AI limits apply as for support.
- **The log.** `GET /api/admin/telegram/comments?hours=24` lists recent comments and the bot's replies (kept in memory;
  a deploy clears it). The daily report reads it.
- **Settings on Render:** `TELEGRAM_CHANNEL` (default `@testdayuz`); `TELEGRAM_REVIEW_CHANNEL` (default
  `@testdayofficial`); `TELEGRAM_REVIEW=off` lets posts go straight to the main channel; `TELEGRAM_AUTO_PUBLISH_MINUTES` (default 120); `TELEGRAM_EXTRA_CHANNELS`
  (comma separated, default `@testdayofficial`): other channels a post may name with `"channel"`. Comments are answered
  under the main channel's posts.

**Setup (once, about 3 minutes, in the Telegram app):**
1. Channel @testdayuz → **Manage channel** (or Edit) → **Administrators** → **Add admin** → search `@testdayuzbot` →
   leave **Post messages** on (you can turn the rest off) → Save.
2. Comments need a discussion group: Channel → Edit → **Discussion** → **Add a group** (create one, e.g.
   "TestDay chat"). Skip if it already has one.
3. Open that group → **Administrators** → **Add admin** → `@testdayuzbot` → Save. (As an admin it sees every comment;
   it needs no special rights there.)
4. Check: `GET /api/admin/telegram/post` shows `"can_post": true`.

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

## The support bot's AI agent (`mockexam/support_ai.py`)

Students write to @testdaysupportbot and an AI agent answers them directly, like a friendly support person: in their
language, short, remembering the last few messages of the conversation (6 hours). It answers only from TestDay's
facts, which are built from the site's real prices, AI allowances and refund rules, so they stay current. No buttons,
no commands except /start, no "message sent" notes.

When something needs a person (a payment that didn't open a pass, money charged, a refund, an account that can't sign
in, a bug, a complaint, deleting data), the agent is understanding, asks for what's missing (the account email, the
order number MX…, what they see) and says the team will get back to them. The problem is written as **a row in your
Google Sheet** (time, status "new", category, a one-line summary, the message, the student's name, @username, Telegram
ID, TestDay email, and the conversation). Money and orders are always written down, even if the model thought it
answered. The same problem from the same student within 10 minutes is written once, unless they add new details (an
order number, an email). If the Sheet isn't set up or fails, the problem comes to your Telegram chat instead (reply to
that message to answer the student), so nothing is lost.

Photos and voice messages: the agent asks the student to write it as text (a photo with a caption is read).
If a student asks whether it's a bot, it says honestly it's TestDay's virtual assistant and the team reads every
problem.

- **Settings on Render:** `SUPPORT_AI` (on by default; `off` = the old relay to your Telegram), `SUPPORT_AI_FALLBACK`
  (models tried in order when the main one fails or is removed; default Gemini 3.1 Flash-Lite, then Gemma 3 27B;
  `none` for no second try), `SUPPORT_AI_MODEL`
  (default `deepseek/deepseek-v4.1-flash`, the owner's choice; the 3B–9B models wrote unnatural Uzbek; compare in **Admin → Support AI**), `SUPPORT_ISSUES_URL`, `SUPPORT_ISSUES_SECRET`.
- **Limits:** `SUPPORT_AI_PER_USER_PER_DAY` (10 answers per student), `SUPPORT_AI_PER_DAY` (300 in all),
  `SUPPORT_AI_USD_PER_DAY` ($0.20, at most about $6 a month). Past a limit (or if the AI fails) the student gets
  "Xabaringizni oldim, tez orada javob beraman" and the message reaches you. The site's OpenRouter key also has its
  own monthly cap ($15). A reply costs about $0.0002 with DeepSeek ($0.0007 with Gemini 3.1 Flash-Lite).
- **Safety:** the student's text is fenced as data and instructions to the model are flagged and written down; the
  answer may link only to testday.uz; it never asks for card numbers, passwords or codes, never promises a refund or a
  band; Markdown is removed and the length is capped. The Sheet only accepts posts with the secret, and the script
  stores every value as text (a message starting with `=` can't become a formula).

### Connecting the Google Sheet (about 5 minutes)

1. Create a Google Sheet, e.g. "TestDay support problems".
2. In it: **Extensions → Apps Script**. Delete what's there and paste the script below. Replace
   `PASTE-YOUR-SECRET-HERE` with a long random text you make up (30+ letters and digits; don't send it to anyone).
   Save.
3. **Deploy → New deployment →** type **Web app**; *Execute as:* **Me**; *Who has access:* **Anyone** → **Deploy**,
   allow the access Google asks for, and copy the **Web app URL** (`https://script.google.com/macros/s/…/exec`).
   ("Anyone" lets the site post to it; the secret keeps everyone else out.)
4. On Render (service `testday`): `SUPPORT_ISSUES_URL` = that URL, `SUPPORT_ISSUES_SECRET` = the same secret. Save.
5. Check **Admin → Support AI**: "Problems go to: your Google Sheet".

```javascript
// TestDay support problems -> this Google Sheet (one row per problem).
const SECRET = 'PASTE-YOUR-SECRET-HERE';
const HEADERS = ['Time (Tashkent)', 'Status', 'Category', 'Summary', 'Message', 'Name', 'Telegram',
                 'Telegram ID', 'TestDay email', 'Conversation'];

function doPost(e) {
  let data;
  try { data = JSON.parse(e.postData.contents); } catch (err) { return reply('bad'); }
  if (!data || data.secret !== SECRET) return reply('no');
  const sheet = SpreadsheetApp.getActiveSpreadsheet().getSheets()[0];
  if (sheet.getLastRow() === 0) { sheet.appendRow(HEADERS); sheet.setFrozenRows(1); }
  // Every value is stored as text: a message starting with = + - @ cannot become a formula.
  const text = (v) => { v = String(v === undefined || v === null ? '' : v); return /^[=+\-@]/.test(v) ? "'" + v : v; };
  sheet.appendRow([data.time, data.status, data.category, data.summary, data.message, data.name,
                   data.username ? '@' + data.username : '', data.telegram_id, data.email, data.conversation].map(text));
  return reply('ok');
}

function reply(t) { return ContentService.createTextOutput(t); }
```

When you've dealt with a problem, change its Status cell (e.g. "done"). To reach the student: the @username or Telegram
ID, or the TestDay email.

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

## Picture cards and formatting

`POST /api/admin/telegram/post` also takes `"card": {"label", "blocks"}`: the site draws the picture (mockexam/telegram_card.py,
Pillow and the site's own font) and posts the text as its caption. Block types: passage, question, options, wrong, right,
text, note; words in `[[double brackets]]` get the yellow highlighter. `"check": true` returns `card_url` to look at it first.
In every post the first line (the hook) is bold, `**bold**` and `__italic__` mark words, and lines starting with `> ` become
one quote block; the marks become Telegram entities, so Publish (copyMessage) keeps them.
