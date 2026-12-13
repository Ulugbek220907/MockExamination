# Prompt for Claude Cowork: connect Instagram (and the Telegram channel) to TestDay's daily report

**How to use it.**
1. In Chrome, **sign in yourself** (Cowork never types passwords) to:
   - <https://developers.facebook.com> with your Facebook account (the one linked to @testdayuz);
   - <https://www.instagram.com> as **@testdayuz**;
   - <https://claude.ai> (your account, for the last step);
   - <https://web.telegram.org> (only for Job B).
2. Open Claude Cowork, let it use that browser, and paste **everything below the line in one go**, down to the last line
   ("MY ANSWERS TO STEP 0").

What you get: an Instagram token that lets the daily and weekly reports read @testdayuz's followers, reels and their
views, reach, watch time, saves, shares and comments (read only: nothing is ever posted with it). It is saved straight
into Claude's environment as a network secret, never shown in a chat. Optional Job B makes @testdayuzbot an admin of the
Telegram channel, so it can post there and answer comments.

---

You are helping me connect my Instagram professional account **@testdayuz** to the reports that Claude makes for my
IELTS practice website **TestDay** (https://www.testday.uz). Work in my browser, in my own accounts, step by step. Be
careful and slow rather than fast.

## What I need

| Job | What | Where it goes |
|---|---|---|
| **A** (needed) | A Meta app that uses **Instagram API with Instagram Login**, and an **access token** for @testdayuz with the permissions `instagram_business_basic`, `instagram_business_manage_insights` and `instagram_business_manage_comments`. | Claude, cloud environment **Ielt** → **Network secrets**: host `graph.instagram.com`, header `Authorization`, type **Bearer**. |
| **B** (only if I say yes) | Make the bot **@testdayuzbot** an admin of my Telegram channel **@testdayuz** (Post messages) and of the channel's discussion group. | Telegram (web.telegram.org). |

## Rules you must follow

0. **Missing text.** If any part of these instructions seems to be missing (for example they begin in the middle of a
   step), stop and ask me to paste them again from the top. Do not guess.
1. **Passwords and verification.** Never type or ask for my passwords. If Facebook, Instagram, Claude or Telegram asks
   me to sign in, for a 2-step code, a captcha, a phone or ID check, stop and tell me, and wait until I say it is done.
2. **The token is a secret.** Never write it in your messages, in a file, in notes or in a summary, and never paste it
   into any chat (including a Claude chat). Do not repeat it even if you can see it on screen. Move it from Meta to the
   Claude secret form with copy and paste only. If you cannot paste it there yourself, stop and tell me exactly where
   to click, and I will paste it.
3. **Read only, no money.** Do not post, comment, like or follow anything on Instagram or Facebook. Do not add payment
   methods, do not run ads, do not create a Facebook Page or a business portfolio unless a step below says so and I
   say "go". Do not submit the app for **App Review** and do not switch it to **Live** mode: Development mode is enough
   for my own account.
4. **Stay in scope.** Do not change other apps, other Instagram or Facebook settings, other Claude environments or
   other secrets. Do not delete anything.
5. **If the screen does not match this prompt** (Meta renames things often), find the equivalent. If you are not sure,
   stop and ask me instead of guessing.

## Step 0: my answers are at the very end ("MY ANSWERS TO STEP 0"). Ask me only about what is still unclear

1. Is @testdayuz a **Professional** account (Business or Creator)? (Instagram app → Settings → Account type and tools.)
2. Do I want **Job B** (Telegram)?

## Job A: the Instagram token

1. Open https://developers.facebook.com/apps . If Meta asks me to register as a developer, stop and tell me; I will do it.
2. **Create app**:
   - App name: **TestDay monitor**. Contact email: the one Meta fills in.
   - Use case: **Manage messaging & content on Instagram** (it may be listed under "Other" or "Content management").
   - If asked for an app type, choose **Business**. If asked to connect a business portfolio, choose **I don't want to
     connect a business portfolio yet** (or skip).
   - **Create app**. If Meta asks for my password again, stop and tell me.
3. In the app's dashboard open **Use cases** → the Instagram use case → **Customize** (or **API setup with Instagram
   login**).
