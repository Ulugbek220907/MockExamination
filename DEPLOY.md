# Going live: step-by-step

> **Current setup (already done):** Supabase project `MockExamination` has the schema (including the Listening and Speaking tables and the private `speaking` Storage bucket), the server secret hash and all tests. The Render service `ielts-mock-exam` has its environment variables set and deploys the `claude/loving-hamilton-ho09z6` branch automatically on every push. After merging that branch into `main`, switch the service back to `main` under **Render → ielts-mock-exam → Settings → Build & Deploy → Branch**.

The site runs with zero configuration, but for a public launch you want:

1. **Supabase**: stores content and every attempt permanently. Render's free disk is wiped on each deploy, so SQLite data would be lost.
2. **Anthropic API key** (optional but recommended): switches on the AI writing examiner.
3. **Render** (or any host that runs Python): serves the site.

Total time: about 30 minutes.

---

## 1. Supabase (database)

1. Create a free project at <https://supabase.com> (choose the region closest to your users).
2. In the dashboard open **SQL Editor → New query**, paste the whole of [`supabase/schema.sql`](supabase/schema.sql) and click **Run**.
   This creates the tables for tests, attempts, accounts, payments and examiner checks with Row Level Security **on**, plus the `app_*` database functions the server calls. The public key alone can read nothing; the server's requests carry the server secret, which the security policies check. Running the file again on an older database adds whatever is missing.
   **After updating the code, run it again.** The October 2026 update adds the `product_events` (funnel) and
   `feedback` tables; until they exist, events are skipped silently and the Feedback button says it could not save.
