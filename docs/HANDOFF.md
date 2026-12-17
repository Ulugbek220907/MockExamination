# TestDay: how things are connected (for a new Claude chat)

Read this first in a new chat. It lists what exists, where it lives, and the rules the owner set. No secrets are
written here: they live only on Render and in the Claude environment's network secrets.

## The site
- www.testday.uz, IELTS practice for students in Uzbekistan. Repo: this one. Tornado `server.py`, code in
  `mockexam/`, front end in `public/js` and `public/css`, tests in `scripts/test_app.py`
  (`python3 -m pytest -q scripts/test_app.py`).
- Render services: **`testday`** (the website, deployed from `main`) and **`testday-social`** (the auto-poster,
  `social-poster/`). Do not confuse them: `ADMIN_TOKEN` belongs to `testday`.
- Admin page opens on **Growth** (`/api/admin/growth`, `mockexam/growth.py`): what works (plain notes), the site's
  funnel per day and by source, papers and tests started most, Instagram (server-side with `INSTAGRAM_TOKEN` on
  Render, `mockexam/instagram.py`), Telegram subscribers and comments. Parts are kept 2/5/10 minutes and refreshed in
  the background; `?refresh=1` reads everything again. Admin tabs draw from data kept in the browser and refresh
  behind it, so switching tabs is instant.
- Visit sources: each visit records where it came from (`?utm_source=`/`?src=` in the link, the Instagram/Facebook/
  Telegram in-app browser, or the referring site). Links we share should say where they are from:
  `https://testday.uz/?src=tg` in Telegram posts, `https://testday.uz/?src=ig` in the Instagram bio.
- Admin API (GET, `Authorization: Bearer <ADMIN_TOKEN>`): `/api/admin/growth`, `/api/admin/stats` (funnel 7/30 days, revenue),
  `/api/admin/orders?status=awaiting_confirmation`, `/api/admin/feedback`, `/api/admin/ai-usage`,
  `/api/admin/telegram/comments?hours=24`, `/api/admin/telegram/post` (GET: can the bot post; POST: post).

## Telegram (docs/TELEGRAM.md)
- @testdayuzbot runs the channel **@testdayuz** (main) and may also post to **@testdayofficial** (test channel). It
  answers comments under @testdayuz posts with the support AI; money/account problems go to the owner.
- @testdaysupportbot: the support agent for students.
- Account page "Connect Telegram" works but is hidden behind "Coming soon" until `TELEGRAM_CONNECT=on` on Render.
- Post style the owner wants: plain text with a link in the text, **no buttons**. Use `https://testday.uz/?src=tg`
  so the Growth page counts the visits from Telegram.
- Every post goes to **@testdayofficial** first; the owner gets it from @testdaysupportbot with **Publish** / **Skip**
  buttons, and only Publish puts it into @testdayuz. Never post straight to @testdayuz (the server refuses it).

## Instagram @testdayuz
- Graph API through Facebook Login: `https://graph.facebook.com/v21.0/17841410163335240` (the Instagram business
  account id), `/media`, `/<media-id>/insights` (views, reach, saved, shares, ig_reels_avg_watch_time in ms).
- The token is an `EAA…` system-user token (does not expire) saved as a Claude network secret for
  `graph.facebook.com`, and as `INSTAGRAM_TOKEN` on Render service `testday` (for Admin → Growth). Permissions
  include instagram_manage_insights. No Facebook Page is linked. Account totals that work:
  `/insights?metric=reach,views,profile_views,website_clicks,accounts_engaged&period=day&metric_type=total_value&since=&until=`
  and `metric=follower_count&period=day` (new followers per day, last 30 days).
- Best reel so far: Listening map labelling (12 Dec 2026): 12,497 views, 9,945 reach, 271 saves.
- **Daily reel (from 16 Dec 2026):** the site itself posts one reel a day to @testdayuz from 19:00 Tashkent
  (`mockexam/instagram_reels.py`, every 10 minutes from `server.py`). The reels are `public/reels/*.mp4`
  (served at `https://www.testday.uz/reels/…`, the 30-second remakes), in the order and with the captions of
  `mockexam/instagram_reels.json`. The owner's rule for what goes in: a problem that costs a student a band or
  real money and that they cannot fix with a quick search (no band calculator, word counts, one-word answers). Nothing is stored: a reel counts as posted when a post on the account starts with
  its caption's first line, and a Tashkent day that already has one gets no other. Render settings:
  `INSTAGRAM_REELS=off` stops it, `INSTAGRAM_REELS_TIME=HH:MM` moves the start (a three-hour window). The owner gets
  a line from @testdaysupportbot after each post; three failures in a day are logged as an error (Telegram alert).
  Status: `GET /api/admin/instagram/reels` (the list, what is posted, the next time, `canPublish`). Posting needs
  instagram_content_publish on `INSTAGRAM_TOKEN`. To add reels: put the mp4 (H.264, AAC 48 kHz, faststart) in
  `public/reels/` and append it to the JSON; when the list is used up, posting simply stops. Instagram is given
  the file's address with its content hash (`?v=…`), and the site sends `Cache-Control: no-store` on 404s: a 404
  seen while a deploy was going out used to stay in Cloudflare for hours and fail the post (error 2207076).

## Claude environment "Ielt" (cloud)
- Network secrets (Bearer, header Authorization): `www.testday.uz` path `/api/admin/` (= Render `ADMIN_TOKEN`),
  and `graph.facebook.com` (Instagram). A secret reaches only sessions started after it was saved.

## Scheduled tasks (fresh session each run, push notification)
- **TestDay daily report**: 08:41 Tashkent. Website, orders, feedback, Telegram (posts, comments), Instagram.
- **TestDay weekly analysis**: Sundays 09:36 Tashkent. Each reel's skip rate, watch time, length, saves, shares and
  hook; the week's Telegram posts and their views; competitors' best posts; what to make next under the hook rules.
- Both are read only.
- **Daily Telegram post**: 17:42 Tashkent. Writes one Uzbek post (a quiz or a one-problem tip) and posts it to
  @testdayofficial; the owner can Publish or Skip, and untouched it goes to @testdayuz by itself at about 19:42.

## Rules the owner set
- Never paste, print or commit secrets. The owner enters keys on Render or in the environment settings.
- Claude may merge its own PRs into `main` after tests pass (the owner said so). Work on the session's branch.
- Don't open extra Claude chats for checks. Don't scrape Instagram; use the official API.
- Reels: educational, Uzbek voiceover, real TestDay screens; the owner approves before anything is published.
- Reels are 30–40 seconds. The hook names ONE problem, in Uzbek, as a question ("Listeningda xarita savolida adashib
  qolasizmi?"): big text on the first frame, the voice from 0 s, no English speech, one fix. The owner's AI skit
  videos are not to be used. (Our 60-second reels lost 50–66% of viewers in the first 3 seconds.)
