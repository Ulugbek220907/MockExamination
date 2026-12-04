# Ideas for later (not now)

Ideas the owner wants kept, with what was found out about them. When asked "what's left?", suggest these. Newest first.

## @testdayuzbot: what the student bot could become (discussed 4 December 2026, not decided)

Telegram is where Uzbek students are; widgets are blocked for ordinary bots, but these work today:
1. **Daily IELTS question as a Telegram quiz poll** (native quiz with the right answer and an explanation, from the
   real Reading/Listening questions). No AI cost, builds a daily habit and streaks, and quiz polls work in **group
   chats**: students add the bot to their class group and every quiz advertises TestDay. Best growth idea.
2. **TestDay as a Telegram Mini App**: the whole site inside Telegram behind an "open tests" button, with Telegram
   sign-in. Mini Apps are allowed for all bots. Almost no new content.
3. **A Telegram-only plan, "Speaking in Telegram"**: a daily Part 2 cue card answered with a **voice message**, AI
   feedback, a weekly limit, cheaper than the Speaking pass (e.g. 29 000–39 000 so'm). Risk: it can take buyers from
   the Speaking pass. Research first: whether Payme / Click take payment inside Telegram (Telegram Payments) in
   Uzbekistan.
Suggested order: 1, then 2; 3 only after Speaking passes sell.

## TestDay as an app inside ChatGPT and Claude (MCP) — after Payme is live and the first sales come in

Students already ask ChatGPT and Claude "how do I prepare for IELTS"; an app there puts TestDay inside that
conversation. Both directories take submissions (checked 29 November 2026):

- **What it needs:** a public HTTPS MCP endpoint on the site (e.g. `/mcp`), the privacy policy and a support contact
  (both exist), an icon, screenshots, and a test account for the reviewers. OpenAI needs a verified developer account
  (it sets the developer name shown); Claude needs a paid Claude plan to submit (claude.ai/directory/manage).
- **Claude's rules:** every tool has a title and a read-only/destructive annotation; no tool mixes reading and changing
  things; OAuth only for tools that act on a user's account; tool descriptions must not tell the model how to behave.
- **First version (no sign-in):** the band calculator, "give me a sample IELTS question" (Reading / Listening /
  Writing prompt / Speaking cue card from the free tests), and "start a free mock" (a link). **Later:** sign in with
  the TestDay account to see your own results and progress.
- **Effort:** medium (the tools reuse `scoring.py` and the free tests; OAuth is the larger part).

## Selling to learning centres and schools (B2B)

Centres could give their students TestDay mocks (one account per centre, many students, a teacher view of results).
Not researched yet.

## Uzbekistan's personal-data law

The law requires personal data of citizens of Uzbekistan to be stored on servers in Uzbekistan (TikTok has been
blocked since 2021 under it). TestDay keeps accounts in Supabase, abroad. Enforcement has targeted large platforms;
ask a lawyer before growing large. If it's ever needed: keep the tests and site where they are and move only the
personal data (accounts, results, recordings) to a server in a Tashkent data centre — not a home server (power cuts,
no fixed address, no backups) and not a microcontroller (an ESP32 has about 0.5 MB of memory and cannot run a
database). The site is on Render in the US (Oregon); every database call to Tashkent would add ~0.2 s, so the app would
move too, or keep a local copy.

## Microsoft Clarity (session recordings, heatmaps)

Free. Worth it once there's traffic to watch. Needs: a line in the Privacy page, and Clarity's domains in the
Content-Security-Policy (`mockexam/web.py`).

## Comment-to-DM automation (ManyChat)

The free plan stops after 25 contacts a month; Essential is about $14 a month. Turn it on when a Reel's comments
regularly pass 25. Until then the Reels point to the Telegram bot @testdayuzbot.

## Search Console "buying words" filter

When Search Console has 2–4 weeks of data: Performance → Search results → filter Query → Regex:
`(?i)(narx|narxi|bepul|sotib|onlayn|online|mock|test|imtihon|tayyorlov|kurs|цена|стоимость|бесплатно|купить|пробный|онлайн|курсы|price|free|practice|calculator|band)`
then put the winning phrases first in the titles, URLs and H1s of the matching guide pages (`mockexam/seo.py`).