3. Create a server secret and store its hash:

   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(48))"   # → SUPABASE_APP_SECRET
   ```

   Then in the SQL Editor (paste your secret in place of the placeholder):

   ```sql
   insert into private.app_secrets (name, secret_hash)
   values ('server', encode(sha256(convert_to('YOUR-SECRET', 'UTF8')), 'hex'))
   on conflict (name) do update set secret_hash = excluded.secret_hash;
   ```

4. Open **Project Settings → API** and copy the **Project URL** (`SUPABASE_URL`) and the **publishable** key (`SUPABASE_KEY`). The publishable key is safe to expose. On its own it can read nothing, because every function also requires the server secret. You never need the `service_role` key.
5. **The tests need no upload.** They are the files in `content/` (and the recordings in `public/audio/`) that ship with each deploy, so a new test is live as soon as the deploy that adds it is. Supabase keeps only what changes while the site runs: accounts, results, payments and Speaking recordings.

   Until November 2026 the site kept a second copy of every test in Supabase and downloaded all of it (about 4.6 MB) every five minutes, and again after every deploy and every upload. That was most of the database traffic, it stalled visitors each time it reloaded, and the copy added nothing, so it is no longer read. The admin **Tests** tab now only shows how many tests the site has.

   If you ever want the old behaviour (tests edited in Supabase without a deploy), set `TESTS_SOURCE=supabase`. Then `python scripts/seed_supabase.py` (or **Account → Admin → Tests → Upload new and changed tests**) uploads the files, new tests are published when the server starts (`AUTO_PUBLISH_NEW_TESTS=0` turns that off), and the site reloads them every five minutes.

## 2. AI examiner for Writing and Speaking (OpenRouter)

The AI examiner marks Writing scripts and Speaking tests taken with the AI examiner. It reaches the model through [OpenRouter](https://openrouter.ai) (`mockexam/ai.py`), so the model can be changed without changing code.

1. Create an API key at <https://openrouter.ai/settings/keys> and add credit.
2. Set `OPENROUTER_API_KEY` on the server (Render → the service → **Environment**). Nothing else is needed.
3. Optional tuning:
   - `AI_MODEL` defaults to `google/gemini-3.8-flash`. Speaking needs a model that accepts audio input.
   - `AI_REASONING` is `low`, `medium` (default) or `high`: how long the model thinks before it rates.
   - Writing: `AI_PER_IP_PER_HOUR` (default 6) and `AI_DAILY_LIMIT` (default 300). Each script makes two calls (Task 1 and Task 2).
   - Speaking: `SPEAKING_AI_PER_DAY` (default 3 tests per candidate a day) and `SPEAKING_AI_DAILY_LIMIT` (default 150 a day for the whole site). One test makes one call per answer (12 when the examiner stops early, up to 21 for a strong candidate, with the audio) and one call to rate the whole test: roughly US$0.03–0.08 per test with Gemini 3.8 Flash. `SPEAKING_ADAPTIVE=0` switches the adaptive test off (every AI test is then the usual 17 or 18 questions).
   - Set a credit limit on the OpenRouter key as a hard safety net.

How marking works:
- **Writing** (`mockexam/writing.py`): each task is marked against a paraphrase of the public Writing band descriptors (May 2023) for Task 1 (Academic) or Task 2, with the limits examiners apply (no overview caps Task Achievement at 5, an unanswered part of the question caps Task Response at 5, and so on) and instructions for each Task 1 visual (line, bar, pie, table, process, map, two visuals) and each Task 2 question type (opinion, discussion, advantages/disadvantages, problem/solution, two-part). The model gives four whole bands; the site computes the task band and the overall band (Task 2 counts double).
- **Speaking** (`mockexam/speaking_ai.py`): the browser records each answer as 16 kHz WAV. The server measures every answer from the audio (speaking time, silent pauses, the longest pause, time to start), the model listens to each answer and transcribes it word for word with fillers, repetitions and pauses, and notes what it hears for each criterion, pronunciation included. A final call rates the whole test on the four criteria from all of that, as an examiner rates the average performance across the three parts.
- **The adaptive test** (`mockexam/speaking_adaptive.py`): the answers are listened to while the test is going on (in the background, as each one is uploaded), each gets a provisional band, and a weighted running band (longer answers count more, the Part 2 long turn most) decides how many questions follow. Part 1: 7 questions, 8 from band 5.5, 9 from band 7. Part 2: always. Part 3: 3 questions, and one more after each answer while the estimate is above band 5, up to 10. The final rating reuses these listenings. The plan is kept with the submission (a few bytes in `ai_review`, so no database change), the listenings stay in the server's memory while the test runs and are made again if the server restarted mid-test. Without `OPENROUTER_API_KEY` or with `SPEAKING_ADAPTIVE=0` nothing adapts and the test is the usual one.

Without a key, writing submissions still get automatic checks, statistics and model answers, the AI examiner button is hidden on Speaking tests, and the site says clearly that AI marking is off.

## 3. Render (hosting)

1. Push this repository to GitHub.
2. In <https://dashboard.render.com> click **New + → Blueprint** and choose the repository. Render reads [`render.yaml`](render.yaml).
3. When prompted, fill in `SUPABASE_URL`, `SUPABASE_KEY`, `SUPABASE_APP_SECRET`, `OPENROUTER_API_KEY` and `CONTACT_EMAIL`. `ADMIN_TOKEN` is generated for you; copy it from the Environment tab if you need the admin endpoints.
4. Click **Apply**. The health check is `/api/health`.
5. (Optional) **Settings → Custom Domains** to add your own domain. Render issues HTTPS automatically.

Free Render instances sleep after inactivity and take ~30 s to wake. Upgrade to a paid instance before promoting the site.

### Speed and the custom domain

The app answers in a few milliseconds. Test content is cached in memory and refreshed from Supabase in the background. CSS, JS and audio have content-hashed URLs that browsers cache for a year. Supabase calls reuse open connections. What is left is mostly hosting:

- **One domain, no redirects.** `testday.uz` currently redirects to `www.testday.uz`, which costs a second connection and round trip before the page starts loading. Use the primary domain in every link you share. To make the short `testday.uz` the primary instead, remove both domains under **Render → Settings → Custom Domains** and add `testday.uz` first (Render then redirects `www` to it). Update `SITE_URL` and the Supabase Auth **Site URL** / **Redirect URLs** to match.
- **`SITE_URL` must be the custom domain** (e.g. `https://www.testday.uz`), or sign-in links send people back to `onrender.com`.
- **Region.** The service runs in Oregon (US West). Visitors in Central Asia are about 250 ms away from it, and every API call pays that. Moving to Render's **Frankfurt** region, with Supabase also in Frankfurt (`eu-central-1`), cuts that to roughly 80–120 ms. Render cannot move a service, so create a new one in Frankfurt, copy the environment variables, then move the custom domain to it.
- **Supabase free plan.** It is fine for speed. It pauses after a week with no activity, so keep the site in use (or upgrade) once you launch.

## 4. Accounts, the plan, payments and examiners