4. **Permissions**: make sure these three are added (press **Add** next to any that is missing):
   `instagram_business_basic`, `instagram_business_manage_insights`, `instagram_business_manage_comments`.
   Leave messaging and content publishing permissions off if the page lets you; if they are on by default and cannot be
   removed, leave them and tell me.
5. **Generate access tokens** (step 1 of "API setup with Instagram business login") → **Add account** → a pop-up asks to
   log in to Instagram: if it shows @testdayuz already signed in, continue; if it asks for a password, stop and tell me.
   On the permissions screen, allow everything it lists for TestDay monitor.
   - If it refuses with "the app is in development mode" or "insufficient developer role": open **App roles** →
     **Roles** → **Add people** → **Instagram Tester** → `testdayuz` → Submit. Then open
     https://www.instagram.com/accounts/manage_access/ → **Tester invites** → **Accept**, and repeat this step.
6. Back on the token section, @testdayuz is listed. Press **Generate token** next to it. Tick "I understand" if asked.
   Press the **copy** button. (The token is a long text that usually starts with `IG`.) Rule 2 applies from now on.
7. Open https://claude.ai/code in a new tab. Open the environment menu and the settings of the cloud environment named
   **Ielt** (the same place that already has a secret for `www.testday.uz/api/admin/`). Find **Network secrets** →
   **Add secret**:
   - Name: `Instagram graph API`
   - Host: `graph.instagram.com`
   - Header: `Authorization`
   - Type / prefix: **Bearer**
   - Value: paste the token **only**. Do not type the word "Bearer" into the value.
   - Save. If there is a "See resolved curl example", check that it shows `Authorization: Bearer IG…` once (not
     "Bearer Bearer"), without reading the token out.
8. Note today's date: the token lasts **60 days**. Tell me the date that is 50 days from today.

## Job B (only if I said yes): the Telegram channel

1. Open https://web.telegram.org and the channel **TestDay** (@testdayuz). Open the channel info → **Edit** (pencil).
2. **Administrators** → **Add administrator** → search `testdayuzbot` → choose **@testdayuzbot** (the bot named TestDay).
   Keep **Post messages** on. Turn off everything else that can be turned off (edit others' messages, delete messages,
   invite users, manage live streams, add admins). Save.
3. Back in Edit: **Discussion**. If a group is already linked, note its name. If not, ask me for "go", then
   **Create a new group** named `TestDay chat` (public comments need it) and link it.
4. Open that group → info → **Edit** → **Administrators** → **Add administrator** → `testdayuzbot` → turn off every
   right that can be turned off (it only needs to read and reply to comments) → Save.
5. Do not post anything in the channel or the group.

## When you finish, report like this (no secrets)

- Job A: the app name and App ID, which permissions are on, that @testdayuz is listed under the token section, and
  the words "token stored as the Claude network secret for graph.instagram.com, not displayed" (never the token
  itself), plus the date 50 days from today.
- Job B (if done): that @testdayuzbot is an admin of the channel with Post messages, the discussion group's name, and
  that the bot is an admin there.
- Anything that looked odd, any warning Meta or Telegram showed, and anything you skipped.

## If something goes wrong

- "Insufficient developer role" or the account doesn't appear: do the Instagram Tester part of Job A step 5.
- The token section says the account must be a professional account: stop and tell me (Step 0, question 1).
- Meta shows "Business verification required" or asks for App Review: you went too far. Go back; none of that is
  needed for my own account in Development mode.
- No "Network secrets" in the Claude environment settings: stop and tell me what you see; I will do that step.

## MY ANSWERS TO STEP 0

1. Yes, @testdayuz is a professional account.
2. Job B (Telegram): **YES**, do it too.
