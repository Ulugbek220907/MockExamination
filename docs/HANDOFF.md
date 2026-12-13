# TestDay: how things are connected (for a new Claude chat)

Read this first in a new chat. It lists what exists, where it lives, and the rules the owner set. No secrets are
written here: they live only on Render and in the Claude environment's network secrets.

## The site
- www.testday.uz, IELTS practice for students in Uzbekistan. Repo: this one. Tornado `server.py`, code in
  `mockexam/`, front end in `public/js` and `public/css`, tests in `scripts/test_app.py`
  (`python3 -m pytest -q scripts/test_app.py`).
- Render services: **`testday`** (the website, deployed from `main`) and **`testday-social`** (the auto-poster,
  `social-poster/`). Do not confuse them: `ADMIN_TOKEN` belongs to `testday`.
- Admin API (GET, `Authorization: Bearer <ADMIN_TOKEN>`): `/api/admin/stats` (funnel 7/30 days, revenue),
  `/api/admin/orders?status=awaiting_confirmation`, `/api/admin/feedback`, `/api/admin/ai-usage`,
  `/api/admin/telegram/comments?hours=24`, `/api/admin/telegram/post` (GET: can the bot post; POST: post).

## Telegram (docs/TELEGRAM.md)
- @testdayuzbot runs the channel **@testdayuz** (main) and may also post to **@testdayofficial** (test channel). It
  answers comments under @testdayuz posts with the support AI; money/account problems go to the owner.
- @testdaysupportbot: the support agent for students.
- Account page "Connect Telegram" works but is hidden behind "Coming soon" until `TELEGRAM_CONNECT=on` on Render.
- Post style the owner wants: plain text with a link in the text, **no buttons**.

## Instagram @testdayuz
- Graph API through Facebook Login: `https://graph.facebook.com/v21.0/17841410163335240` (the Instagram business
  account id), `/media`, `/<media-id>/insights` (views, reach, saved, shares, ig_reels_avg_watch_time in ms).
- The token is an `EAA…` system-user token (does not expire) saved as a Claude network secret for
  `graph.facebook.com`. Permissions include instagram_manage_insights. No Facebook Page is linked.
- Best reel so far: Listening map labelling (12 Dec 2026): 12,497 views, 9,945 reach, 271 saves.

## Claude environment "Ielt" (cloud)
- Network secrets (Bearer, header Authorization): `www.testday.uz` path `/api/admin/` (= Render `ADMIN_TOKEN`),
  and `graph.facebook.com` (Instagram). A secret reaches only sessions started after it was saved.

## Scheduled tasks (fresh session each run, push notification)
- **TestDay daily report**: 08:41 Tashkent. Website, orders, feedback, Telegram (posts, comments), Instagram.
- **TestDay weekly reel review**: Sundays 09:36 Tashkent. Ranks reels, recommends the next 2 reels and a post.
- Both are read only.

## Rules the owner set
- Never paste, print or commit secrets. The owner enters keys on Render or in the environment settings.
- Claude may merge its own PRs into `main` after tests pass (the owner said so). Work on the session's branch.
- Don't open extra Claude chats for checks. Don't scrape Instagram; use the official API.
- Reels: educational, Uzbek voiceover, real TestDay screens; the owner approves before anything is published.