Tests marked free (15 Reading tests and one of each other module) are open to everyone. Every other test (and its audio) needs the monthly plan, and students can pay per check for an examiner to mark their Writing. All of this is already built; these steps switch it on.

### 4.1 Sign-in (Supabase Auth)

> **Recommended: let the site send the codes itself.** Set `RESEND_API_KEY` and `EMAIL_FROM` on Render
> (for example `TestDay <noreply@testday.uz>`, on a domain verified in Resend). The server then makes the
> 6-digit codes and sends its own branded email with the logo, in English. Nothing below
> about Supabase email templates or redirect URLs is needed for email sign-in in that case; it only matters
> for Google sign-in, or if you run without Resend.

In the Supabase dashboard:

1. **Authentication → URL Configuration**: set *Site URL* to `https://ielts-mock-exam.onrender.com` and add `https://ielts-mock-exam.onrender.com/auth-callback.html` under *Redirect URLs*.
2. **Authentication → Emails → Templates**: in both **Magic Link** and **Confirm signup**, add the code so students can type it:

   ```html
   <h2>Your sign-in code</h2>
   <p>Enter this code on the website: <strong>{{ .Token }}</strong></p>
   <p>Or <a href="{{ .ConfirmationURL }}">click here to sign in</a>.</p>
   ```
3. **Authentication → Emails → SMTP Settings**: connect an email service. Supabase's built-in email only reaches your own team's addresses.
   [Resend](https://resend.com) (3,000 emails a month free) and [Brevo](https://www.brevo.com) (300 a day free) both work: create an account, verify your domain, copy the SMTP host, port, user and password into Supabase, and set the sender to something like `no-reply@your-domain`.
   Then raise **Rate Limits → emails per hour** to fit your traffic.
4. **Google sign-in through Supabase (the older way, optional).** Skip this if you use *Sign in with Google* below, which needs nothing in Supabase. If you have already switched on Supabase's Google provider and not set `GOOGLE_CLIENT_ID`, the "Continue with Google" button still works, through Supabase:
   - In [Google Cloud Console](https://console.cloud.google.com/apis/credentials), create an *OAuth client ID* of type *Web application*.
   - Add `https://xlsdbilvhxmhmmolooac.supabase.co/auth/v1/callback` as an *Authorized redirect URI*.
   - Paste the client ID and secret into **Supabase → Authentication → Sign In / Providers → Google** and enable it.

On Render, set `ADMIN_EMAILS` to your own email address. After you sign in with it you get the **Admin** page (`#/admin`).

> **Launch setting.** While `COMMERCE_ENABLED` is `0` (the code default), nothing below is visible: five tests per module are free, the others show "Coming soon…", and prices, the pass, refunds and examiner checks are hidden in the site and closed on the server. Everything in section 4 keeps working in the code; `render.yaml` now sets `COMMERCE_ENABLED=1`; set it to `0` there to go back to launch mode, and set the paid tests' `"access"` back to `"premium"` if you had set any to `"soon"`.
>
> The tests come from the site's own files, so the five-free-per-module setting takes effect with the deploy; there is nothing to upload.

### 4.1b Sign in with Google (one click)

Students who use Google can sign in, or sign up, with one click, without waiting for an email. The server checks Google's signed ID token itself, so nothing is needed in Supabase and there is no client secret. It takes about five minutes, once:

1. Open [Google Cloud Console](https://console.cloud.google.com/auth/overview) and choose or create a project (any name, for example `TestDay`).
2. Set up the consent screen (**Google Auth Platform**, or **APIs & Services → OAuth consent screen**): app name `TestDay`, your support email, *authorized domain* `testday.uz`, and your contact email. Audience / user type: **External**, then **Publish app** so that its status is *In production*. (In *Testing* only the test users you list can sign in.) The site asks only for the default `openid`, `email` and `profile`, which Google does not review.
3. **Clients → Create client**, type **Web application**, name `TestDay website`. Under **Authorized JavaScript origins** add `https://www.testday.uz` (and `https://testday.uz` if people use it, and the Render address `https://<your-service>.onrender.com`). **No redirect URI is needed.** Create it and copy the **Client ID** (it ends in `.apps.googleusercontent.com`).
4. On Render, open the **website** service (`testday`, not `testday-social`) → **Environment** → add `GOOGLE_CLIENT_ID` with that Client ID → **Save**. The service redeploys.
5. Open the site and press **Sign in**: *Continue with Google* is now Google's own button. `/api/config` shows `auth.googleClientId` when it is on. To switch it off, empty the setting.

What to know:

- **Accounts.** An account is its email address, as with the emailed codes, so someone who signed up by code and later uses Google (same address) gets the same account, with the same results.
- **Who can sign in with one click.** Gmail addresses and Google Workspace accounts (a school or company address on Google). A Google account that was made with someone else's address (for example Yahoo or Mail.ru) is asked to confirm it with the emailed code instead: Google itself says it cannot vouch for those, because the address may belong to somebody else by now. That is also why nobody can get to the admin panel with a look-alike Google account.
- **What the server checks** on every sign-in: Google's signature on the token, that the token was made for this site's client ID, that it is from Google, that it has not expired, and that the email is verified. Google's public keys are fetched when needed and kept in memory for as long as Google says.
- **Security headers.** Only when `GOOGLE_CLIENT_ID` is set, the content security policy also allows Google's sign-in script, frame and requests (exactly the addresses Google documents), and the opener policy becomes `same-origin-allow-popups` so that Google's popup can answer the page. Without the setting nothing changes.
- **Page speed.** Google's script loads only when someone points at *Sign in* or opens the sign-in window; it is not on any other page load.
- **When it does not work.** If Google's script cannot load (blocked, offline) the window says so and the email form below it still works. Google may also refuse to sign in inside some apps' built-in browsers (for example when a link is opened inside Telegram or Instagram); the email code works there.
- **Another domain later:** add the new address under *Authorized JavaScript origins*; no other change.

### 4.2 Prices

Change prices with environment variables (in so'm): the pass prices (so'm and dollars) are in `PLAN_PRICES` in `mockexam/billing.py` (the old `PLAN_PRICE` variable is no longer read), `WRITING_CHECK_PRICE` (10000), `SPEAKING_CHECK_PRICE` (20000). `PLAN_FIRST_BONUS_DAYS` (30) is the free extra month on a student's first payment.

### 4.3 Payments

The site offers every payment method that is configured:

- **Card in US dollars (Dodo Payments)**: see docs/PAYMENTS_CHECKLIST.md, section 7. Passes are subscriptions that renew until the student cancels.
- **Payme**:
  - Sign a merchant agreement at <https://business.payme.uz> and create a cash desk (*kassa*).
  - In the cash desk settings, set the endpoint to `https://ielts-mock-exam.onrender.com/api/pay/payme` and the account field to `order_id`.
  - Put the cash desk ID in `PAYME_MERCHANT_ID` and the key in `PAYME_KEY`. For testing, use the test key with `PAYME_TEST=1`, and run Payme's sandbox tests before going live.
  - If Payme asks for fiscal receipt details, add your MXIK code in `PAYME_IKPU` and the package code in `PAYME_PACKAGE_CODE`.
- **Click** (Uzcard and Humo, in so'm; one payment per pass, no renewal): see docs/PAYMENTS_CHECKLIST.md, section 8.
  - Click gives you a cabinet login (merchant.click.uz) and the keys of your service.
  - In the cabinet set the *Prepare URL* to `https://www.testday.uz/api/pay/click/prepare` and the *Complete URL* to `https://www.testday.uz/api/pay/click/complete` (with **www**), then ask Click to activate the service and to whitelist the server.
  - Put the service ID, merchant ID and secret key in `CLICK_SERVICE_ID`, `CLICK_MERCHANT_ID` and `CLICK_SECRET_KEY`, and the merchant user ID in `CLICK_MERCHANT_USER_ID` (it lets the admin page return money through Click).

Payments are idempotent: a repeated callback never grants the plan or a check twice. A Payme cancellation of a paid order refunds it automatically (it removes the plan time or cancels a check that has not started). Admins can also refund from the Admin page: for Dodo and Click the money goes back through the provider (Click needs `CLICK_MERCHANT_USER_ID`).

### 4.4 Examiners

1. The examiner signs in to the site once (so their account exists).
2. You open **Admin → Examiners**, enter their email, name and headline, and tick *Approve now*.
3. The examiner opens **Examiner** in the menu, completes their profile, and marks checks from their queue.

Students choose an examiner on the results page of any Writing or Speaking test. Examiners choose what they mark (*I mark Writing* / *I mark Speaking*) on their profile. For a Speaking check the examiner plays the candidate's recordings next to the marking form. After a check is marked the student can rate the examiner once, and ratings are shown to other students. Pay your examiners outside the site; Admin → All orders lists every paid check and who marked it.

### 4.5 Speaking recordings

- Answers are recorded in the browser (Opus, about 32 kbit/s) and uploaded one by one while the test goes on. A full test is about 2 MB.
- They are stored in the private Supabase Storage bucket `speaking` (created by `supabase/schema.sql`). Like the tables, only requests with the server secret can read or write it. The free Supabase plan includes 1 GB of file storage, which holds roughly 400 full tests at a time.
- Recordings are deleted automatically `SPEAKING_KEEP_HOURS` (default 24) hours after the test; the results and transcripts stay. A test the AI examiner could not mark keeps its recordings until it is marked, `SPEAKING_KEEP_DAYS` (default 30) days at most, and nothing is deleted while a human examiner is marking it. Unfinished tests are removed after 24 hours.
- Limits against abuse: `SPEAKING_TESTS_PER_DAY` (default 8) tests per student per day, and `SPEAKING_UPLOAD_MB_PER_DAY` (default 80) MB of audio per student per day. Each answer is at most 4 MB.
- Browsers only allow the microphone on `https://` sites (and `localhost`). Render provides HTTPS automatically.

### 4.6 Notifications (recommended)

Without these the site works, but you only see new payments and checks when you open the site. The menu shows a red counter
on **Admin** (payments to confirm) and **Examiner** (checks to mark) either way.

- **Emails** (students, examiners, and the addresses in `ADMIN_EMAILS`):
  - Create a free account at <https://resend.com>, add and verify your domain, and create an API key.
  - Set `RESEND_API_KEY` and `EMAIL_FROM` (for example `TestDay <noreply@testday.uz>`).
  - You can use the same Resend account as the SMTP sender for the sign-in codes (section 4.1).
  - Students get "payment received" and "your check is ready". Examiners get "new check for you". Admins get "new payment".
- **Telegram** (instant messages to you):
  1. Talk to **@BotFather** in Telegram, send `/newbot`, and copy the token into `TELEGRAM_BOT_TOKEN`.
  2. Send any message to your new bot.
  3. Open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy the `chat` → `id` number into `TELEGRAM_ADMIN_CHAT_ID`.
  4. You get a message for every Payme, Click or Dodo payment and every new check.

## 5. Before you announce the site

- [x] Deleted the withdrawn Cambridge files (`data/tests.json`, `data/attempts.db`, `scripts/build_tests_data.py`).
- [ ] Set `SITE_NAME=TestDay` on every Render service (the code defaults to TestDay, but an existing service that still has `SITE_NAME=MockExam` will show that name). Avoid putting "IELTS" in the domain name or logo, because the IELTS partners protect the trademark. Descriptive use in text ("IELTS-style practice") with the disclaimer is what the site does now.
- [ ] Set `CONTACT_EMAIL` so users can ask for their data to be deleted (shown on the About & legal page).
- [ ] Set `SOCIAL_TELEGRAM`, `SOCIAL_INSTAGRAM`, `SOCIAL_YOUTUBE` and `SOCIAL_TIKTOK` to your full https:// profile addresses. Each one appears in the footer only when it is set.
- [ ] If you target users in the EU/UK, get a proper privacy policy and cookie review. The site uses one sign-in cookie and no trackers, plus local storage for autosave and preferences (with Google sign-in switched on, Google's own button is also loaded from Google, but only once someone opens the sign-in window). Speaking recordings are personal data (a voice): the About page explains who can hear them and when they are deleted.
- [ ] Run `python scripts/test_app.py` and take one test of each module on the live URL (Speaking on a phone too).
- [ ] If you set up *Sign in with Google* (4.1b): on the live address, sign in once with a Gmail account (one click, no code) and once with a Google account made with a non-Google address such as Yahoo (it should ask for the emailed code instead).
- [ ] Sign in with your admin email, buy a pass once (a Dodo test card in test mode), then order and mark a Writing check and a Speaking check with a test examiner account.

## Admin endpoints

```bash
curl -H "Authorization: Bearer $ADMIN_TOKEN" https://your-site/api/admin/stats
curl -X POST -H "Authorization: Bearer $ADMIN_TOKEN" https://your-site/api/admin/refresh
```

Browse attempts and essays in Supabase under **Table Editor**.
