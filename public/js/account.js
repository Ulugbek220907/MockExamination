/**
 * Accounts, the monthly plan, payments and examiner checks.
 *
 * Account.refreshMe()     – load the signed-in user (GET /api/me) and update the header
 * Account.login()         – sign-in window (email code or Google); resolves true when signed in
 * Account.paywall(test)   – explain a locked test and offer the plan
 * Account.buy(kind, ...)  – create an order and pay (Payme, Click or a card through Dodo)
 * Pages: pricing, account, examiners, check, examiner dashboard, admin.
 *
 * Student-facing text goes through t() (see i18n.js); the examiner and admin
 * tools stay in English.
 */
(function () {
  "use strict";

  const esc = (v) => U.escapeHtml(v);
  const state = { me: { user: null }, billing: null, config: {} };
  const siteName = () => state.config.siteName || "TestDay";

  const money = (n) => U.money(n);
  /** US cents as dollars. */
  const usd = (cents) => `$${(Number(cents || 0) / 100).toFixed(2)}`;
  /** An order's amount in its own money (card orders are kept in US cents). */
  const orderMoney = (o) => (o.currency === "USD" ? usd(o.amount) : money(o.amount));
  const PASSES = [
    ["full", "All-in-one pass", "All four papers: Listening, Reading, Writing and Speaking"],
    ["speaking", "Speaking pass", "All Speaking tests with the AI examiner"],
    ["writing", "Writing pass", "All Writing tests with AI marking"],
    ["lr", "Listening and Reading pass", "All Listening and Reading tests"],
  ];
  const PASS_NAMES = Object.fromEntries(PASSES.map(([k, n]) => [k, n]));
  const PASS_SHORT = { full: "All-in-one", speaking: "Speaking", writing: "Writing", lr: "Listening and Reading" };
  const MODULE_NAMES = { listening: "Listening", reading: "Reading", writing: "Writing", speaking: "Speaking" };
  const planPrice = (b, scope, months) => ((b.plans || {})[scope] || {})[String(months)];
  /**
   * How a pass can be paid: by card in US dollars (Dodo: it renews until the student cancels) and/or with a local method
   * in so'm (Click, Payme: one payment, no renewal). `localOnly` means only so'm payments are switched on.
   */
  const payInfo = (b) => {
    const providers = (b && b.providers) || [];
    const cards = providers.includes("dodo") && ((b && b.cardPasses) || []).length > 0;
    const local = providers.filter((p) => p === "click" || p === "payme").map((p) => (p === "click" ? "Click" : "Payme"));
    return { cards, local, localOnly: !cards && local.length > 0, names: local.join(" or ") };
  };
  /** The pass the student holds that opens `scope` (the same pass, or the All-in-one pass), or null. */
  const ownedPass = (scope) => {
    const plan = state.me && state.me.plan;
    const passes = (plan && plan.active && plan.passes) || [];
    return passes.find((p) => p.scope === scope) || passes.find((p) => p.scope === "full") || null;
  };
  /** A pass price in the money people pay in: US dollars, or so'm when only local methods are on. */
  const priceOf = (b, p) => (payInfo(b).localOnly ? money(p.uzs) : usd(p.usd));
  /** One line on whether a pass renews, true for the ways of paying that are on. */
  const renewalLine = (b) => {
    const info = payInfo(b);
    if (info.localOnly) return t("One payment for a month; buy again when it ends");
    if (info.cards && info.local.length) return t("By card it renews until you cancel; with {methods} it is one payment", { methods: info.names });
    return t("Renews every month until you cancel; cancel any time in your account");
  };
  const monthsText = (m) => (m === 1 ? "monthly" : `${m} months`);
  const longDate = (iso) => {
    const d = new Date(iso);
    if (isNaN(d)) return "";
    try {
      return d.toLocaleDateString(U.LOCALE, { day: "numeric", month: "long", year: "numeric" });
    } catch (e) {
      return d.toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" });
    }
  };
  const initials = (name) => String(name || "?").trim().split(/\s+/).slice(0, 2).map((w) => w[0]).join("").toUpperCase();
  const STAR = `<svg viewBox="0 0 20 20" aria-hidden="true"><path fill="currentColor" d="M10 1.6l2.6 5.3 5.8.8-4.2 4.1 1 5.8L10 14.9l-5.2 2.7 1-5.8L1.6 7.7l5.8-.8z"/></svg>`;
  const stars = (value) => {
    const v = Math.round(Number(value) || 0);
    return `<span class="stars" role="img" aria-label="${esc(t("{n} out of 5 stars", { n: v }))}">${
      [1, 2, 3, 4, 5].map((i) => `<span class="${i <= v ? "" : "off"}">${STAR}</span>`).join("")}</span>`;
  };
  const STATUS = {
    waiting: ["Waiting for the examiner", "badge-waiting"],
    in_progress: ["Being marked", "badge-progress-check"],
    completed: ["Marked", "badge-done"],
    cancelled: ["Cancelled", "badge-cancelled"],
    pending: ["Not paid", "badge-cancelled"],
    awaiting_confirmation: ["Payment being checked", "badge-waiting"],
    paid: ["Paid", "badge-done"],
    refunded: ["Refunded", "badge-cancelled"],
  };
  const statusBadge = (s) => `<span class="status-badge ${(STATUS[s] || ["", ""])[1]}">${esc(t((STATUS[s] || [s])[0]))}</span>`;
  const loading = () => `<section class="page page-loading" aria-busy="true">
      <div class="skeleton" style="height:44px;width:min(420px,80%)"></div>
      <div class="skeleton" style="height:20px;width:min(640px,95%)"></div>
      <div class="skeleton" style="height:180px;margin-top:12px"></div></section>`;

  function user() {
    return state.me && state.me.user;
  }
  function planActive() {
    return Boolean(state.me && state.me.plan && state.me.plan.active);
  }
  /** True if a pass the student has now opens this paper (an older plan with no list opens every paper). */
  function hasModule(module) {
    const plan = state.me && state.me.plan;
    if (!plan || !plan.active) return false;
    return !plan.modules || !module || plan.modules.includes(module);
  }
  function role() {
    return (user() && user().role) || "guest";
  }
  /** The student's goal: {targetBand, examDate}; both may be null. */
  function goal() {
    return (user() && user().goal) || { targetBand: null, examDate: null };
  }
  /** Whole days until a YYYY-MM-DD date (0 = today), counted in the student's own time zone. */
  function daysUntil(day) {
    if (!day) return null;
    const [y, m, d] = day.split("-").map(Number);
    const today = new Date();
    return Math.round((Date.UTC(y, m - 1, d) - Date.UTC(today.getFullYear(), today.getMonth(), today.getDate())) / 86400000);
  }
  /** Days left on the pass when it ends within 5 days and no later month is bought; otherwise null. */
  const ENDING_DAYS = 5;
  function planEndingIn() {
    const plan = state.me && state.me.plan;
    if (!plan || !plan.active || !plan.endsAt) return null;
    const left = (new Date(plan.endsAt) - Date.now()) / 86400000;
    return left <= ENDING_DAYS ? Math.max(0, Math.ceil(left)) : null;
  }
  /** The "your pass ends soon" notice, or "". */
  function planEndingHTML() {
    const left = planEndingIn();
    if (left === null || (state.me.plan && state.me.plan.renews)) return "";   // a pass that renews needs no reminder
    const when = left <= 1 ? t("Your pass ends tomorrow.") : t("Your pass ends in {n} days.", { n: left });
    return `<div class="notice notice-warn plan-ending" role="status"><strong>${when}</strong>
      <span>${t("plan.ending", { date: esc(longDate(state.me.plan.endsAt)) })}</span>
      <span><button type="button" class="btn-primary btn-sm" data-action="buy-plan" data-track="plan_ending">${t("Add another month")}</button></span></div>`;
  }
  const BANDS = [4, 4.5, 5, 5.5, 6, 6.5, 7, 7.5, 8, 8.5, 9];
  /** The study goal form (target band and exam date). */
  function goalFormHTML() {
    const g = goal();
    const today = new Date();
    const min = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
    return `
      <form id="goal-form" class="goal-form" novalidate>
        <label for="goal-band">${t("Target band")}
          <select id="goal-band" name="targetBand">
            <option value="">${t("No goal yet")}</option>
            ${BANDS.map((b) => `<option value="${b}" ${g.targetBand === b ? "selected" : ""}>${IeltsScoring.formatBand(b)}</option>`).join("")}
          </select></label>
        <label for="goal-date">${t("Exam date")}
          <input id="goal-date" name="examDate" type="date" min="${min}" value="${esc(g.examDate || "")}" /></label>
        <button type="submit" class="btn-secondary">${t("Save")}</button>
        <p class="form-error" id="goal-error" role="alert" hidden></p>
      </form>`;
  }
  function bindGoalForm(root, after) {
    const form = root.querySelector("#goal-form");
    if (!form) return;
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const error = form.querySelector("#goal-error");
      error.hidden = true;
      try {
        state.me = await U.api("/api/me", { method: "POST", body: JSON.stringify({
          targetBand: form.targetBand.value ? Number(form.targetBand.value) : null, examDate: form.examDate.value || null,
        }) });
        U.store.set(ME_KEY, state.me);
        U.toast(t("Saved."));
        if (after) after();
      } catch (err) {
        error.textContent = err.message;
        error.hidden = false;
      }
    });
  }

  // The last /api/me is kept in this browser, so the next visit can draw the page before the server answers.
  const ME_KEY = "testday:me";

  /** Use the remembered account (no network); true if there was one. */
  function primeMe() {
    const saved = U.store.get(ME_KEY, null);
    if (saved && typeof saved === "object" && "user" in saved) {
      state.me = saved;
      return true;
    }
    return false;
  }

  async function refreshMe() {
    try {
      state.me = await U.api("/api/me");
      state.meAt = Date.now();
      U.store.set(ME_KEY, state.me);
    } catch (e) {
      // A network hiccup keeps what we knew; only a refused session signs out.
      if (!state.me || e.status === 401 || e.status === 403) state.me = { user: null };
    }
    renderAccountSlot();
    // Admins and examiners see new payments and checks in the menu without reloading.
    if (!state.poll && ["admin", "examiner"].includes(role())) {
      state.poll = setInterval(() => { if (!document.hidden) refreshMe(); }, 120000);
    }
    return state.me;
  }

  /** True once the site sells the pass and examiner checks (COMMERCE_ENABLED on the server). */
  function commerce() {
    return Boolean(state.config && state.config.commerce);
  }

  /** True once examiner checks are offered (EXAMINER_CHECKS_ENABLED on the server). */
  function checks() {
    return Boolean(state.config && state.config.checks);
  }

  async function billing() {
    // The passes and their prices are public even before anything is for sale.
    if (!state.billing) state.billing = await U.api("/api/billing");
    return state.billing;
  }

  function renderAccountSlot() {
    const slot = document.getElementById("account-slot");
    if (!slot) return;
    const u = user();
    // Signed in, the header drops "Price" and "About": the pass is offered by a small pill next to the account instead,
    // and only to someone who does not hold every paper yet.
    document.body.classList.toggle("signed-in", Boolean(u));
    if (!u) {
      slot.innerHTML = `<button type="button" class="nav-signin" data-action="signin">${t("Sign in")}</button>`;
      return;
    }
    const todo = state.me.todo || {};
    const held = (planActive() && state.me.plan.modules) || [];
    const pill = commerce() && held.length < 4 && !["admin", "examiner"].includes(u.role)
      ? `<a href="#/pricing" class="nav-pass" data-nav="pricing" data-track="nav_pass"><span class="nav-pass-mark" aria-hidden="true">✦</span>
          <span class="nav-pass-long">${held.length ? t("Add a pass") : t("Get more with a pass")}</span><span class="nav-pass-short">${t("Pass")}</span></a>`
      : "";
    const count = (n, what) => (n ? ` <span class="nav-count" title="${n} ${what}">${n > 99 ? "99+" : n}</span>` : "");
    slot.innerHTML = `${pill}
      ${checks() && (u.role === "examiner" || u.role === "admin") ? `<a href="#/examiner" class="nav-extra" data-nav="examiner">Examiner${count(todo.checks, "checks to mark")}</a>` : ""}
      ${u.role === "admin" ? `<a href="#/admin${todo.payments ? "?tab=payments" : ""}" class="nav-extra" data-nav="admin">Admin${count(todo.payments, "payments to confirm")}</a>` : ""}
      <a href="#/account" class="nav-account" data-nav="account" title="${esc(u.email)}" aria-label="${esc(t("My account"))}">
        <span class="avatar" aria-hidden="true">${esc(initials(u.name || u.email))}</span>
        <span class="nav-account-name">${esc(u.name || u.email.split("@")[0])}</span>
      </a>`;
  }

  /* ================================================================ sign-in */
  function overlay(title, bodyHTML, extraClass = "") {
    const el = document.createElement("div");
    el.className = "modal-overlay";
    el.innerHTML = `
      <div class="modal-box ${extraClass}" role="dialog" aria-modal="true" aria-labelledby="ov-title">
        <div class="modal-header"><span id="ov-title">${esc(title)}</span>
          <button type="button" class="modal-close" aria-label="${esc(t("Close"))}">&times;</button></div>
        <div class="modal-body">${bodyHTML}</div>
      </div>`;
    document.body.appendChild(el);
    return el;
  }

  const GOOGLE_G = `<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path fill="#4285F4" d="M21.6 12.23c0-.7-.06-1.37-.18-2.02H12v3.83h5.38a4.6 4.6 0 0 1-2 3.02v2.5h3.24c1.9-1.75 2.98-4.32 2.98-7.33z"/><path fill="#34A853" d="M12 22c2.7 0 4.96-.9 6.62-2.43l-3.24-2.5c-.9.6-2.04.95-3.38.95-2.6 0-4.8-1.75-5.59-4.1H3.07v2.58A10 10 0 0 0 12 22z"/><path fill="#FBBC05" d="M6.41 13.92a6 6 0 0 1 0-3.84V7.5H3.07a10 10 0 0 0 0 9z"/><path fill="#EA4335" d="M12 5.98c1.47 0 2.79.5 3.83 1.5l2.87-2.87A9.6 9.6 0 0 0 12 2a10 10 0 0 0-8.93 5.5l3.34 2.58C7.2 7.73 9.4 5.98 12 5.98z"/></svg>`;

  /**
   * Google's sign-in script (Google Identity Services), loaded the first time it is needed: when the sign-in window opens,
   * or a moment before, when the pointer or a finger goes near a "Sign in" button. Nobody else sends Google a request.
   * Resolves with google.accounts.id, set up once; the answer goes to whichever sign-in window is open (state.onGoogle).
   */
  let gsi = null;
  function googleReady(clientId) {
    if (!gsi) {
      gsi = new Promise((resolve, reject) => {
        const ready = () => {
          const id = window.google && window.google.accounts && window.google.accounts.id;
          if (!id) return reject(new Error("Google sign-in did not start"));
          id.initialize({ client_id: clientId, ux_mode: "popup", auto_select: false, cancel_on_tap_outside: true,
            callback: (response) => { if (state.onGoogle) state.onGoogle(response); } });
          resolve(id);
        };
        if (window.google && window.google.accounts && window.google.accounts.id) return ready();
        const script = document.createElement("script");
        script.src = "https://accounts.google.com/gsi/client";
        script.async = true;
        script.defer = true;
        script.onload = ready;
        script.onerror = () => { script.remove(); reject(new Error("Google sign-in could not be loaded")); };
        document.head.appendChild(script);
      });
      gsi.catch(() => { gsi = null; });  // a failed load can be tried again
    }
    return gsi;
  }

  let warmArmed = false;
  function armGoogleWarmUp() {
    const clientId = state.config.auth && state.config.auth.googleClientId;
    if (!clientId || warmArmed) return;
    warmArmed = true;
    const events = ["pointerover", "touchstart", "focusin"];
    const warm = (e) => {
      if (user() || !e.target.closest || !e.target.closest('[data-action="signin"]')) return;
      events.forEach((name) => document.removeEventListener(name, warm, true));
      googleReady(clientId).catch(() => {});
    };
    events.forEach((name) => document.addEventListener(name, warm, { capture: true, passive: true }));
  }

  /** Cloudflare Turnstile's script, loaded once, only when the sign-in window needs it. */
  let turnstilePromise = null;
  function turnstileReady() {
    if (window.turnstile) return Promise.resolve(window.turnstile);
    if (!turnstilePromise) {
      turnstilePromise = new Promise((resolve, reject) => {
        const script = document.createElement("script");
        script.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
        script.async = true;
        script.onload = () => (window.turnstile ? resolve(window.turnstile) : reject(new Error("no turnstile")));
        script.onerror = () => { turnstilePromise = null; reject(new Error("turnstile did not load")); };
        document.head.appendChild(script);
      });
    }
    return turnstilePromise;
  }

  function login(reason) {
    if (user()) return Promise.resolve(true);
    return new Promise((resolve) => {
      const googleId = state.config.auth && state.config.auth.googleClientId;   // Google's own button (set GOOGLE_CLIENT_ID)
      const googleViaSupabase = !googleId && state.config.auth && state.config.auth.google;   // the older redirect
      const captchaKey = state.config.turnstileSiteKey;   // Cloudflare's robot check before a code is emailed, when set up
      const orLine = `<div class="auth-or"><span>${t("or use your email")}</span></div>`;
      const googleBlock = googleId
        ? `<div class="google-block">
            <div class="google-slot" data-google-slot><button type="button" class="btn-google" data-google-wait>${GOOGLE_G}${t("Continue with Google")}</button></div>
            <p class="form-error" role="alert" hidden data-google-error></p>
          </div>${orLine}`
        : googleViaSupabase ? `<button type="button" class="btn-google" data-google>${GOOGLE_G}${t("Continue with Google")}</button>${orLine}` : "";
      const el = overlay(t("signin.title"), `
        <div class="auth-step" data-step="email">
          <p class="auth-lead">${esc(reason || t(commerce() ? "signin.default" : "signin.default.free"))}</p>
          ${googleBlock}
          <form class="auth-form" data-form="email" novalidate>
            <label for="auth-email">${t("Email address")}</label>
            <input id="auth-email" type="email" autocomplete="email" inputmode="email" required maxlength="254" placeholder="you@example.com" />
            <p class="form-error" role="alert" hidden></p>
            ${captchaKey ? `<div class="captcha-slot" data-captcha></div>` : ""}
            <button type="submit" class="btn-primary btn-lg">${t("Send me a code")}</button>
            <p class="auth-new muted-text small-text">${esc(t("signin.new"))}</p>
          </form>
        </div>
        <div class="auth-step" data-step="code" hidden>
          <p class="auth-lead">${t("signin.sent")}</p>
          <p class="dev-hint" hidden></p>
          <form class="auth-form" data-form="code" novalidate>
            <label for="auth-code">${t("Code")}</label>
            <input id="auth-code" class="code-input" inputmode="numeric" autocomplete="one-time-code" maxlength="6" pattern="[0-9]{6}" required />
            <p class="form-error" role="alert" hidden></p>
            <button type="submit" class="btn-primary btn-lg">${t("Sign in")}</button>
          </form>
          <div class="auth-links">
            <button type="button" class="btn-link" data-back>${t("Use a different email")}</button>
            <button type="button" class="btn-link" data-resend>${t("Send a new code")}</button>
          </div>
        </div>`, "auth-box");

      let email = "";
      let done = false;
      const close = (ok) => {
        if (done) return;
        done = true;
        state.onGoogle = null;
        el.remove();
        document.removeEventListener("keydown", onKey);
        resolve(ok);
      };
      const onKey = (e) => { if (e.key === "Escape") close(false); };
      document.addEventListener("keydown", onKey);
      el.querySelector(".modal-close").addEventListener("click", () => close(false));
      const step = (name) => el.querySelectorAll(".auth-step").forEach((s) => { s.hidden = s.dataset.step !== name; });
      const showError = (form, msg) => {
        const p = el.querySelector(`[data-form="${form}"] .form-error`);
        p.textContent = msg || "";
        p.hidden = !msg;
      };
      const busy = (form, on) => {
        const b = el.querySelector(`[data-form="${form}"] button[type=submit]`);
        b.disabled = on;
        b.classList.toggle("is-busy", on);
      };

      // The robot check: invisible for most people (it shows a box only when Cloudflare is unsure). Its answer is good
      // for one code, so it is reset after each request.
      let captcha = { token: "", id: null };
      if (captchaKey) {
        turnstileReady().then((ts) => {
          const slot = el.querySelector("[data-captcha]");
          if (!slot || done) return;
          captcha.id = ts.render(slot, {
            sitekey: captchaKey, appearance: "interaction-only", action: "signin",
            callback: (token) => { captcha.token = token; },
            "expired-callback": () => { captcha.token = ""; },
            "error-callback": () => { captcha.token = ""; },
          });
        }).catch(() => {});
      }
      const waitForCaptcha = async () => {
        for (let i = 0; captchaKey && !captcha.token && i < 40; i++) await new Promise((r) => setTimeout(r, 150));
        return captcha.token;
      };

      const sendCode = async () => {
        showError("email", "");
        busy("email", true);
        try {
          const token = await waitForCaptcha();
          const res = await U.api("/api/auth/code", { method: "POST", body: JSON.stringify({ email, captcha: token || undefined }) });
          const emailTarget = el.querySelector("[data-email]");
          if (emailTarget) emailTarget.textContent = res.email;
          const hint = el.querySelector(".dev-hint");
          hint.hidden = !res.devCode;
          if (res.devCode) hint.textContent = `Development mode: your code is ${res.devCode}`;
          step("code");
          el.querySelector("#auth-code").value = "";
          el.querySelector("#auth-code").focus();
          return true;
        } catch (err) {
          showError("email", err.message);
          step("email");
          return false;
        } finally {
          busy("email", false);
          if (captchaKey && window.turnstile && captcha.id !== null) {
            captcha.token = "";
            try { window.turnstile.reset(captcha.id); } catch (e) { /* the widget is gone with the window */ }
          }
        }
      };

      el.querySelector('[data-form="email"]').addEventListener("submit", (e) => {
        e.preventDefault();
        email = el.querySelector("#auth-email").value.trim();
        if (!email) return showError("email", t("Please enter your email address."));
        sendCode();
      });
      el.querySelector('[data-form="code"]').addEventListener("submit", async (e) => {
        e.preventDefault();
        const code = el.querySelector("#auth-code").value.replace(/\s+/g, "");
        if (!/^\d{6}$/.test(code)) return showError("code", t("Enter the 6-digit code from the email."));
        showError("code", "");
        busy("code", true);
        try {
          state.me = await U.api("/api/auth/verify", {
            method: "POST", body: JSON.stringify({ email, code, clientId: U.clientId() }),
          });
          renderAccountSlot();
          U.toast(t("You are signed in."));
          close(true);
        } catch (err) {
          showError("code", err.message);
        } finally {
          busy("code", false);
        }
      });
      el.querySelector("#auth-code").addEventListener("input", (e) => {
        const v = e.target.value.replace(/\D/g, "").slice(0, 6);
        e.target.value = v;
        if (v.length === 6) el.querySelector('[data-form="code"]').requestSubmit();
      });
      el.querySelector("[data-back]").addEventListener("click", () => { step("email"); el.querySelector("#auth-email").focus(); });
      const resend = el.querySelector("[data-resend]");
      resend.addEventListener("click", async () => {
        resend.disabled = true;
        if (await sendCode()) U.toast(t("A new code is on its way."));
        setTimeout(() => { resend.disabled = false; }, 30000);
      });
      if (googleId) {
        const slot = el.querySelector("[data-google-slot]");
        const googleError = (msg) => {
          const p = el.querySelector("[data-google-error]");
          p.textContent = msg || "";
          p.hidden = !msg;
        };
        // Google answers with an ID token; the server checks it and signs the person in (or makes the account).
        state.onGoogle = async (response) => {
          if (done || !response || !response.credential) return;
          googleError("");
          slot.classList.add("is-busy");
          try {
            state.me = await U.api("/api/auth/google", {
              method: "POST", body: JSON.stringify({ credential: response.credential, clientId: U.clientId() }),
            });
            renderAccountSlot();
            U.toast(t("You are signed in."));
            close(true);
          } catch (err) {
            slot.classList.remove("is-busy");
            if (err.code === "google_use_code") {
              // Google cannot vouch for this address (it is not a Gmail or Workspace one): confirm it with a code instead.
              const input = el.querySelector("#auth-email");
              if (err.data && err.data.email) input.value = err.data.email;
              showError("email", err.message);
              input.focus();
            } else {
              googleError(err.message);
            }
          }
        };
        const mount = () => {
          googleError("");
          googleReady(googleId).then((id) => {
            if (done) return;
            slot.innerHTML = "";
            id.renderButton(slot, { type: "standard", theme: "outline", size: "large", text: "continue_with", shape: "rectangular",
              logo_alignment: "left", locale: "en", width: Math.max(200, Math.min(400, Math.round(slot.clientWidth || 320))) });
          }).catch(() => {
            if (!done) googleError(t("Google sign-in could not load. Check your connection, or use your email below."));
          });
        };
        slot.addEventListener("click", (e) => { if (e.target.closest("[data-google-wait]")) mount(); });  // try again after a failure
        mount();
      }
      const g = el.querySelector("[data-google]");
      if (g) {
        g.addEventListener("click", () => {
          try { sessionStorage.setItem("mockexam:afterLogin", location.hash || "#/"); } catch (e) { /* ignore */ }
          location.href = "/api/auth/google";
        });
      }
      el.querySelector("#auth-email").focus();
    });
  }

  async function logout() {
    await U.api("/api/auth/logout", { method: "POST", body: "{}" }).catch(() => {});
    state.me = { user: null };
    U.store.set(ME_KEY, state.me);
    renderAccountSlot();
    U.toast(t("You are signed out."));
    if (location.hash === "#/" || !location.hash) window.app && window.app.renderIfHome();
    else location.hash = "#/";
  }

  /* ================================================================ plan, paywall, checkout */
  async function paywall(test) {
    const b = await billing().catch(() => null);
    const scope = test && ["speaking", "writing"].includes(test.module) ? test.module : test && ["listening", "reading"].includes(test.module) ? "lr" : "full";
    const plans = (b && b.plans) || {};
    const price = plans[scope] ? priceOf(b, plans[scope]["1"]) : "";
    const signedIn = Boolean(user());
    const name = test ? `${MODULE_NAMES[test.module] || test.module} · ${test.shortTitle}` : "";
    const ok = await U.modal({
      title: t("This test needs a pass"),
      bodyHTML: `
        <p>${t("{test} needs a pass that covers {module}.", { test: `<strong>${esc(name)}</strong>`, module: esc(test ? MODULE_NAMES[test.module] || test.module : "it") })}
          ${price ? t("A {pass} is {price} a month.", { pass: esc(PASS_NAMES[scope].toLowerCase()), price: esc(price) }) : ""} ${t("Tests marked Free need no pass.")}</p>
        <ul class="plan-points">
          <li>${t("Full results, answer explanations and listening transcripts")}</li>
          <li>${esc(renewalLine(b))}</li>
          <li>${t("The All-in-one pass opens all four papers and costs less than buying the parts")}</li>
        </ul>
        ${signedIn ? "" : `<p class="muted-text">${t("Already have the pass? Sign in to continue.")}</p>`}`,
      buttons: [
        ...(signedIn ? [] : [{ label: t("Sign in"), className: "btn-secondary", value: "signin" }]),
        { label: t("See the passes"), className: "btn-primary", value: "pricing" },
      ],
    });
    if (ok === "signin") return login();
    if (ok === "pricing") location.hash = "#/pricing";
    return false;
  }

  /** The passes for one paper at a time; with `focus` ("writing", "speaking", "lr") that paper's pass and the All-in-one
   * pass beside it. Resolves {scope, months} or null. */
  function chooseSinglePass(b, focus) {
    const info = payInfo(b);
    const both = info.cards && info.local.length > 0;     // dollars for a card, so'm for Click: show both
    const row = ([key, name, what]) => {
      const own = ownedPass(key);
      // A pass already held says so. Inside an All-in-one pass, or on a card plan that renews by itself, buying it again would
      // only pay twice; a one-time pass (Click) can be added to, and the new one starts when the current one ends.
      const blocked = Boolean(own && (own.renews || own.scope === "full"));
      const date = own ? `<strong>${esc(longDate(own.endsAt))}</strong>` : "";
      const note = !own ? "" : `<em class="single-own">${own.scope === "full" ? t("Included in your All-in-one pass until {date}", { date })
        : own.renews ? t("You have this: renews on {date}", { date }) : t("You have this: active until {date}. A new one starts when it ends.", { date })}</em>`;
      return `
      <div class="single-row">
        <div class="single-name"><strong>${esc(t(name.replace(" pass", "")))}</strong><span>${esc(t(what))}</span>${note}</div>
        <div class="single-buttons">${blocked ? "" : ["1"].map((m) => planPrice(b, key, m) ? `
          <button type="button" class="single-btn" data-scope="${key}" data-months="${m}">
            <span>${m === "1" ? t("Monthly") : t("3 months")}</span><strong>${esc(priceOf(b, planPrice(b, key, m)))}</strong>
            ${both ? `<small>${esc(money(planPrice(b, key, m).uzs))}</small>` : ""}
          </button>` : "").join("")}</div>
      </div>`;
    };
    const caps = b.aiCaps || {};
    const rows = focus ? [PASSES.find(([k]) => k === focus), PASSES.find(([k]) => k === "full")].filter(Boolean)
      : PASSES.filter(([k]) => k !== "full");
    const ai = focus === "writing" && caps.writing ? t("{n} Writing scripts marked by the AI examiner a month.", { n: caps.writing })
      : focus === "speaking" && caps.speaking ? t("{n} Speaking tests rated by the AI examiner a month.", { n: caps.speaking }) : "";
    return U.modal({
      title: focus ? t("Get more with a pass") : t("Choose one paper"),
      bodyHTML: `${ai ? `<p class="single-ai">${esc(ai)}</p>` : ""}<div class="single-list">${rows.map(row).join("")}</div>
        <p class="muted-text small-text">${esc(renewalLine(b))}</p>`,
      buttons: [{ label: t("Cancel"), className: "btn-secondary", value: null }],
      onOpen: (root, close) => root.querySelectorAll("[data-scope]").forEach((btn) =>
        btn.addEventListener("click", () => close({ scope: btn.dataset.scope, months: Number(btn.dataset.months) }))),
    });
  }

  /** The payment methods for what is being bought: {title, uzs (so'm), usd (US cents or null), kind}. Resolves the method or null. */
  function chooseMethod(item, b) {
    const labels = {
      payme: ["Payme", t("Uzcard, Humo or the Payme app · one payment, no renewal")],
      click: ["Click", t("Uzcard, Humo or the Click app · one payment, no renewal")],
      dodo: [t("Visa, Mastercard, Apple Pay, Google Pay"), t("Subscribe in US dollars; it renews until you cancel")],
    };
    const methods = b.providers.filter((p) => p !== "dodo" || (item.usd && (b.cardPasses || []).includes(item.cardKey)));
    if (!methods.length) {
      const contact = state.config.contactEmail;
      U.modal({
        title: t("Payments are being set up"),
        bodyHTML: `<p>${contact ? t("pay.setup.contact", { contact: `<a href="mailto:${esc(contact)}">${esc(contact)}</a>`, order: `<strong>${esc(item.title)}</strong>` }) : t("pay.setup.later")}</p>`,
      });
      return Promise.resolve(null);
    }
    const amount = (p) => (p === "dodo" ? usd(item.usd) : money(item.uzs));
    return U.modal({
      title: t("Pay for {item}", { item: item.title }),
      bodyHTML: `<div class="pay-methods">${methods.map((p) => `
          <button type="button" class="pay-method" data-method="${p}">
            <span class="pay-method-name">${esc(labels[p][0])} · ${esc(amount(p))}</span><span class="pay-method-note">${esc(labels[p][1])}</span>
          </button>`).join("")}</div>
        <p class="pay-agree muted-text small-text">${t("pay.agree")}</p>`,
      buttons: [{ label: t("Cancel"), className: "btn-secondary", value: null }],
      onOpen: (root, close) => root.querySelectorAll("[data-method]").forEach((btn) =>
        btn.addEventListener("click", () => close(btn.dataset.method))),
    });
  }

  async function buy(kind, extra = {}) {
    if (kind === "plan" && !extra.scope) { location.hash = "#/pricing"; return; }   // every "Get a pass" button leads to the plans
    if (state.buying) return;                                     // a second press while the first is working
    if (!(await login(kind === "plan" ? t("signin.plan") : t("Sign in to order an examiner check.")))) return;
    state.buying = true;
    // The box goes up at once: creating the order and Dodo's checkout take a second or two.
    let closeBusy = U.loadingOverlay(t("Opening the payment page…"), t("You will come back here after paying."));
    try {
      const b = await billing();
      let item;
      if (kind === "plan") {
        const price = planPrice(b, extra.scope, Number(extra.months) || 1);
        if (!price) throw new Error(t("This pass is not available."));
        extra = { scope: extra.scope, months: Number(extra.months) || 1 };
        item = { title: `${t(PASS_NAMES[extra.scope])}, ${monthsText(extra.months)}`, uzs: price.uzs, usd: price.usd, cardKey: `${extra.scope}-${extra.months}` };
      } else {
        item = { title: kind === "writing_check" ? t("Writing check") : t("Speaking check"), uzs: b.prices[kind], usd: null };
      }
      const methods = (b.providers || []).filter((p) => p !== "dodo" || (item.usd && (b.cardPasses || []).includes(item.cardKey)));
      // One way to pay: go straight to it. Several: ask. None: say so.
      let method = methods[0];
      if (methods.length !== 1) {
        closeBusy();
        method = await chooseMethod(item, b);
        if (!method) { state.buying = false; return; }
        closeBusy = U.loadingOverlay(t("Opening the payment page…"), t("You will come back here after paying."));
      }
      const currency = method === "dodo" ? "USD" : "UZS";
      const { order } = await U.api("/api/orders", { method: "POST", body: JSON.stringify({ kind, ...extra, currency }) });
      const res = await U.api(`/api/orders/${order.id}/pay`, { method: "POST", body: JSON.stringify({ method }) });
      if (res.redirect) {
        location.href = res.redirect;                              // the box stays until the page changes
        setTimeout(() => { state.buying = false; }, 4000);
        return;
      }
      closeBusy();
      state.buying = false;
    } catch (err) {
      closeBusy();
      state.buying = false;
      U.modal({ title: t("Could not start the payment"), bodyHTML: `<p>${esc(err.message)}</p>` });
    }
  }

  // Coming back with the browser's Back button from the payment page shows this page as it was left, with the
  // "Opening the payment page" box still on it: take the box away.
  window.addEventListener("pageshow", () => {
    state.buying = false;
    document.querySelectorAll(".loading-card").forEach((card) => { const o = card.closest(".modal-overlay"); if (o) o.remove(); });
  });

  /** After paying, look every 2 seconds (for up to 40) until the pass shows, then say so. */
  async function waitForPass() {
    if (state.waiting) return;
    state.waiting = true;
    const before = JSON.stringify((state.me.plan && state.me.plan.passes) || []);
    U.toast(t("Payment received. Opening your pass…"));
    for (let i = 0; i < 20; i++) {
      await new Promise((r) => setTimeout(r, 2000));
      await refreshMe().catch(() => {});
      if (JSON.stringify((state.me.plan && state.me.plan.passes) || []) !== before) {
        state.waiting = false;
        U.toast(t("Your pass is open. Enjoy!"));
        if (window.app) window.app.route();
        return;
      }
    }
    state.waiting = false;
    U.toast(t("Your payment is being confirmed. Please check again in a minute."));
  }

  /** Stop the renewals of a pass; the days already paid for stay. */
  async function cancelRenewal(scope) {
    const ok = await U.modal({
      title: t("Cancel the renewal?"),
      bodyHTML: `<p>${t("Your {pass} stays open until the end of the days you paid for, and then it stops. You will not be charged again.", { pass: esc(t(PASS_NAMES[scope] || "pass").toLowerCase()) })}</p>`,
      buttons: [{ label: t("Keep it"), className: "btn-secondary", value: false }, { label: t("Cancel the renewal"), className: "btn-danger", value: true }],
    });
    if (!ok) return;
    try {
      const res = await U.api("/api/subscriptions/cancel", { method: "POST", body: JSON.stringify({ scope }) });
      state.me.plan = res.plan;
      U.store.set(ME_KEY, state.me);
      U.toast(t("The renewal is cancelled."));
      if (window.app) window.app.route();
    } catch (err) {
      U.modal({ title: t("Could not cancel"), bodyHTML: `<p>${esc(err.message)}</p>` });
    }
  }

  /* ================================================================ pricing */
  async function renderPricing(main) {
    document.title = `${t("Price")} – ${siteName()}`;
    main.innerHTML = loading();
    const b = await billing().catch(() => ({ plans: {}, providers: [] }));
    const selling = commerce();
    const tests = (window.app && window.app.tests) || [];
    const count = (m) => tests.filter((x) => !m || x.module === m).length;
    const price = (scope) => planPrice(b, scope, 1);
    if (!price("full")) { main.innerHTML = `<section class="page"><h1>${t("Price")}</h1></section>`; return; }
    if (user()) await refreshMe().catch(() => {});             // what the student holds is shown, and not offered twice
    const info = payInfo(b);
    const inSoum = info.localOnly;                               // only so'm payments are on: prices are shown in so'm
    const val = (p) => (inSoum ? p.uzs : p.usd);
    const fmt = (n) => (inSoum ? money(n) : usd(n));
    const caps = b.aiCaps || {};
    // The three single passes together, against the All-in-one pass: the saving is real and worth saying.
    const parts = ["speaking", "writing", "lr"].map(price).filter(Boolean);
    const separate = parts.length === 3 ? parts.reduce((n, p) => n + val(p), 0) : 0;
    const save = separate ? Math.round((1 - val(price("full")) / separate) * 100) : 0;
    const renew = inSoum ? t("One payment, no renewal") : t("Cancel any time");
    const feats = {
      full: [t("All 4 papers, {n} tests", { n: U.number(count()) }),
        caps.writing ? t("AI marking: {w} Writing scripts and {s} Speaking tests a month", { w: caps.writing, s: caps.speaking }) : t("AI marking for Speaking and Writing"),
        t("Explanations and listening transcripts"), renew],
      speaking: [t("{n} Speaking tests", { n: U.number(count("speaking")) }),
        caps.speaking ? t("{n} tests rated by the AI examiner a month", { n: caps.speaking }) : t("Rated by the AI examiner"),
        t("Listen back to your answers"), renew],
      writing: [t("{n} Writing tests", { n: U.number(count("writing")) }),
        caps.writing ? t("{n} scripts marked by the AI examiner a month", { n: caps.writing }) : t("Marked by the AI examiner"),
        t("Model answers and automatic checks"), renew],
      lr: [t("{l} Listening and {r} Reading tests", { l: U.number(count("listening")), r: U.number(count("reading")) }),
        t("Marked at once, with explanations"), t("Listening transcripts"), renew],
    };
    // Both ways of paying are on: the card price is the main one, and the so'm price (one payment) goes under it.
    // Every card has the same rows in the same order (the cards share them, so prices, buttons and lists line up).
    const soum = (p) => `<p class="plan-local">${info.cards && info.local.length
      ? t("or {price} with {methods}", { price: `<strong>${esc(money(p.uzs))}</strong>`, methods: esc(info.names) }) : ""}</p>`;
    const foot = inSoum ? t("Secure payment by {methods}. One payment, no renewal.", { methods: esc(info.names) })
      : info.cards && info.local.length
        ? t("Cards: secure payment by Dodo Payments, renews until you cancel. {methods}: one payment in so'm, no renewal.", { methods: esc(info.names) })
        : t("Secure card payment by Dodo Payments. Renews until you cancel.");
    const heldPasses = (state.me && state.me.plan && state.me.plan.active && state.me.plan.passes) || [];
    const held = heldPasses.length ? `<p class="plans-held">${t("You have")}: ${heldPasses.map((p) => `${esc(t(PASS_NAMES[p.scope] || "Pass"))}, ${p.renews
      ? t("renews on {date}", { date: `<strong>${esc(longDate(p.endsAt))}</strong>` }) : t("active until {date}", { date: `<strong>${esc(longDate(p.endsAt))}</strong>` })}`).join(" · ")}.
      ${heldPasses.some((p) => !p.renews) ? t("A pass you add starts when the current one of the same kind ends.") : ""}</p>` : "";
    // What each card's button does, given what the student holds: a renewing pass (or one inside All-in-one) is not
    // sold twice; a one-time pass can be added to and starts when the current one ends.
    const act = (scope, primary) => {
      if (!selling) return `<p class="muted-text">${t("Opening soon")}</p>`;
      const own = ownedPass(scope);
      const name = t(PASS_NAMES[scope]);
      if (own && own.scope === "full" && scope !== "full") return `<p class="plan-held">${t("Included in your All-in-one pass")}</p>`;
      if (own && own.renews) return `<p class="plan-held">${t("You have this pass: it renews on {date}", { date: `<strong>${esc(longDate(own.endsAt))}</strong>` })}</p>`;
      // The card's title names the pass, so the button stays short and on one line in every card.
      return `<button type="button" class="${primary ? "btn-primary" : "btn-secondary"} btn-lg plan-btn" data-action="buy-plan" data-scope="${scope}" data-months="1"
        data-track="price_${scope}" aria-label="${esc(own ? t("Add {name}", { name }) : t("Get {name}", { name }))}">${own ? t("Add this pass") : t("Get this pass")}</button>`;
    };
    const card = (scope) => {
      const p = price(scope);
      if (!p) return "";
      const best = scope === "full";
      return `
          <article class="plan-card${best ? " is-best" : ""}">
            ${best && save > 0 ? `<span class="plan-badge">${t("Best value")} · ${t("Save {n}%", { n: save })}</span>` : ""}
            <h2>${esc(t(PASS_SHORT[scope]))}</h2>
            <p class="plan-price">${best && separate ? `<s>${esc(fmt(separate))}</s> ` : ""}<span>${esc(fmt(val(p)))}</span> <small>${t("/ month")}</small></p>
            <p class="plan-per${best ? "" : " is-plain"}">${best && separate ? t("All 4 papers for less than 3 separate passes") : esc(t(PASSES.find(([k]) => k === scope)[2]))}</p>
            ${soum(p)}
            ${act(scope, best)}
            <ul class="plan-list">${feats[scope].map((f) => `<li>${esc(f)}</li>`).join("")}</ul>
          </article>`;
    };
    main.innerHTML = `
      <section class="page plans-page">
        <h1>${t("Choose your pass")}</h1>
        <p class="plans-sub">${t("One month of tests and AI marking. Take every paper, or only the one you need.")}</p>
        ${held}
        <div class="plan-cards plan-cards-4">${["full", "speaking", "writing", "lr"].map(card).join("")}</div>
        <p class="plans-foot">${foot}
          <a href="#/terms">${t("Terms of use")}</a> · <a href="#/refunds">${t("Refund policy")}</a></p>
      </section>`;
  }

  /* ================================================================ account */
  async function renderAccount(main) {
    document.title = `${t("My account")} – ${siteName()}`;
    // Draw at once from the account this browser remembers; check with the server alongside.
    const fresh = refreshMe();
    if (!user()) await fresh;
    if (!user()) {
      main.innerHTML = `<section class="page"><h1>${t("My account")}</h1><p class="lead-text">${commerce() ? t("Sign in to see your pass and your results.") : t("Sign in to see your results.")}</p>
        <button type="button" class="btn-primary btn-lg" data-action="signin">${t("Sign in")}</button></section>`;
      return;
    }
    const u = user();
    const plan = state.me.plan;
    const planSeen = JSON.stringify(plan || null);   // what this page is drawn with, to redraw if the server knows better
    const shop = commerce();
    // Back from the payment page: the pass opens when the payment service has told us (a few seconds).
    const justPaid = /[?&]paid=1/.test(location.hash) || /[?&]payment_id=/.test(location.search);
    if (justPaid) {
      history.replaceState(null, "", `${location.pathname}#/account`);
      if (!planActive() || (state.me.plan.passes || []).length) waitForPass();
    }
    // The progress chart and calendar draw from what this browser saw last time, then update.
    const progressKey = `testday:progress:${u.id}`;
    const seen = U.store.get(progressKey, null);
    const progress = U.api("/api/progress").then((res) => { U.store.set(progressKey, res); return res; })
      .catch(() => seen || { points: [], activity: [] });
    if (shop) main.innerHTML = loading();
    const withChecks = checks();
    const [ordersRes, checksRes] = await Promise.all([
      shop ? U.api("/api/orders").catch(() => ({ orders: [] })) : { orders: [] },
      withChecks ? U.api("/api/checks").catch(() => ({ checks: [] })) : { checks: [] },
    ]);
    const orders = ordersRes.orders || [];
    const waiting = orders.filter((o) => o.status === "awaiting_confirmation");
    main.innerHTML = `
      <section class="page account-page">
        <div class="account-head">
          <div class="avatar big" aria-hidden="true">${esc(initials(u.name || u.email))}</div>
          <div>
            <h1>${esc(u.name || t("My account"))}</h1>
            <p class="muted-text">${esc(u.email)}${u.role !== "student" ? ` · ${esc(u.role)}` : ""}</p>
          </div>
          <button type="button" class="btn-secondary" data-action="signout">${t("Sign out")}</button>
        </div>
        ${planEndingHTML()}
        ${shop && waiting.length ? `<div class="notice notice-info"><strong>${t("We are checking your payment.")}</strong>
          <span>${t("payment.waiting", { orders: waiting.map((o) => `#MX${o.id} (${esc(orderMoney(o))})`).join(", ") })}</span></div>` : ""}

        <div class="account-grid">
          ${shop ? `<div class="account-card">
            <h2>${t("Your pass")}</h2>
            ${plan && plan.active
              ? `${(plan.passes || []).map((p) => `<p class="plan-active">${esc(t(PASS_NAMES[p.scope] || "Pass"))}: ${p.renews
                    ? t("renews on {date}", { date: `<strong>${esc(longDate(p.endsAt))}</strong>` }) + ` <button type="button" class="btn-link" data-action="cancel-sub" data-scope="${esc(p.scope)}">${t("Cancel renewal")}</button>`
                    : t("active until {date}", { date: `<strong>${esc(longDate(p.endsAt))}</strong>` })}</p>`).join("") || `<p class="plan-active">${t("Active until {date}", { date: `<strong>${esc(longDate(plan.endsAt))}</strong>` })}</p>`}
                 <p class="muted-text">${plan.modules ? t("Open to you: {papers}.", { papers: esc(plan.modules.map((m) => MODULE_NAMES[m] || m).join(", ")) }) : t("Every test is open to you.")}</p>
                 <button type="button" class="btn-secondary" data-action="buy-plan">${t("Add a pass")}</button>`
              : `<p>${t("You are using the free tests.")}</p>
                 <p class="muted-text">${plan && plan.hadPaidPlan ? t("Your pass has ended.") : t("Subscribe to open the other tests.")}</p>
                 <button type="button" class="btn-primary" data-action="buy-plan">${t("Get a pass")}</button>`}
          </div>` : ""}
          <div class="account-card">
            <h2>${t("Your name")}</h2>
            <form id="name-form" class="inline-form">
              <label class="sr-only" for="acc-name">${t("Name")}</label>
              <input id="acc-name" maxlength="80" value="${esc(u.name || "")}" placeholder="${esc(t("Your name"))}" autocomplete="name" />
              <button type="submit" class="btn-secondary">${t("Save")}</button>
            </form>
            ${withChecks ? `<p class="muted-text small-text">${t("Examiners see this name on your checks.")}</p>` : ""}
          </div>
          <div class="account-card" id="goal-card">
            <h2>${t("Your goal")}</h2>
            ${goalFormHTML()}
            <p class="muted-text small-text">${t("goal.help")}</p>
          </div>
          ${telegramCardHTML(u)}
        </div>

        <section class="progress-section" id="progress-section">${seen ? "" : `<div class="skeleton" style="height:28px;width:min(280px,70%)"></div>
          <div class="skeleton" style="height:120px;margin-top:14px"></div><div class="skeleton" style="height:240px;margin-top:14px"></div>`}</section>

        ${withChecks ? `<h2 class="section-title">${t("Examiner checks")}</h2>
        ${(checksRes.checks || []).length ? `
          <div class="table-scroll"><table class="history-table">
            <thead><tr><th scope="col">${t("Date")}</th><th scope="col">${t("Check")}</th><th scope="col">${t("Examiner")}</th><th scope="col">${t("Status")}</th><th scope="col"><span class="sr-only">${t("Open")}</span></th></tr></thead>
            <tbody>${checksRes.checks.map((c) => `
              <tr><td>${esc(U.formatDate(c.createdAt))}</td><td>${c.kind === "writing" ? "Writing" : "Speaking"}</td>
                <td>${esc(c.examinerName || "")}</td>
                <td>${statusBadge(c.status)}${c.overallBand != null ? ` <strong>${t("Band {band}", { band: IeltsScoring.formatBand(c.overallBand) })}</strong>` : ""}</td>
                <td><a href="#/check/${c.id}">${t("Open")}</a></td></tr>`).join("")}</tbody>
          </table></div>`
          : `<p class="empty-inline">${t("checks.empty")}</p>`}` : ""}

        <section id="history-section" hidden></section>

        ${shop ? `<h2 class="section-title">${t("Payments")}</h2>
        ${orders.length ? `
          <div class="table-scroll"><table class="history-table">
            <thead><tr><th scope="col">${t("Date")}</th><th scope="col">${t("Order")}</th><th scope="col">${t("Item")}</th><th scope="col">${t("Amount")}</th><th scope="col">${t("Status")}</th><th scope="col"><span class="sr-only">${t("Receipt")}</span></th></tr></thead>
            <tbody>${orders.map((o) => `
              <tr><td>${esc(U.formatDate(o.createdAt))}</td><td>#MX${o.id}</td><td>${esc(o.title)}</td>
                <td>${esc(orderMoney(o))}</td><td>${statusBadge(o.status)}</td>
                <td>${o.status === "paid" ? `<button type="button" class="btn-link" data-action="receipt" data-order="${o.id}">${t("Receipt")}</button>` : ""}</td></tr>`).join("")}</tbody>
          </table></div>` : `<p class="empty-inline">${t("No payments yet.")}</p>`}` : ""}
      </section>`;
    main.querySelector("#name-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      state.me = await U.api("/api/me", { method: "POST", body: JSON.stringify({ name: main.querySelector("#acc-name").value }) });
      renderAccountSlot();
      U.toast(t("Saved."));
    });
    // The chart's code loads after the page is shown; it draws twice if this browser had older data.
    // The lines rise on the first drawing only, so a second one with newer data does not replay it.
    const draw = (res, animate) => {
      const slot = main.querySelector("#progress-section");
      if (slot && document.body.contains(slot)) Progress.render(slot, res.points || [], res.activity || [], { animate, goal: goal().targetBand });
    };
    U.need("progress").then(() => {
      if (seen) draw(seen, true);
      return progress.then((res) => {
        if (!seen || JSON.stringify(res) !== JSON.stringify(seen)) draw(res, !seen || !(seen.points || []).length);
      });
    }).catch(() => { /* U.need has shown a toast */ });
    bindGoalForm(main, () => progress.then((res) => draw(res, false)));
    bindTelegramCard(main);
    // The page is drawn from what this browser remembered; the server's answer may say Telegram is connected now.
    // A pass bought or refunded since this browser last looked: draw the page again with it (once: the second drawing
    // starts from the same pass, so it does not repeat).
    fresh.then(() => {
      renderAccountSlot();
      const page = main.querySelector(".account-page");
      if (page && document.body.contains(page) && JSON.stringify((state.me && state.me.plan) || null) !== planSeen) renderAccount(main);
      else redrawTelegramCard(main);
    });
    if (window.app) window.app.loadHistory();
  }

  /** Telegram (@testdayuzbot): results, band calculator and reminders in Telegram, once the account is connected. */
  function telegramCardHTML(u) {
    const tg = u.telegram || {};
    if (!tg.available) return "";
    if (tg.soon && !tg.connected) {
      return `
          <div class="account-card is-soon" id="telegram-card">
            <div class="soon-blur" aria-hidden="true">
              <h2>${t("Telegram")}</h2>
              <p>${t("Get your results, the band calculator and reminders before your exam in Telegram.")}</p>
              <span class="btn-primary">${t("Connect Telegram")}</span>
            </div>
            <p class="soon-label">${t("Coming soon…")}</p>
          </div>`;
    }
    return `
          <div class="account-card" id="telegram-card">
            <h2>${t("Telegram")}</h2>
            ${tg.connected
              ? `<p class="plan-active">✓ ${t("Connected to {bot}: your results, the band calculator and reminders come there.", { bot: `<a href="https://t.me/${esc(tg.bot)}" target="_blank" rel="noopener">@${esc(tg.bot)}</a>` })}</p>
                 <p class="muted-text small-text">${t("It stays connected until you disconnect it here or send /stop to the bot.")}</p>
                 <div class="inline-actions">
                   <button type="button" class="btn-secondary" data-telegram="on">${t("Use another Telegram")}</button>
                   <button type="button" class="btn-link" data-telegram="off">${t("Disconnect")}</button>
                 </div>`
              : `<p>${t("Get your results, the band calculator and reminders before your exam in Telegram.")}</p>
                 <button type="button" class="btn-primary" data-telegram="on">${t("Connect Telegram")}</button>`}
            ${state.telegramWaiting ? `<p class="muted-text small-text">${t("Waiting for you to press Start in Telegram…")}</p>` : ""}
          </div>`;
  }

  /** Draw the card again from what the server says now, and say so when the connection changed. */
  function redrawTelegramCard(root, before) {
    const card = root.querySelector("#telegram-card");
    if (!card || !document.body.contains(card)) return false;
    const now = (user() || {}).telegram || {};
    card.outerHTML = telegramCardHTML(user());
    bindTelegramCard(root);
    if (before !== undefined && now.connected && before !== now.connected) U.toast(t("Telegram is connected ✓"));
    return true;
  }

  // After "Connect", the student finishes in Telegram: look for the connection for a few minutes, and at once when
  // they come back to this tab, so the card changes without reloading the page.
  function waitForTelegram(root) {
    clearInterval(state.telegramTimer);
    const started = Date.now();
    const check = async () => {
      if (!state.telegramWaiting) return;
      await refreshMe();
      const tg = (user() || {}).telegram || {};
      const card = root.querySelector("#telegram-card");
      const done = tg.connected && tg.ref !== state.telegramWaiting.was;
      if (done || !card || !document.body.contains(card) || Date.now() - started > 5 * 60 * 1000) {
        clearInterval(state.telegramTimer);
        document.removeEventListener("visibilitychange", onVisible);
        state.telegramWaiting = null;
        redrawTelegramCard(root, false);
      }
    };
    const onVisible = () => { if (document.visibilityState === "visible") check(); };
    document.addEventListener("visibilitychange", onVisible);
    state.telegramTimer = setInterval(check, 4000);
  }

  function bindTelegramCard(root) {
    root.querySelectorAll("#telegram-card [data-telegram]").forEach((btn) => btn.addEventListener("click", async () => {
      // The window is opened at once, inside the tap, so phones do not block it; its address follows.
      const win = btn.dataset.telegram === "on" ? window.open("", "_blank") : null;
      try {
        if (btn.dataset.telegram === "on") {
          const { url } = await U.api("/api/telegram/link", { method: "POST", body: "{}" });
          if (win) win.location.href = url; else location.href = url;
          state.telegramWaiting = { was: ((user() || {}).telegram || {}).ref || null };
          redrawTelegramCard(root);
          waitForTelegram(root);
          U.toast(t("Press Start in Telegram to finish."));
        } else {
          await U.api("/api/telegram/link", { method: "DELETE", body: "{}" });
          await refreshMe();
          redrawTelegramCard(root);
          U.toast(t("Telegram is disconnected."));
        }
      } catch (err) {
        if (win) win.close();
        U.toast(err.message, "warn");
      }
    }));
  }

  /* ================================================================ examiners */
  function examinerCard(e, ctx) {
    return `
      <article class="examiner-card">
        <div class="examiner-top">
          <span class="avatar big" aria-hidden="true">${esc(initials(e.name))}</span>
          <div>
            <h3>${esc(e.name)}</h3>
            ${e.headline ? `<p class="examiner-headline">${esc(e.headline)}</p>` : ""}
            <p class="examiner-rating">${e.rating != null
              ? `${stars(e.rating)} <strong>${e.rating.toFixed(1)}</strong> <span class="muted-text">(${esc(plural(e.reviews, "{n} review", "{n} reviews"))})</span>`
              : `<span class="muted-text">${t("New examiner – no reviews yet")}</span>`}</p>
          </div>
        </div>
        <div class="examiner-tags">
          ${e.doesWriting ? `<span class="tag">Writing</span>` : ""}${e.doesSpeaking ? `<span class="tag">Speaking</span>` : ""}
          <span class="tag tag-muted">${esc(plural(e.checksDone, "{n} check done", "{n} checks done"))}</span>
          ${e.queue ? `<span class="tag tag-muted">${esc(t("{n} in queue", { n: e.queue }))}</span>` : ""}
        </div>
        ${e.bio ? `<p class="examiner-bio">${esc(e.bio)}</p>` : ""}
        <div class="examiner-actions">
          <button type="button" class="btn-link" data-action="examiner-reviews" data-id="${esc(e.id)}">${t("Reviews")}</button>
          <button type="button" class="btn-primary" data-action="choose-examiner" data-id="${esc(e.id)}" data-kind="${ctx.kind}"
            ${ctx && ctx.submission ? `data-submission="${Number(ctx.submission)}"` : ""}>${t("Choose")}</button>
        </div>
      </article>`;
  }

  async function renderExaminers(main, params) {
    document.title = `${t("Examiners")} – ${siteName()}`;
    const submission = Number(params.get("submission")) || null;
    const kind = params.get("kind") === "speaking" ? "speaking" : "writing";
    main.innerHTML = loading();
    const [{ examiners }, b] = await Promise.all([U.api(`/api/examiners?kind=${kind}`), billing()]);
    const skill = kind === "speaking" ? "Speaking" : "Writing";
    main.innerHTML = `
      <section class="page examiners-page">
        <h1>${t("Choose your examiner")}</h1>
        ${submission ? "" : `<div class="review-tabs admin-tabs" role="tablist">
          <a class="review-tab-btn ${kind === "writing" ? "active" : ""}" href="#/examiners?kind=writing" role="tab" aria-selected="${kind === "writing"}">Writing</a>
          <a class="review-tab-btn ${kind === "speaking" ? "active" : ""}" href="#/examiners?kind=speaking" role="tab" aria-selected="${kind === "speaking"}">Speaking</a></div>`}
        <p class="lead-text">${kind === "speaking" ? t("examiners.speaking") : t("examiners.writing")}
          ${t("A {skill} check costs {price}.", { skill, price: `<strong>${esc(money(b.prices[`${kind}_check`]))}</strong>` })}
          ${submission ? t("Choose an examiner for the test you just finished.") : t("Choose an examiner, then pick which of your {skill} tests to send.", { skill })}</p>
        ${examiners.length
          ? `<div class="examiner-grid">${examiners.map((e) => examinerCard(e, { submission, kind })).join("")}</div>`
          : openingSoon(kind, skill)}
      </section>`;
  }

  /** No examiners for this module yet: say so, and offer the free test in the meantime. */
  function openingSoon(kind, skill) {
    const free = ((window.app && window.app.tests) || []).find((x) => x.module === kind && x.access === "free");
    return `
      <div class="empty-plaque">
        <div>
          <h2>${t("{skill} examiners: opening soon", { skill })}</h2>
          <p>${t("examiners.soon", { skill })}</p>
        </div>
        ${free ? `<button type="button" class="btn-primary btn-lg" data-action="start" data-test="${esc(free.id)}" data-mode="exam">${t("Start the free {skill} test", { skill })}</button>` : ""}
      </div>`;
  }

  async function showReviews(examinerId) {
    const { examiner, reviews } = await U.api(`/api/examiners/${encodeURIComponent(examinerId)}`);
    U.modal({
      title: examiner.name,
      bodyHTML: `
        ${examiner.headline ? `<p><strong>${esc(examiner.headline)}</strong></p>` : ""}
        ${examiner.bio ? `<p>${esc(examiner.bio)}</p>` : ""}
        <h4 class="reviews-title">${t("Reviews")}</h4>
        ${reviews.length ? `<ul class="review-items">${reviews.map((r) => `
          <li>${stars(r.rating)} <span class="muted-text">${esc(U.formatDate(r.date))}</span>${r.review ? `<p>${esc(r.review)}</p>` : ""}</li>`).join("")}</ul>`
          : `<p class="muted-text">${t("No reviews yet.")}</p>`}`,
      buttons: [{ label: t("Close"), className: "btn-primary", value: true }],
    });
  }

  async function chooseExaminer(examinerId, submissionId, kind = "writing") {
    if (!(await login(t("Sign in to order an examiner check.")))) return;
    const skill = kind === "speaking" ? "Speaking" : "Writing";
    let submission = submissionId;
    if (!submission) {
      const { items } = await U.api(`/api/history?clientId=${encodeURIComponent(U.clientId())}`);
      const done = (items || []).filter((i) => i.module === kind && (kind !== "speaking" || (i.answered && !i.checkId)));
      if (!done.length) {
        U.modal({
          title: t("Take a {skill} test first", { skill }),
          bodyHTML: `<p>${t("Finish a {skill} test while you are signed in. Then choose an examiner on your results page.", { skill })}</p>`,
          buttons: [{ label: t("OK"), className: "btn-primary", value: true }],
        });
        return;
      }
      const titleOf = (id) => ((window.app && window.app.tests) || []).find((x) => x.id === id);
      submission = await U.modal({
        title: t("Which {skill} test should be marked?", { skill }),
        bodyHTML: `<div class="pick-list">${done.map((w) => {
          const test = titleOf(w.testId);
          return `<button type="button" class="pick-item" data-pick="${Number(w.id)}">
            <strong>${esc(test ? test.shortTitle : w.testId)}</strong>
            <span class="muted-text">${esc(U.formatDate(w.createdAt))} · ${kind === "speaking"
              ? esc(t("{n} answers", { n: w.answered })) : esc(t("{words} words", { words: `${w.task1Words} + ${w.task2Words}` }))}</span></button>`;
        }).join("")}</div>`,
        buttons: [{ label: t("Cancel"), className: "btn-secondary", value: null }],
        onOpen: (root, close) => root.querySelectorAll("[data-pick]").forEach((b) =>
          b.addEventListener("click", () => close(Number(b.dataset.pick)))),
      });
      if (!submission) return;
    }
    await buy(`${kind}_check`, { examinerId, submissionId: submission });
  }

  /* ================================================================ one check */
  const CRIT = {
    writing: ["task", "coherence_cohesion", "lexical_resource", "grammar"],
  };
  const CRIT_LABELS = {
    1: { task: "Task Achievement", coherence_cohesion: "Coherence and Cohesion", lexical_resource: "Lexical Resource", grammar: "Grammatical Range and Accuracy" },
    2: { task: "Task Response", coherence_cohesion: "Coherence and Cohesion", lexical_resource: "Lexical Resource", grammar: "Grammatical Range and Accuracy" },
  };
  const roundHalf = (v) => {
    const w = Math.floor(v);
    const f = v - w;
    return f < 0.25 ? w : f < 0.75 ? w + 0.5 : w + 1;
  };

  function submissionHTML(sub, open, examiner) {
    if (sub && sub.parts) return Speaking.submissionHTML(sub, { open, examiner });
    if (!sub || !sub.tasks) return "";
    return sub.tasks.map((t) => `
      <details class="fold" ${open ? "open" : ""}><summary>Task ${t.taskNumber}: ${esc(t.title)} · ${t.words} words (minimum ${t.minWords || "–"})</summary>
        <div class="check-task">
          <div class="task-prompt">${U.paragraphs(t.prompt)}</div>${TaskCharts.render(t.visual)}
          <h4>Candidate's answer</h4>
          <div class="essay-text">${t.response ? U.paragraphs(t.response) : "<p><em>No answer.</em></p>"}</div>
        </div>
      </details>`).join("");
  }

  function resultHTML(result) {
    const P = Results.parts;
    return `
      ${result.comment ? `<div class="examiner-comment"><h3>${t("Message from your examiner")}</h3><p>${esc(result.comment)}</p></div>` : ""}
      ${["1", "2"].map((n) => {
        const t = result.tasks[n];
        return `
          <section class="task-result">
            <div class="task-result-head"><h2 class="section-title">Task ${n}</h2><span class="task-band">Band ${IeltsScoring.formatBand(t.band)}</span></div>
            ${t.summary ? `<p class="lead-text">${esc(t.summary)}</p>` : ""}
            ${P.criteriaHTML(t)}
            <div class="feedback-columns">${P.listBlock(window.t("What you did well"), t.strengths, "good")}${P.listBlock(window.t("How to improve"), t.improvements, "improve")}</div>
            ${P.correctionsHTML(t.corrections)}
          </section>`;
      }).join("")}`;
  }

  async function renderCheck(main, id) {
    document.title = `Examiner check – ${siteName()}`;
    if (!(await refreshMe()).user) {
      main.innerHTML = `<section class="page"><p class="lead-text">${t("Sign in to see this check.")}</p>
        <button type="button" class="btn-primary" data-action="signin">${t("Sign in")}</button></section>`;
      return;
    }
    let check;
    try {
      ({ check } = await U.api(`/api/checks/${encodeURIComponent(id)}`));
      await U.need("exam"); // the essays' charts, the Speaking recordings and the marking forms
    } catch (err) {
      main.innerHTML = `<section class="page"><h1>${t("Check not found")}</h1><p>${esc(err.message)}</p></section>`;
      return;
    }
    if (check.viewerRole === "examiner" && check.status === "waiting") {
      await U.api(`/api/examiner/checks/${check.id}/start`, { method: "POST", body: "{}" }).catch(() => {});
      check.status = "in_progress";
    }
    const sub = check.submission || {};
    const student = check.viewerRole === "student";
    const head = `
      <div class="results-head">
        <div class="results-title">
          <div>
            <h1>${esc(sub.title || "")}</h1>
            <p class="muted-text">${student
              ? `${esc(t("{kind} check #{id}", { kind: check.kind === "writing" ? "Writing" : "Speaking", id: check.id }))} · ${esc(t("Examiner: {name}", { name: check.examinerName || "" }))}`
              : `${check.kind === "writing" ? "Writing" : "Speaking"} check #${check.id} · Candidate: ${esc(sub.candidateName || "")}`}
              · ${esc(student ? t("ordered {date}", { date: U.formatDate(check.createdAt) }) : `ordered ${U.formatDate(check.createdAt)}`)}</p>
          </div>
        </div>
        <div>${statusBadge(check.status)}</div>
      </div>`;

    const speaking = check.kind === "speaking";
    const work = student ? (speaking ? t("Your answers") : t("Your writing"))
      : (speaking ? "The candidate's answers" : "The candidate's writing");
    if (check.viewerRole !== "student" && check.status !== "completed" && check.status !== "cancelled") {
      main.innerHTML = `<section class="results-page check-page">${head}
        <div class="check-layout">
          <div class="check-work">${submissionHTML(sub, true, true)}</div>
          <form class="mark-form" id="mark-form" novalidate></form>
        </div></section>`;
      if (speaking) Speaking.markForm(main.querySelector("#mark-form"), check, { roundHalf });
      else renderMarkForm(main.querySelector("#mark-form"), check);
      return;
    }

    if (check.status !== "completed") {
      main.innerHTML = `<section class="results-page check-page">${head}
        <div class="notice notice-info"><strong>${check.status === "cancelled" ? t("This check was cancelled.") : t("Your examiner is working on it.")}</strong>
          <span>${check.status === "cancelled" ? t("If you paid, the money has been or will be refunded.") : t("check.wait")}</span></div>
        <h2 class="section-title">${work}</h2>${submissionHTML(sub, false)}</section>`;
      return;
    }

    const r = check.result;
    const canRate = check.viewerRole === "student" && !check.rating;
    main.innerHTML = `
      <section class="results-page check-page">${head}
        <div class="score-banner-card">
          ${Results.parts.bandCircle(r.overallBand, t("Examiner band"))}
          <div class="score-details-grid">
            ${speaking
              ? Object.values(r.criteria).map((c) => `<div class="score-stat-box"><div class="score-stat-val">${c.band}</div><div class="score-stat-lbl">${esc(c.label)}</div></div>`).join("")
              : `<div class="score-stat-box"><div class="score-stat-val">${IeltsScoring.formatBand(r.tasks["1"].band)}</div><div class="score-stat-lbl">Task 1</div></div>
                 <div class="score-stat-box"><div class="score-stat-val">${IeltsScoring.formatBand(r.tasks["2"].band)}</div><div class="score-stat-lbl">${t("Task 2 (counts double)")}</div></div>`}
            <div class="score-stat-box"><div class="score-stat-val">${esc(check.examinerName || "")}</div><div class="score-stat-lbl">${t("Examiner")}</div></div>
          </div>
        </div>
        <p class="score-note">${t("check.note", { skill: speaking ? "Speaking" : "Writing" })}</p>
        ${canRate ? `
          <form class="rate-box" id="rate-form">
            <h2>${t("How helpful was your examiner?")}</h2>
            <div class="star-input" role="radiogroup" aria-label="${esc(t("Rating"))}">
              ${[5, 4, 3, 2, 1].map((v) => `<label><input type="radio" name="rating" value="${v}" /><span aria-hidden="true">${STAR}</span><span class="sr-only">${esc(t("{n} out of 5 stars", { n: v }))}</span></label>`).join("")}
            </div>
            <label class="sr-only" for="rate-text">${t("Review")}</label>
            <textarea id="rate-text" maxlength="1000" placeholder="${esc(t("Optional: what was useful? What could be better?"))}"></textarea>
            <p class="muted-text small-text">${t("rate.note")}</p>
            <button type="submit" class="btn-primary">${t("Send review")}</button>
          </form>`
          : check.rating ? `<div class="rate-box done"><strong>${t("Your review:")}</strong> ${stars(check.rating)} ${check.review ? `<p>${esc(check.review)}</p>` : ""}</div>` : ""}
        ${speaking ? Speaking.resultHTML(r) : resultHTML(r)}
        <h2 class="section-title">${work}</h2>
        ${submissionHTML(sub, false, check.viewerRole !== "student")}
      </section>`;
    const form = main.querySelector("#rate-form");
    if (form) {
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const picked = form.querySelector("input[name=rating]:checked");
        if (!picked) return U.toast(t("Choose from 1 to 5 stars."), "warn");
        try {
          await U.api(`/api/checks/${check.id}/rate`, {
            method: "POST", body: JSON.stringify({ rating: Number(picked.value), review: form.querySelector("#rate-text").value }),
          });
          U.toast(t("Thank you for your review."));
          renderCheck(main, check.id);
        } catch (err) {
          U.toast(err.message, "warn");
        }
      });
    }
  }

  function renderMarkForm(form, check) {
    const draftKey = `mockexam:mark:${check.id}`;
    const draft = U.store.get(draftKey, null);
    const bandOptions = (sel) => `<option value="">–</option>${[9, 8, 7, 6, 5, 4, 3, 2, 1, 0].map((b) =>
      `<option value="${b}" ${String(sel) === String(b) ? "selected" : ""}>${b}</option>`).join("")}`;
    const d = (n, path, fallback = "") => {
      try { return path.reduce((o, k) => o[k], draft.tasks[n]) ?? fallback; } catch (e) { return fallback; }
    };
    form.innerHTML = `
      <h2>Your marks</h2>
      <p class="muted-text small-text">Give each criterion a whole band. Task bands and the overall band are calculated for you
        (Task 2 counts double). Your draft is saved in this browser.</p>
      ${[1, 2].map((n) => `
        <fieldset class="mark-task" data-task="${n}">
          <legend>Task ${n} <span class="mark-band" data-band="${n}">–</span></legend>
          ${CRIT.writing.map((k) => `
            <div class="mark-crit">
              <label for="b-${n}-${k}">${esc(CRIT_LABELS[n][k])}</label>
              <select id="b-${n}-${k}" data-band-of="${n}:${k}">${bandOptions(d(n, ["criteria", k, "band"]))}</select>
              <textarea data-feedback-of="${n}:${k}" rows="2" maxlength="1500" placeholder="Feedback on this criterion">${esc(d(n, ["criteria", k, "feedback"]))}</textarea>
            </div>`).join("")}
          <label>Summary <textarea data-field="${n}:summary" rows="2" maxlength="1500">${esc(d(n, ["summary"]))}</textarea></label>
          <label>What the candidate did well <span class="muted-text">(one point per line)</span>
            <textarea data-field="${n}:strengths" rows="3">${esc([].concat(d(n, ["strengths"], [])).join("\n"))}</textarea></label>
          <label>How to improve <span class="muted-text">(one point per line)</span>
            <textarea data-field="${n}:improvements" rows="3">${esc([].concat(d(n, ["improvements"], [])).join("\n"))}</textarea></label>
          <div class="corrections" data-corrections="${n}">
            <div class="corrections-head"><span>Corrections</span>
              <button type="button" class="btn-link" data-add-correction="${n}">+ Add a correction</button></div>
          </div>
        </fieldset>`).join("")}
      <label>Message to the candidate <textarea id="mark-comment" rows="3" maxlength="4000">${esc((draft && draft.comment) || "")}</textarea></label>
      <div class="mark-total">Overall writing band: <strong id="mark-overall">–</strong></div>
      <p class="form-error" role="alert" hidden></p>
      <button type="submit" class="btn-primary btn-lg">Send marks to the candidate</button>`;

    const addCorrection = (n, c = {}) => {
      const row = document.createElement("div");
      row.className = "correction-row";
      row.innerHTML = `
        <input data-c="original" maxlength="300" placeholder="Candidate wrote" value="${esc(c.original || "")}" />
        <input data-c="corrected" maxlength="300" placeholder="Better" value="${esc(c.corrected || "")}" />
        <input data-c="explanation" maxlength="400" placeholder="Why" value="${esc(c.explanation || "")}" />
        <button type="button" class="btn-link" data-remove aria-label="Remove correction">Remove</button>`;
      row.querySelector("[data-remove]").addEventListener("click", () => { row.remove(); save(); });
      form.querySelector(`[data-corrections="${n}"]`).appendChild(row);
    };
    [1, 2].forEach((n) => (d(n, ["corrections"], []) || []).forEach((c) => addCorrection(n, c)));

    const collect = () => {
      const tasks = {};
      [1, 2].forEach((n) => {
        const criteria = {};
        CRIT.writing.forEach((k) => {
          criteria[k] = {
            band: form.querySelector(`[data-band-of="${n}:${k}"]`).value,
            feedback: form.querySelector(`[data-feedback-of="${n}:${k}"]`).value,
          };
        });
        const lines = (f) => form.querySelector(`[data-field="${n}:${f}"]`).value.split("\n").map((s) => s.trim()).filter(Boolean);
        tasks[n] = {
          criteria,
          summary: form.querySelector(`[data-field="${n}:summary"]`).value,
          strengths: lines("strengths"),
          improvements: lines("improvements"),
          corrections: [...form.querySelectorAll(`[data-corrections="${n}"] .correction-row`)].map((r) => ({
            original: r.querySelector('[data-c="original"]').value,
            corrected: r.querySelector('[data-c="corrected"]').value,
            explanation: r.querySelector('[data-c="explanation"]').value,
          })).filter((c) => c.original.trim() && c.corrected.trim()),
        };
      });
      return { tasks, comment: form.querySelector("#mark-comment").value };
    };
    const updateBands = () => {
      const r = collect();
      const bands = [1, 2].map((n) => {
        const vals = CRIT.writing.map((k) => r.tasks[n].criteria[k].band).filter((v) => v !== "").map(Number);
        const band = vals.length === 4 ? roundHalf(vals.reduce((a, b) => a + b, 0) / 4) : null;
        form.querySelector(`[data-band="${n}"]`).textContent = band === null ? "–" : `Band ${IeltsScoring.formatBand(band)}`;
        return band;
      });
      form.querySelector("#mark-overall").textContent = bands.every((b) => b !== null)
        ? IeltsScoring.formatBand(roundHalf((bands[0] + 2 * bands[1]) / 3)) : "–";
    };
    let saveTimer = null;
    const save = () => {
      clearTimeout(saveTimer);
      saveTimer = setTimeout(() => U.store.set(draftKey, collect()), 300);
      updateBands();
    };
    form.addEventListener("input", save);
    form.addEventListener("change", save);
    form.querySelectorAll("[data-add-correction]").forEach((b) =>
      b.addEventListener("click", () => { addCorrection(b.dataset.addCorrection); save(); }));
    updateBands();

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const result = collect();
      const missing = [1, 2].some((n) => CRIT.writing.some((k) => result.tasks[n].criteria[k].band === ""));
      const err = form.querySelector(".form-error");
      if (missing) {
        err.textContent = "Give a band for every criterion in both tasks.";
        err.hidden = false;
        return;
      }
      err.hidden = true;
      const ok = await U.modal({
        title: "Send the marks?",
        bodyHTML: `<p>The candidate will see your bands and feedback straight away. You cannot change them afterwards.</p>`,
        buttons: [{ label: "Keep editing", className: "btn-secondary", value: false }, { label: "Send", className: "btn-primary", value: true }],
      });
      if (!ok) return;
      try {
        await U.api(`/api/examiner/checks/${check.id}/result`, { method: "POST", body: JSON.stringify({ result }) });
        U.store.remove(draftKey);
        U.toast("Marks sent. Thank you!");
        location.hash = "#/examiner";
      } catch (e2) {
        err.textContent = e2.message;
        err.hidden = false;
      }
    });
  }

  /* ================================================================ examiner dashboard */
  async function renderExaminerDashboard(main) {
    document.title = `Examiner – ${siteName()}`;
    await refreshMe();
    if (!["examiner", "admin"].includes(role())) {
      main.innerHTML = `<section class="page"><h1>Examiners only</h1><p>This page is for examiners. Want to mark for us? Contact the site owner.</p></section>`;
      return;
    }
    let data;
    try {
      data = await U.api("/api/examiner/me");
    } catch (err) {
      main.innerHTML = `<section class="page"><p>${esc(err.message)}</p></section>`;
      return;
    }
    const e = data.examiner;
    const open = data.checks.filter((c) => c.status !== "completed");
    const done = data.checks.filter((c) => c.status === "completed").reverse();
    const row = (c) => `<tr><td>#${c.id}</td><td>${c.kind === "writing" ? "Writing" : "Speaking"}</td>
      <td>${esc(U.formatDate(c.createdAt))}</td><td>${statusBadge(c.status)}${c.overallBand != null ? ` Band ${IeltsScoring.formatBand(c.overallBand)}` : ""}</td>
      <td>${c.rating ? stars(c.rating) : ""}</td><td><a href="#/check/${c.id}">${c.status === "completed" ? "View" : "Mark"}</a></td></tr>`;
    main.innerHTML = `
      <section class="page examiner-page">
        <h1>Examiner dashboard</h1>
        ${!e ? `<div class="notice notice-info"><strong>Create your examiner profile.</strong><span>Students see it when they choose an examiner. The site owner approves new profiles.</span></div>`
          : !e.approved ? `<div class="notice notice-warn"><strong>Your profile is waiting for approval.</strong><span>Students will see you once the site owner approves it.</span></div>` : ""}
        ${e ? `<div class="stat-row">
          <div><strong>${e.rating != null ? e.rating.toFixed(1) : "–"}</strong><span>rating (${e.reviews} reviews)</span></div>
          <div><strong>${e.checksDone}</strong><span>checks done</span></div>
          <div><strong>${open.length}</strong><span>waiting for you</span></div>
        </div>` : ""}
        <h2 class="section-title">Checks to mark</h2>
        ${open.length ? `<div class="table-scroll"><table class="history-table"><thead><tr><th>Check</th><th>Type</th><th>Ordered</th><th>Status</th><th></th><th></th></tr></thead>
          <tbody>${open.map(row).join("")}</tbody></table></div>` : `<p class="empty-inline">Nothing to mark right now.</p>`}
        <h2 class="section-title">Your profile</h2>
        <form id="examiner-form" class="examiner-form">
          <label>Name students see <input name="displayName" maxlength="80" required value="${esc(e ? e.name : "")}" /></label>
          <label>Headline <input name="headline" maxlength="80" placeholder="e.g. IELTS 8.5 · 6 years teaching" value="${esc(e ? e.headline : "")}" /></label>
          <label>About you <textarea name="bio" rows="4" maxlength="1200" placeholder="Your experience and how you give feedback">${esc(e ? e.bio : "")}</textarea></label>
          <div class="check-inline">
            <label><input type="checkbox" name="doesWriting" ${!e || e.doesWriting ? "checked" : ""} /> I mark Writing</label>
            <label><input type="checkbox" name="doesSpeaking" ${!e || e.doesSpeaking ? "checked" : ""} /> I mark Speaking</label>
            <label><input type="checkbox" name="accepting" ${!e || e.accepting ? "checked" : ""} /> I am taking new checks</label>
          </div>
          <button type="submit" class="btn-primary">Save profile</button>
        </form>
        ${done.length ? `<h2 class="section-title">Finished checks</h2>
          <div class="table-scroll"><table class="history-table"><thead><tr><th>Check</th><th>Type</th><th>Ordered</th><th>Result</th><th>Review</th><th></th></tr></thead>
          <tbody>${done.slice(0, 50).map(row).join("")}</tbody></table></div>` : ""}
      </section>`;
    main.querySelector("#examiner-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const f = ev.target;
      try {
        await U.api("/api/examiner/me", {
          method: "POST",
          body: JSON.stringify({
            displayName: f.displayName.value, headline: f.headline.value, bio: f.bio.value,
            doesWriting: f.doesWriting.checked, doesSpeaking: f.doesSpeaking.checked, accepting: f.accepting.checked,
          }),
        });
        U.toast("Profile saved.");
        renderExaminerDashboard(main);
      } catch (err) {
        U.toast(err.message, "warn");
      }
    });
  }

  /* ================================================================ admin */
  /* ================================================================ admin data */
  // Each tab's data is asked for once, and the other tabs' data is fetched in the background as soon as the admin page
  // opens, so switching tabs draws at once from what is kept here. Data older than ADMIN_FRESH_MS is shown and asked
  // for again behind the page, which is redrawn only if something changed (and never under someone's typing). Data
  // older than ADMIN_KEEP_MS is not shown: the tab waits for new data. Actions drop the data they change.
  const ADMIN_FRESH_MS = 15000;
  const ADMIN_KEEP_MS = 5 * 60000;
  const adminKept = new Map(); // path -> { at, data, json, pending }
  const ADMIN_PREFETCH = ["/api/admin/growth", "/api/admin/orders?status=awaiting_confirmation", "/api/admin/stats",
    "/api/admin/feedback", "/api/admin/orders", "/api/admin/users", "/api/admin/examiners", "/api/admin/ai-usage",
    "/api/admin/support-ai", "/api/admin/click", "/api/admin/payme"];

  /** The data at `path`: what is kept if it is recent enough, else from the server. `url` asks another address (?refresh=1). */
  function adminGet(path, { force = false, url = path } = {}) {
    const kept = adminKept.get(path);
    if (!force && kept && kept.data !== undefined && Date.now() - kept.at < ADMIN_KEEP_MS) return Promise.resolve(kept.data);
    if (!force && kept && kept.pending) return kept.pending;
    const pending = U.api(url, { fresh: true }).then((data) => {
      adminKept.set(path, { at: Date.now(), data, json: JSON.stringify(data) });
      return data;
    }, (err) => {
      const now = adminKept.get(path);
      if (now && now.pending === pending) {
        if (now.data !== undefined) adminKept.set(path, { ...now, pending: null });
        else adminKept.delete(path);
      }
      throw err;
    });
    adminKept.set(path, { ...(kept || {}), pending });
    return pending;
  }

  /** Forget kept data whose path starts with one of `prefixes` (all of it when none are given). */
  function adminDrop(...prefixes) {
    [...adminKept.keys()].forEach((k) => { if (!prefixes.length || prefixes.some((p) => k.startsWith(p))) adminKept.delete(k); });
  }

  /** The other tabs' data, three requests at a time, after the open tab has asked for its own. */
  function adminPrefetch() {
    const queue = ADMIN_PREFETCH.filter((p) => !adminKept.has(p));
    const next = () => {
      const path = queue.shift();
      if (path && location.hash.startsWith("#/admin")) adminGet(path).catch(() => {}).finally(next);
    };
    for (let i = 0; i < 3; i++) next();
  }

  /** Ask again for the drawn tab's data that is no longer fresh; redraw the tab if it changed and is still open. */
  function adminRefreshBehind(paths, shown, main, params) {
    const stale = paths.filter((p) => { const k = adminKept.get(p); return k && k.data !== undefined && !k.pending && Date.now() - k.at > ADMIN_FRESH_MS; });
    if (!stale.length) return;
    const before = stale.map((p) => adminKept.get(p).json);
    Promise.all(stale.map((p) => adminGet(p, { force: true }))).then(() => {
      if (location.hash !== shown || !stale.some((p, i) => (adminKept.get(p) || {}).json !== before[i])) return;
      const active = document.activeElement;
      if (active && main.contains(active) && /^(INPUT|TEXTAREA|SELECT)$/.test(active.tagName)) return;
      renderAdmin(main, params);
    }).catch(() => {});
  }

  async function renderAdmin(main, params) {
    document.title = `Admin – ${siteName()}`;
    // Draw from what this browser already knows about the account and refresh it alongside the tab's data (at most
    // every half a minute): waiting for /api/me first put another round trip to the database in front of everything.
    const recent = role() === "admin" && state.meAt && Date.now() - state.meAt < 30000; // never skipped for a non-admin: they may just have signed in
    const meReady = recent ? Promise.resolve(state.me) : refreshMe();
    const adminOnly = () => { main.innerHTML = `<section class="page"><h1>Admin only</h1><p>Sign in with an admin email to see this page.</p></section>`; };
    if (role() !== "admin") await meReady;
    if (role() !== "admin") return adminOnly();
    const tab = params.get("tab") || "growth";
    const shown = location.hash;
    const used = [];
    const load = (path, options) => { used.push(path); return adminGet(path, options); };
    const paymentsLabel = () => { const n = (state.me.todo || {}).payments || 0; return `Payments to confirm${n ? ` (${n})` : ""}`; };
    const tabs = [["growth", "Growth"], ["payments", paymentsLabel()], ["orders", "All orders"], ["examiners", "Examiners"], ["users", "Users"],
      ["insights", "Revenue, funnel & feedback"], ["ai", "AI"], ["click", "Click"], ["payme", "Payme"], ["support-ai", "Support AI"], ["tests", "Tests"]];
    main.innerHTML = `
      <section class="page admin-page">
        <h1>Admin</h1>
        <div class="review-tabs admin-tabs">${tabs.map(([k, l]) => `<a class="review-tab-btn ${k === tab ? "active" : ""}" href="#/admin?tab=${k}">${l}</a>`).join("")}</div>
        <div id="admin-body"><p class="muted-text">Loading…</p></div>
      </section>`;
    const body = main.querySelector("#admin-body");
    meReady.then(() => {
      if (role() !== "admin") return adminOnly(); // the session ended while the page was open
      const link = main.querySelector('a[href="#/admin?tab=payments"]');
      if (link) link.textContent = paymentsLabel();
    });
    const act = async (path, label) => {
      try {
        await U.api(path, { method: "POST", body: "{}" });
        U.toast(label);
        adminDrop();
        await refreshMe();
        renderAdmin(main, params);
      } catch (err) {
        U.toast(err.message, "warn");
      }
    };

    try {
      if (tab === "growth") {
        await renderGrowth(body, await load("/api/admin/growth", params.get("r") ? { force: true, url: "/api/admin/growth?refresh=1" } : {}), params);
        return;
      }
      if (tab === "tests") {
        const show = (s) => {
          if (s.source === "files") {
            const counts = s.counts || {};
            const total = Object.values(counts).reduce((a, b) => a + b, 0);
            body.innerHTML = `
              <p class="lead-text">The site reads its tests from the files that ship with each deploy, so there is nothing to upload: a new test is live as soon as the deploy that adds it is.
                Supabase keeps accounts, results and recordings only.</p>
              <div class="table-scroll"><table class="history-table funnel-table">
                <thead><tr><th scope="col">Tests on the site now</th><th scope="col">Number</th></tr></thead>
                <tbody>${["reading", "listening", "writing", "speaking"].map((m) => `<tr><th scope="row">${esc(m.charAt(0).toUpperCase() + m.slice(1))}</th><td>${U.number(counts[m] || 0)}</td></tr>`).join("")}
                  <tr><th scope="row">All</th><td>${U.number(total)}</td></tr></tbody>
              </table></div>`;
            return;
          }
          const step = { checking: "Checking the test files", reading: "Reading which tests Supabase holds", uploading: "Uploading" }[s.phase] || "";
          body.innerHTML = `
            <p class="lead-text">The live site reads its tests from Supabase (TESTS_SOURCE=supabase). After new tests are added to the site files, upload them here.
              Only new and changed tests are sent, and nothing is sent if a test file is invalid.</p>
            <div class="btn-row"><button type="button" class="btn-primary" id="sync-tests" ${s.running ? "disabled" : ""}>Upload new and changed tests</button></div>
            <p class="muted-text" id="sync-msg" role="status" style="margin-top:16px">${esc(s.message || "")}${s.running && s.total ? ` (${s.done} of ${s.total})` : s.running && step ? ` ${esc(step)}…` : ""}</p>
            ${s.problems && s.problems.length ? `<ul class="help-list">${s.problems.map((p) => `<li>${esc(p)}</li>`).join("")}</ul>` : ""}
            ${s.failed && s.failed.length ? `<p class="warn-text">Failed: ${esc(s.failed.join(", "))}</p>` : ""}`;
          const btn = body.querySelector("#sync-tests");
          if (btn) btn.addEventListener("click", async () => {
            btn.disabled = true;
            try { show(await U.api("/api/admin/sync-content", { method: "POST", body: "{}" })); } catch (err) { U.toast(err.message, "warn"); btn.disabled = false; }
          });
          if (s.running) setTimeout(async () => { if (location.hash.startsWith("#/admin?tab=tests")) show(await U.api("/api/admin/sync-content")); }, 2000);
        };
        show(await U.api("/api/admin/sync-content"));
        return;
      }

      if (tab === "payments" || tab === "orders") {
        const status = tab === "payments" ? "awaiting_confirmation" : params.get("status") || "";
        const { orders } = await load(`/api/admin/orders${status ? `?status=${status}` : ""}`);
        const byId = new Map(orders.map((o) => [o.id, o]));
        const emptyText = tab === "payments" ? "No payments are waiting for confirmation." : "No orders.";
        const orderRow = (o) => `<tr data-row="${o.id}">
              <td>${esc(U.formatDate(o.createdAt))}</td><td>#MX${o.id}</td><td>${esc(o.userEmail || "")}</td>
              <td>${esc(o.title)}${o.examinerEmail ? `<br><span class="muted-text">${esc(o.examinerEmail)}</span>` : ""}</td>
              <td>${esc(orderMoney(o))}</td><td>${statusBadge(o.status)}${o.provider ? ` <span class="muted-text">${esc(o.provider)}</span>` : ""}</td>
              <td><div class="row-actions">
                ${["pending", "awaiting_confirmation"].includes(o.status) ? `<button type="button" class="btn-primary btn-sm" data-confirm="${o.id}">Confirm payment</button>
                  <button type="button" class="btn-secondary btn-sm" data-cancel="${o.id}">Cancel</button>` : ""}
                ${o.status === "paid" ? `<button type="button" class="btn-secondary btn-sm" data-refund="${o.id}">Refund</button>` : ""}
              </div></td></tr>`;
        body.innerHTML = `
          ${tab === "orders" ? `<div class="admin-filter">Show:
            ${["", "pending", "awaiting_confirmation", "paid", "refunded", "cancelled"].map((s) =>
              `<a href="#/admin?tab=orders${s ? `&status=${s}` : ""}" class="${s === status ? "is-on" : ""}">${s ? esc((STATUS[s] || [s])[0]) : "All"}</a>`).join(" · ")}</div>` : ""}
          <div id="orders-box">${orders.length ? `<div class="table-scroll"><table class="history-table">
            <thead><tr><th>Date</th><th>Order</th><th>Customer</th><th>Item</th><th>Amount</th><th>Status</th><th></th></tr></thead>
            <tbody>${orders.map(orderRow).join("")}</tbody></table></div>`
            : `<p class="empty-inline">${emptyText}</p>`}</div>`;
        // One action on one row: the buttons answer at once ("Working…"), the row is redrawn from the server's answer, and
        // nothing else on the page reloads.
        const orderAct = async (id, action, label, pressed, payload = {}) => {
          const row = body.querySelector(`tr[data-row="${id}"]`);
          const buttons = row ? [...row.querySelectorAll("button")] : [];
          const was = pressed ? pressed.textContent : "";
          buttons.forEach((x) => { x.disabled = true; });
          if (pressed) pressed.textContent = "Working…";
          try {
            const res = await U.api(`/api/admin/orders/${id}/${action}`, { method: "POST", body: JSON.stringify(payload) });
            adminDrop("/api/admin/orders", "/api/admin/stats", "/api/admin/growth");
            U.toast(label);
            // The money could not be returned from here (Payme, or Click without its Merchant API user): say what to do.
            if (res.note) U.modal({ title: "Return the money yourself", bodyHTML: `<p>${esc(res.note)}</p>` });
            refreshMe().then(() => {   // the counts in the menu and on the tab, in the background
              const link = main.querySelector('a[href="#/admin?tab=payments"]');
              if (link) link.textContent = paymentsLabel();
            }).catch(() => {});
            if (!row) return;
            const merged = { ...byId.get(id), ...res.order };
            byId.set(id, merged);
            if (tab === "payments") {
              row.remove();
              if (!body.querySelector("tr[data-row]")) body.querySelector("#orders-box").innerHTML = `<p class="empty-inline">${emptyText}</p>`;
            } else {
              row.outerHTML = orderRow(merged);
            }
          } catch (err) {
            buttons.forEach((x) => { x.disabled = false; });
            if (pressed) pressed.textContent = was;
            if (action === "refund" && err.code === "provider_refund_failed") {
              // Click refused (or could not be asked). If the money was returned in the Click cabinet, the order can be marked.
              const manual = await U.modal({ title: "Click could not return the money", bodyHTML: `<p>${esc(err.message)}</p>`,
                buttons: [{ label: "Close", className: "btn-secondary", value: false }, { label: "Mark as refunded", className: "btn-danger", value: true }] });
              if (manual) orderAct(id, action, label, pressed, { manual: true });
              return;
            }
            U.toast(err.message, "warn");
          }
        };
        body.querySelector("#orders-box").addEventListener("click", async (ev) => {
          const btn = ev.target.closest("button");
          if (!btn || btn.disabled) return;
          if (btn.dataset.confirm) orderAct(Number(btn.dataset.confirm), "confirm", "Payment confirmed.", btn);
          else if (btn.dataset.cancel) orderAct(Number(btn.dataset.cancel), "cancel", "Order cancelled.", btn);
          else if (btn.dataset.refund) {
            const ok = await U.modal({ title: "Refund this order?", bodyHTML: "<p>The pass time or the examiner check is removed, and the money goes back to the customer's card automatically for a payment through Dodo or Click (Click returns a payment only in the month it was made). For any other payment, return the money yourself.</p>",
              buttons: [{ label: "No", className: "btn-secondary", value: false }, { label: "Refund", className: "btn-danger", value: true }] });
            if (ok) orderAct(Number(btn.dataset.refund), "refund", "Order refunded.", btn);
          }
        });
      } else if (tab === "examiners") {
        const { examiners } = await load("/api/admin/examiners");
        body.innerHTML = `
          ${examiners.length ? `<div class="table-scroll"><table class="history-table">
            <thead><tr><th>Examiner</th><th>Email</th><th>Rating</th><th>Done</th><th>Queue</th><th>Status</th><th></th></tr></thead>
            <tbody>${examiners.map((e) => `<tr>
              <td><strong>${esc(e.name)}</strong><br><span class="muted-text">${esc(e.headline)}</span></td><td>${esc(e.email || "")}</td>
              <td>${e.rating != null ? `${e.rating.toFixed(1)} (${e.reviews})` : "–"}</td><td>${e.checksDone}</td><td>${e.queue}</td>
              <td>${e.approved ? statusBadge("paid").replace("Paid", "Approved") : statusBadge("awaiting_confirmation").replace("Payment being checked", "Waiting for approval")}
                ${e.accepting ? "" : ` <span class="muted-text">paused</span>`}</td>
              <td><button type="button" class="btn-secondary btn-sm" data-approve="${esc(e.email || "")}" data-on="${e.approved ? 0 : 1}">${e.approved ? "Hide" : "Approve"}</button></td></tr>`).join("")}</tbody></table></div>`
            : `<p class="empty-inline">No examiners yet.</p>`}
          <h2 class="section-title">Add an examiner</h2>
          <p class="muted-text">The examiner must sign in to the site once with this email. Then add them here.</p>
          <form id="add-examiner" class="examiner-form">
            <label>Email <input name="email" type="email" required /></label>
            <label>Name students see <input name="displayName" maxlength="80" /></label>
            <label>Headline <input name="headline" maxlength="80" placeholder="e.g. IELTS 8.5 · 6 years teaching" /></label>
            <label class="check-inline"><input type="checkbox" name="approved" checked /> Approve now</label>
            <button type="submit" class="btn-primary">Add examiner</button>
          </form>`;
        body.querySelectorAll("[data-approve]").forEach((b) => b.addEventListener("click", async () => {
          try {
            await U.api("/api/admin/examiners", { method: "POST", body: JSON.stringify({ email: b.dataset.approve, approved: b.dataset.on === "1" }) });
            adminDrop("/api/admin/examiners");
            renderAdmin(main, params);
          } catch (err) { U.toast(err.message, "warn"); }
        }));
        body.querySelector("#add-examiner").addEventListener("submit", async (ev) => {
          ev.preventDefault();
          const f = ev.target;
          const payload = { email: f.email.value, approved: f.approved.checked };
          if (f.displayName.value.trim()) payload.displayName = f.displayName.value;
          if (f.headline.value.trim()) payload.headline = f.headline.value;
          try {
            await U.api("/api/admin/examiners", { method: "POST", body: JSON.stringify(payload) });
            adminDrop("/api/admin/examiners", "/api/admin/users");
            U.toast("Examiner saved.");
            renderAdmin(main, params);
          } catch (err) { U.toast(err.message, "warn"); }
        });
      } else if (tab === "ai") {
        // What the AI examiner cost (as OpenRouter reported it for each job) and who used it most: docs/COSTS.md.
        const d = await load("/api/admin/ai-usage");
        const dollars = (n) => (n == null ? "–" : `$${Number(n).toFixed(n < 1 ? 3 : 2)}`);
        const a = d.allowances || {};
        const line = (m) => { const x = d.modules[m] || {}; return `<tr><th scope="row">${m === "writing" ? "Writing scripts" : "Speaking tests"}</th>
          <td>${U.number(x.jobs || 0)}</td><td>${U.number(x.free || 0)}</td><td>${dollars(x.cost)}</td><td>${dollars(x.average)}</td>
          <td>${U.number((d.freeToday || {})[m] || 0)} of ${U.number((d.freePerDay || {})[m] || 0)}</td></tr>`; };
        body.innerHTML = `
          <p class="lead-text">The AI examiner in the last ${d.days} days. Costs are what OpenRouter reported for each job (jobs from before costs were kept show none).</p>
          <div class="table-scroll"><table class="history-table funnel-table">
            <thead><tr><th scope="col">Jobs</th><th scope="col">All</th><th scope="col">Free accounts</th><th scope="col">Cost</th><th scope="col">Average</th><th scope="col">Free today</th></tr></thead>
            <tbody>${line("writing")}${line("speaking")}</tbody></table></div>
          ${d.recordingsMB != null ? `<p class="lead-text">Speaking recordings stored now: <strong>${U.number(Math.round(d.recordingsMB))} MB</strong>
            <span class="muted-text">(the free Supabase plan holds 1 024 MB of files: move to Pro before it fills, docs/COSTS.md)</span></p>` : ""}
          <p class="muted-text small-text">Allowances in any 30 days: with a pass ${a.pass ? `${a.pass.writing.month} Writing (${a.pass.writing.day} a day) and ${a.pass.speaking.month} Speaking (${a.pass.speaking.day} a day)` : "–"};
            free account ${a.free ? `${a.free.writing.total} Writing and ${a.free.speaking.total} Speaking, once` : "–"}. Change them with environment variables (docs/COSTS.md).</p>
          <h2 class="section-title">Who used it most</h2>
          ${d.top.length ? `<div class="table-scroll"><table class="history-table">
            <thead><tr><th>Account</th><th>Passes</th><th>Writing</th><th>Speaking</th><th>Cost</th></tr></thead>
            <tbody>${d.top.map((p) => `<tr><td>${esc(p.email || p.userId)}</td><td>${esc((p.modules || []).join(", ") || "free")}</td>
              <td>${U.number(p.writing)}</td><td>${U.number(p.speaking)}</td><td>${dollars(p.cost)}</td></tr>`).join("")}</tbody></table></div>`
            : `<p class="empty-inline">No AI marking in the last ${d.days} days.</p>`}`;
      } else if (tab === "click") {
        // What the site has for Click and what Click has sent it: tells a payment that failed on Click's side from one that never reached us.
        const c = await load("/api/admin/click");
        const row = (k, v) => `<tr><th scope="row">${esc(k)}</th><td>${v}</td></tr>`;
        const none = (text) => `<span class="muted-text">${esc(text)}</span>`;
        const answer = (r) => (r.error === 0 ? "OK" : `${r.error} ${esc(r.note || "")}`);
        body.innerHTML = `
          <p class="lead-text">Click (Uzcard and Humo, in so'm): the settings the site has, and the requests Click has made to it.</p>
          <div class="table-scroll"><table class="history-table click-settings"><tbody>
            ${row("Service ID", c.serviceId ? esc(c.serviceId) : none("not set"))}
            ${row("Merchant ID", c.merchantId ? esc(c.merchantId) : none("not set"))}
            ${row("Merchant user ID", c.merchantUserId ? esc(c.merchantUserId) : none("not set: refunds are done in the Click cabinet"))}
            ${row("Secret key", c.secretKey.set ? `set (${c.secretKey.length} characters)` : none("not set"))}
            ${row("Prepare address, for Click", `<code>${esc(c.urls.prepare)}</code>`)}
            ${row("Complete address, for Click", `<code>${esc(c.urls.complete)}</code>`)}
          </tbody></table></div>
          <p class="click-check"><button type="button" class="btn-primary" id="click-check">Check that Click accepts the keys</button>
            <span id="click-check-result" class="muted-text" role="status"></span></p>
          <h2 class="section-title">What Click has sent</h2>
          <p class="muted-text small-text">The last 40 requests since the site last restarted. If a payment failed on Click's page and nothing is listed here,
            Click never reached the site: ask Click whether the service is active and the server whitelisted, and check that the two addresses above are saved in its cabinet.</p>
          ${c.recent.length ? `<div class="table-scroll"><table class="history-table">
            <thead><tr><th>Time</th><th>Request</th><th>Order</th><th>Amount</th><th>Click number</th><th>Our answer</th><th>From</th></tr></thead>
            <tbody>${c.recent.map((r) => `<tr><td>${esc(U.formatDate(r.at))}</td><td>${esc(r.action)}</td><td>${esc(r.order)}</td>
              <td>${esc(r.amount)}</td><td>${esc(r.clickTransId)}</td><td>${answer(r)}${r.clickError && r.clickError !== "0" ? ` <span class="muted-text">(Click's error ${esc(r.clickError)})</span>` : ""}</td>
              <td>${esc(r.ip || "")}</td></tr>`).join("")}</tbody></table></div>` : `<p class="empty-inline">Nothing from Click yet.</p>`}`;
        const check = body.querySelector("#click-check");
        const result = body.querySelector("#click-check-result");
        check.addEventListener("click", async () => {
          check.disabled = true;
          result.textContent = "Asking Click…";
          try {
            const r = await U.api("/api/admin/click/check", { method: "POST", body: "{}" });
            result.textContent = `${r.ok === true ? "Yes. " : r.ok === false ? "No. " : "Unclear. "}${r.message}`;
          } catch (err) {
            result.textContent = err.message;
          }
          check.disabled = false;
        });
      } else if (tab === "payme") {
        // Payme (Uzcard and Humo, in so'm): what the cabinet needs, and test orders for the sandbox at test.paycom.uz.
        const c = await load("/api/admin/payme");
        const row = (k, v) => `<tr><th scope="row">${esc(k)}</th><td>${v}</td></tr>`;
        const none = (text) => `<span class="muted-text">${esc(text)}</span>`;
        body.innerHTML = `
          <p class="lead-text">Payme: the settings the site has, what to give Payme, and orders for testing in Payme's sandbox.</p>
          <div class="table-scroll"><table class="history-table click-settings"><tbody>
            ${row("Endpoint URL, for Payme", `<code>${esc(c.endpoint)}</code>`)}
            ${row("Account parameter, for Payme", `<code>${esc(c.accountField)}</code> (the order number)`)}
            ${row("Merchant (kassa) ID", c.merchantId ? esc(c.merchantId) : none("not set: PAYME_MERCHANT_ID"))}
            ${row("Key", c.key.set ? `set (${c.key.length} characters)${c.test ? " — must be the TEST key now" : ""}` : none("not set: PAYME_KEY"))}
            ${row("Mode", c.test ? "<strong>Sandbox</strong> (PAYME_TEST=1): the Payme address answers even while selling is off" : c.commerce ? "Live" : none("Off: selling is off and PAYME_TEST is not 1, so the Payme address answers 404"))}
            ${row("MXIK (IKPU)", c.ikpu ? esc(c.ikpu) : none("not set: PAYME_IKPU (needed for receipts)"))}
            ${row("Package code", c.packageCode ? esc(c.packageCode) : none("not set: PAYME_PACKAGE_CODE"))}
            ${row("VAT", `${esc(c.vatPercent)}%`)}
          </tbody></table></div>
          <h2 class="section-title">Sandbox test order</h2>
          ${c.test ? `<p class="muted-text small-text">In test.paycom.uz, a test needs an unpaid order: make one here and type its number as the
            account (<code>${esc(c.accountField)}</code>) and the amount in tiyin. Make a new order for each test that pays or cancels one
            (CreateTransaction, PerformTransaction, CancelTransaction). For "wrong amount" use any other amount; for "no such order" any number
            that is not an order. When the sandbox pays an order, your admin account gets that pass, as with a real payment.</p>
            <p class="click-check"><button type="button" class="btn-primary" id="payme-order">Make a test order (All-in-one)</button>
            <span id="payme-order-result" role="status"></span></p>`
            : `<p class="muted-text small-text">Set <code>PAYME_TEST=1</code> and the test key on Render (then redeploy) to make orders for the sandbox.</p>`}`;
        const make = body.querySelector("#payme-order");
        if (make) make.addEventListener("click", async () => {
          make.disabled = true;
          const out = body.querySelector("#payme-order-result");
          try {
            const r = await U.api("/api/admin/payme", { method: "POST", body: JSON.stringify({ scope: "full" }) });
            out.innerHTML = `Order <strong>${esc(r.orderId)}</strong> · amount <strong>${esc(r.tiyin)}</strong> tiyin (${esc(U.number(r.amount))} so'm)`;
          } catch (err) {
            out.textContent = err.message;
          }
          make.disabled = false;
        });
      } else if (tab === "support-ai") {
        // @testdaysupportbot's AI helper: how it is set up, and the same question answered by several models side by side.
        const c = await load("/api/admin/support-ai");
        body.innerHTML = `
          <p class="lead-text">The support bot's AI agent answers students like a support person and writes problems to your Google Sheet. Settings on Render: <code>SUPPORT_AI</code> (on/off), <code>SUPPORT_AI_MODEL</code>, <code>SUPPORT_ISSUES_URL</code>, <code>SUPPORT_ISSUES_SECRET</code>.</p>
          <div class="table-scroll"><table class="history-table click-settings"><tbody>
            <tr><th scope="row">Agent</th><td>${c.enabled ? (c.available ? "On" : "On, but not running: the site has no AI key") : "Off: messages are only relayed to you"}</td></tr>
            <tr><th scope="row">Problems go to</th><td>${c.sheet ? "your Google Sheet" : "your Telegram chat (the Google Sheet is not set up yet)"}</td></tr>
            <tr><th scope="row">Model</th><td><code>${esc(c.model)}</code></td></tr>
            <tr><th scope="row">If it fails</th><td>${c.fallbacks.length ? `${c.fallbacks.map((m) => `<code>${esc(m)}</code>`).join(" → ")} (tried in this order if the model fails or is removed)` : `<span class="muted-text">no second try (SUPPORT_AI_FALLBACK=none)</span>`}</td></tr>
            <tr><th scope="row">Limits</th><td>${esc(c.perUserPerDay)} answers per student a day · ${esc(c.perDay)} a day in all · $${esc(c.dayBudget)} a day</td></tr>
            <tr><th scope="row">Spent today</th><td>$${esc(c.spentToday)}</td></tr>
          </tbody></table></div>
          <h2 class="section-title">Compare models</h2>
          <p class="muted-text small-text">Write a question the way a student would (Uzbek, Russian or English). Each model answers it from the same facts; each answer costs a fraction of a cent.</p>
          <form id="sai-form" class="sai-form">
            <textarea id="sai-q" rows="3" maxlength="800" placeholder="Masalan: Speaking testni qanday topshiraman? Narxi qancha?"></textarea>
            <div class="sai-models">${c.candidates.map((m, i) => `<label><input type="checkbox" value="${esc(m)}" ${i < 8 ? "checked" : ""}> <code>${esc(m)}</code></label>`).join("")}</div>
            <label class="sai-other">Other model IDs (from openrouter.ai/models, separated by spaces) <input id="sai-other" type="text" placeholder="e.g. google/gemma-3-27b-it"></label>
            <p class="muted-text small-text">Up to 8 models at a time.</p>
            <button type="submit" class="btn-primary">Compare</button> <span id="sai-status" class="muted-text" role="status"></span>
          </form>
          <div id="sai-results"></div>`;
        const form = body.querySelector("#sai-form");
        form.addEventListener("submit", async (e) => {
          e.preventDefault();
          const models = [...form.querySelectorAll(".sai-models input:checked")].map((i) => i.value)
            .concat(body.querySelector("#sai-other").value.split(/[\s,]+/).filter(Boolean));
          if (models.length > 8) { body.querySelector("#sai-status").textContent = `${models.length} models chosen: untick some (8 at most).`; return; }
          const status = body.querySelector("#sai-status");
          status.textContent = "Asking…";
          try {
            const r = await U.api("/api/admin/support-ai", { method: "POST", body: JSON.stringify({ question: body.querySelector("#sai-q").value, models }) });
            body.querySelector("#sai-results").innerHTML = `<div class="table-scroll"><table class="history-table">
              <thead><tr><th>Model</th><th>Answer</th><th>Written to the Sheet</th><th>Cost</th><th>Time</th></tr></thead>
              <tbody>${r.results.map((x) => `<tr><td><code>${esc(x.model)}</code></td>
                <td class="sai-answer">${x.error ? `<span class="muted-text">${esc(x.error)}</span>` : esc(x.reply || "—")}</td>
                <td>${x.error ? "" : x.escalate ? `yes: ${esc(x.category)}${x.summary ? ` (${esc(x.summary)})` : ""}` : "no"}</td>
                <td>${x.error ? "" : `$${Number(x.cost || 0).toFixed(5)}`}</td><td>${x.error ? "" : `${esc(x.seconds)} s`}</td></tr>`).join("")}</tbody></table></div>`;
            status.textContent = "";
          } catch (err) {
            status.textContent = err.message;
          }
        });
      } else if (tab === "insights") {
        const [stats, { feedback }] = await Promise.all([
          load("/api/admin/stats", params.get("r") ? { force: true, url: "/api/admin/stats?refresh=1" } : {}), load("/api/admin/feedback")]);
        body.innerHTML = `<p class="muted-text small-text">Counted ${stats.countedAt ? `at ${esc(new Date(stats.countedAt * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }))}` : "just now"}; new numbers are counted every minute while you look. <a href="#/admin?tab=insights&r=${Date.now()}">Count them now</a></p>
          ${revenueHTML(stats.revenue, stats.passes)}${funnelHTML(stats.funnel)}
          <h2 class="section-title">Feedback</h2>
          ${feedback.length ? `<div class="feedback-list">${feedback.map((f) => `
            <article class="feedback-item">
              <div class="feedback-meta">${esc(U.formatDate(f.createdAt))}${f.rating ? ` · ${stars(f.rating)}` : ""}${f.page ? ` · <code>${esc(f.page)}</code>` : ""}
                ${f.email ? ` · <a href="mailto:${esc(f.email)}">${esc(f.email)}</a>` : f.signedIn ? " · signed in" : ""}</div>
              <p>${esc(f.message)}</p>
            </article>`).join("")}</div>` : `<p class="empty-inline">No feedback yet.</p>`}`;
      } else {
        const q = params.get("q") || "";
        const { users } = await load(`/api/admin/users${q ? `?q=${encodeURIComponent(q)}` : ""}`);
        body.innerHTML = `
          <form id="user-search" class="inline-form"><input name="q" placeholder="Search by email" value="${esc(q)}" /><button class="btn-secondary">Search</button></form>
          ${users.length ? `<div class="table-scroll"><table class="history-table">
            <thead><tr><th>Email</th><th>Name</th><th>Role</th><th>Joined</th><th>Plan</th><th>Give plan days</th></tr></thead>
            <tbody>${users.map((u) => `<tr><td>${esc(u.email)}</td><td>${esc(u.name)}</td><td>${esc(u.role)}</td>
              <td>${esc(U.formatDate(u.createdAt))}</td><td>${u.plan.active ? `until ${esc(longDate(u.plan.endsAt))}` : "–"}</td>
              <td><form class="inline-form grant-form" data-email="${esc(u.email)}"><input name="days" type="number" min="1" max="400" value="30" aria-label="Days" />
                <button class="btn-secondary btn-sm">Give</button></form></td></tr>`).join("")}</tbody></table></div>`
            : `<p class="empty-inline">No users found.</p>`}`;
        body.querySelector("#user-search").addEventListener("submit", (ev) => {
          ev.preventDefault();
          location.hash = `#/admin?tab=users&q=${encodeURIComponent(ev.target.q.value.trim())}`;
        });
        body.querySelectorAll(".grant-form").forEach((f) => f.addEventListener("submit", async (ev) => {
          ev.preventDefault();
          try {
            await U.api("/api/admin/plan", { method: "POST", body: JSON.stringify({ email: f.dataset.email, days: Number(f.days.value) }) });
            adminDrop("/api/admin/users", "/api/admin/stats");
            U.toast("Plan days added.");
            renderAdmin(main, params);
          } catch (err) { U.toast(err.message, "warn"); }
        }));
      }
    } finally {
      adminRefreshBehind(used, shown, main, params);
      adminPrefetch();
    }
  }

  /* ================================================================ revenue */
  /** Money paid in the last 7 and 30 days (pass and examiner checks), and how many passes are running. */
  function revenueHTML(revenue, passes) {
    if (!revenue) return `<p class="empty-inline">Revenue could not be counted. Check the server log.</p>`;
    const row = (label, key) => `<tr><th scope="row">${label}</th>
      <td>${esc(money(revenue["7"][key]))}</td><td>${esc(money(revenue["30"][key]))}</td></tr>`;
    return `
      <h2 class="section-title">Revenue</h2>
      <div class="admin-kpis">
        <div class="admin-kpi"><span class="admin-kpi-val">${esc(money(revenue["30"].total))}</span><span class="admin-kpi-lbl">Last 30 days</span></div>
        <div class="admin-kpi"><span class="admin-kpi-val">${esc(money(revenue["7"].total))}</span><span class="admin-kpi-lbl">Last 7 days</span></div>
        ${passes ? `<div class="admin-kpi"><span class="admin-kpi-val">${U.number(passes.active)}</span><span class="admin-kpi-lbl">Passes active now</span></div>
        <div class="admin-kpi"><span class="admin-kpi-val">${U.number(passes.endingIn7Days)}</span><span class="admin-kpi-lbl">Passes ending within 7 days</span></div>` : ""}
      </div>
      <div class="table-scroll"><table class="history-table funnel-table">
        <thead><tr><th scope="col"></th><th scope="col">Last 7 days</th><th scope="col">Last 30 days</th></tr></thead>
        <tbody>${row("Passes", "plan")}${row("Examiner checks", "checks")}${row("Total", "total")}
          <tr><th scope="row">Paid orders</th><td>${U.number(revenue["7"].orders)}</td><td>${U.number(revenue["30"].orders)}</td></tr></tbody>
      </table></div>
      <p class="muted-text small-text revenue-note">Counted by payment date. Refunded orders are left out. "Ending" means no later month is bought yet; those students get a reminder email 3 days before.</p>`;
  }

  /* ================================================================ funnel */
  const STEP_NAMES = { visit: "Visits (browsers a day)", signup: "Sign-ups", free_test_started: "Free tests started",
    test_finished: "Tests finished", paid: "Paid orders" };

  /** The funnel for the last 7 and 30 days, with each step as a share of the step before it. */
  function funnelHTML(funnel) {
    if (!funnel) return `<p class="empty-inline">The funnel could not be counted. Check the server log.</p>`;
    const share = (counts, i, step) => {
      if (!i) return "";
      const before = counts[funnel.steps[i - 1]];
      return before ? ` <span class="muted-text">${Math.round((counts[step] / before) * 100)}%</span>` : "";
    };
    return `
      <h2 class="section-title">Funnel</h2>
      <div class="table-scroll"><table class="history-table funnel-table">
        <thead><tr><th scope="col">Step</th><th scope="col">Last 7 days</th><th scope="col">Last 30 days</th></tr></thead>
        <tbody>${funnel.steps.map((step, i) => `<tr><th scope="row">${esc(STEP_NAMES[step] || step)}</th>
          <td>${U.number(funnel["7"][step])}${share(funnel["7"], i, step)}</td>
          <td>${U.number(funnel["30"][step])}${share(funnel["30"], i, step)}</td></tr>`).join("")}</tbody>
      </table></div>
      <p class="muted-text small-text">Visits count each browser once a day. The percentage is the share of the step above.</p>`;
  }

  /* ================================================================ growth */
  const SOURCE_NAMES = { instagram: "Instagram", telegram: "Telegram", google: "Google", yandex: "Yandex", facebook: "Facebook",
    youtube: "YouTube", tiktok: "TikTok", bing: "Bing", direct: "Typed or bookmarked", other: "Other sites", unknown: "Not recorded" };
  const IG_KIND = { reel: "Reel", carousel: "Carousel", photo: "Photo", video: "Video", post: "Post" };
  const shortDay = (iso) => new Date(`${iso}T12:00:00`).toLocaleDateString([], { day: "numeric", month: "short" });
  const keptTime = (t) => (t ? new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "");

  /** A tile: the number for the last 7 days and its change on the 7 days before. */
  function growthKpi(label, value, before, sub) {
    let delta = "";
    if (typeof value === "number" && typeof before === "number" && before > 0) {
      const pct = Math.round(((value - before) / before) * 100);
      delta = `<span class="tile-delta ${pct > 0 ? "is-up" : pct < 0 ? "is-down" : "is-flat"}">${pct > 0 ? "▲ +" : pct < 0 ? "▼ " : ""}${pct}% <span class="muted-text">vs ${U.number(before)}</span></span>`;
    }
    return `<div class="admin-kpi"><span class="admin-kpi-val">${value == null ? "–" : U.number(value)}</span>
      <span class="admin-kpi-lbl">${esc(label)}</span>${delta}${sub ? `<span class="admin-kpi-lbl">${sub}</span>` : ""}</div>`;
  }

  /**
   * One series of bars by day (no legend: there is one series), with the axis maximum, the highest bar labelled, a
   * tooltip on hover or keyboard focus, and the numbers in a table underneath for anyone who cannot read the bars.
   */
  function growthBars(id, title, items, tableHead, tableRow) {
    const max = Math.max(1, ...items.map((i) => i.value));
    const top = items.reduce((a, b) => (b.value > a.value ? b : a), items[0] || { value: 0 });
    const every = Math.ceil(items.length / 7);
    return `
      <figure class="gchart" id="${id}">
        <figcaption class="gchart-title">${esc(title)}</figcaption>
        <div class="gchart-plot" role="img" aria-label="${esc(title)}: highest ${U.number(top.value || 0)} on ${esc(top.label || "")}">
          <span class="gchart-max">${U.number(max)}</span><span class="gchart-zero">0</span>
          <div class="gchart-cols">${items.map((i, n) => `
            <div class="gchart-col" tabindex="0" data-tip="${esc(i.tip)}">
              ${i === top && i.value ? `<span class="gchart-val" style="bottom:${(i.value / max) * 100}%">${U.number(i.value)}</span>` : ""}
              <span class="gchart-bar" style="height:${i.value ? Math.max(2, (i.value / max) * 100) : 0}%"></span>
              ${(items.length - 1 - n) % every === 0 ? `<span class="gchart-x${((items.length - 1 - n) / every) % 2 ? " gchart-x-odd" : ""}">${esc(i.label)}</span>` : ""}
            </div>`).join("")}</div>
          <div class="gchart-tip" hidden></div>
        </div>
        <details class="gchart-table"><summary>The numbers</summary>
          <div class="table-scroll"><table class="history-table"><thead><tr>${tableHead.map((h) => `<th scope="col">${esc(h)}</th>`).join("")}</tr></thead>
          <tbody>${items.map(tableRow).join("")}</tbody></table></div></details>
      </figure>`;
  }

  function bindGrowthBars(root) {
    root.querySelectorAll(".gchart-plot").forEach((plot) => {
      const tip = plot.querySelector(".gchart-tip");
      const show = (col) => {
        if (!col) { tip.hidden = true; return; }
        tip.textContent = col.dataset.tip;
        tip.hidden = false;
        const box = plot.getBoundingClientRect();
        const c = col.getBoundingClientRect();
        const left = Math.min(Math.max(c.left - box.left + c.width / 2 - tip.offsetWidth / 2, 0), box.width - tip.offsetWidth);
        tip.style.left = `${left}px`;
      };
      plot.addEventListener("mouseover", (e) => show(e.target.closest(".gchart-col")));
      plot.addEventListener("mouseleave", () => show(null));
      plot.addEventListener("focusin", (e) => show(e.target.closest(".gchart-col")));
      plot.addEventListener("focusout", () => show(null));
    });
  }

  async function renderGrowth(body, g, params) {
    const site = g.site || {};
    const ig = g.instagram || {};
    const tg = g.telegram || {};
    const problem = (part) => (part && part.error ? `<p class="warn-text">Could not read this part: ${esc(part.error)}</p>` : "");
    const titles = await U.api("/api/tests").then((d) => new Map((d.tests || []).map((x) => [x.id, x.title]))).catch(() => new Map());
    const times = [["the site", site], ["Telegram", tg], ["Instagram", ig]].filter(([, p]) => p.keptAt).map(([n, p]) => [n, keptTime(p.keptAt)]);
    const stamp = new Set(times.map(([, t]) => t)).size === 1 ? times[0][1]
      : times.map(([n, t]) => `${t} (${n})`).join(", ");
    const kindTag = { instagram: "Instagram", site: "Site", telegram: "Telegram" };

    // What works
    let html = `<p class="muted-text small-text">Numbers read at ${esc(stamp || "–")}. They are read again in the background while you look
      (the site every 2 minutes, Telegram every 5, Instagram every 10). <a href="#/admin?tab=growth&r=${Date.now()}">Read everything now</a></p>
      <h2 class="section-title">What works</h2>
      ${(g.notes || []).length ? `<ul class="growth-notes">${g.notes.map((n) => `<li><span class="growth-tag growth-tag-${esc(n.kind)}">${esc(kindTag[n.kind] || n.kind)}</span> ${esc(n.text)}</li>`).join("")}</ul>`
        : `<p class="empty-inline">Not enough numbers yet.</p>`}`;

    // The site
    html += `<h2 class="section-title">Website <span class="growth-sub">last 7 days, against the 7 days before</span></h2>${problem(site)}`;
    if (site.week) {
      const w = site.week, b = site.weekBefore || {};
      html += `<div class="admin-kpis growth-kpis">
        ${growthKpi("Visitors (browsers a day)", w.visit, b.visit)}${growthKpi("Sign-ups", w.signup, b.signup)}
        ${growthKpi("Free tests started", w.free_test_started, b.free_test_started)}${growthKpi("Tests finished", w.test_finished, b.test_finished)}
        ${growthKpi("Paid orders", w.paid, b.paid)}</div>`;
      html += growthBars("g-visits", `Visitors per day, last ${site.days.length} days`, site.days.map((d) => ({
        value: d.visit, label: shortDay(d.day),
        tip: `${shortDay(d.day)}: ${d.visit} visitors · ${d.signup} sign-ups · ${d.free_test_started} free tests · ${d.test_finished} finished · ${d.paid} paid`,
      })), ["Day", "Visitors", "Sign-ups", "Free tests", "Finished", "Paid"], (i, n) => {
        const d = site.days[n];
        return `<tr><td>${esc(shortDay(d.day))}</td><td>${U.number(d.visit)}</td><td>${U.number(d.signup)}</td><td>${U.number(d.free_test_started)}</td><td>${U.number(d.test_finished)}</td><td>${U.number(d.paid)}</td></tr>`;
      });
      const sources = site.sources || [];
      html += `<h3 class="sub-title">Where visitors come from <span class="growth-sub">last ${site.days.length} days</span></h3>
        ${sources.length ? `<div class="table-scroll"><table class="history-table funnel-table">
          <thead><tr><th scope="col">Source</th><th scope="col">Visitors</th><th scope="col">Sign-ups</th><th scope="col">Free tests started</th><th scope="col">Tests finished</th><th scope="col">Paid</th></tr></thead>
          <tbody>${sources.map((x) => `<tr><th scope="row">${esc(SOURCE_NAMES[x.source] || x.source)}</th><td>${U.number(x.visit)}</td><td>${U.number(x.signup)}</td>
            <td>${U.number(x.free_test_started)}${x.visit ? ` <span class="muted-text">${Math.round((x.free_test_started / x.visit) * 100)}%</span>` : ""}</td>
            <td>${U.number(x.test_finished)}</td><td>${U.number(x.paid)}</td></tr>`).join("")}</tbody></table></div>` : `<p class="empty-inline">No visits yet.</p>`}
        <p class="muted-text small-text">A visit counts under the place it came from; a sign-up or a test counts under the visitor's latest visit before it. Visits from before sources were recorded show as "Not recorded".
          Links you share can say where they are from: <code>testday.uz/?src=ig</code> (Instagram), <code>?src=tg</code> (Telegram), or any <code>?utm_source=</code>.</p>`;
      if ((site.modules || []).length || (site.topTests || []).length) {
        html += `<div class="growth-two">
          ${(site.modules || []).length ? `<div><h3 class="sub-title">Papers</h3><div class="table-scroll"><table class="history-table funnel-table">
            <thead><tr><th scope="col">Paper</th><th scope="col">Free tests started</th><th scope="col">Tests finished</th></tr></thead>
            <tbody>${site.modules.map((m) => `<tr><th scope="row">${esc(m.module.charAt(0).toUpperCase() + m.module.slice(1))}</th><td>${U.number(m.started)}</td><td>${U.number(m.finished)}</td></tr>`).join("")}</tbody></table></div></div>` : ""}
          ${(site.topTests || []).length ? `<div><h3 class="sub-title">Free tests started most</h3><ol class="growth-list">
            ${site.topTests.map((x) => `<li><span>${esc(titles.get(x.testId) || x.testId)}</span> <strong>${U.number(x.started)}</strong></li>`).join("")}</ol></div>` : ""}
        </div>`;
      }
    }

    // Instagram
    html += `<h2 class="section-title">Instagram${ig.username ? ` <a class="small-text" href="https://www.instagram.com/${esc(ig.username)}/" target="_blank" rel="noopener noreferrer">@${esc(ig.username)}</a>` : ""}</h2>${problem(ig)}`;
    if (ig.configured === false) {
      html += `<p class="empty-inline">Set <code>INSTAGRAM_TOKEN</code> on Render (service testday) to see Instagram here.</p>`;
    } else if (ig.configured) {
      const w = ig.week || {}, b = ig.weekBefore || {};
      const nf = ig.newFollowers || [];
      const sum = (list) => list.reduce((a, x) => a + x.value, 0);
      html += `<div class="admin-kpis growth-kpis">
        ${growthKpi("Followers", ig.followers, null, nf.length >= 14 ? `+${U.number(sum(nf.slice(-7)))} in 7 days (+${U.number(sum(nf.slice(-14, -7)))} the week before)` : "")}
        ${growthKpi("Views, 7 days", w.views, b.views)}${growthKpi("Accounts reached, 7 days", w.reach, b.reach)}
        ${growthKpi("Profile visits, 7 days", w.profile_views, b.profile_views)}${growthKpi("Bio link taps, 7 days", w.website_clicks, b.website_clicks)}</div>`;
      if (nf.length) {
        html += growthBars("g-followers", `New followers per day, last ${nf.length} days`, nf.map((d) => ({
          value: d.value, label: shortDay(d.day), tip: `${shortDay(d.day)}: ${d.value} new followers` })),
        ["Day", "New followers"], (i, n) => `<tr><td>${esc(shortDay(nf[n].day))}</td><td>${U.number(nf[n].value)}</td></tr>`);
        html += `<p class="muted-text small-text">Instagram counts its days in Pacific time and reports new followers a day or two late.</p>`;
      }
      const posts = ig.recent || [];
      if (posts.length) {
        const cols = ["views", "reach", "saved", "saveRate", "shares", "avgWatchSeconds"];
        const best = Object.fromEntries(cols.map((c) => [c, Math.max(...posts.map((p) => (typeof p[c] === "number" ? p[c] : -1)))]));
        const cell = (p, c, text) => (typeof p[c] === "number" && p[c] === best[c] && best[c] > 0 ? `<strong class="growth-best" title="Best of these posts">${text}</strong>` : text);
        html += `<h3 class="sub-title">Last ${posts.length} posts <span class="growth-sub">the best of each column in bold</span></h3>
          <div class="table-scroll"><table class="history-table growth-posts">
          <thead><tr><th scope="col">Posted</th><th scope="col">Post</th><th scope="col">Views</th><th scope="col">Reach</th><th scope="col">Saves</th><th scope="col">Save rate</th><th scope="col">Shares</th><th scope="col">Avg watch</th><th scope="col">Likes</th><th scope="col">Comments</th></tr></thead>
          <tbody>${posts.map((p) => `<tr>
            <td>${esc(shortDay(String(p.at).slice(0, 10)))}</td>
            <td class="growth-post"><span class="muted-text">${esc(IG_KIND[p.kind] || p.kind)}</span> <a href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">${esc(p.caption || "(no caption)")}</a></td>
            <td>${cell(p, "views", p.views == null ? "–" : U.number(p.views))}</td><td>${cell(p, "reach", p.reach == null ? "–" : U.number(p.reach))}</td>
            <td>${cell(p, "saved", p.saved == null ? "–" : U.number(p.saved))}</td><td>${cell(p, "saveRate", p.saveRate == null ? "–" : `${p.saveRate}%`)}</td>
            <td>${cell(p, "shares", p.shares == null ? "–" : U.number(p.shares))}</td><td>${cell(p, "avgWatchSeconds", p.avgWatchSeconds == null ? "–" : `${p.avgWatchSeconds} s`)}</td>
            <td>${p.likes == null ? "–" : U.number(p.likes)}</td><td>${p.comments == null ? "–" : U.number(p.comments)}</td></tr>`).join("")}</tbody></table></div>
          <p class="muted-text small-text">Save rate: saves as a share of the accounts the post reached. Views and reach keep growing for days after a post goes up.</p>`;
      }
      if ((ig.problems || []).length) html += `<details class="growth-problems"><summary>${ig.problems.length} Instagram numbers could not be read</summary><ul>${ig.problems.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></details>`;
    }

    // Telegram
    html += `<h2 class="section-title">Telegram</h2>${problem(tg)}`;
    if (tg.channels) {
      html += `<div class="admin-kpis growth-kpis">${tg.channels.map((c) => growthKpi(c.channel, c.subscribers, null,
        c.problem ? `<span class="warn-text">${esc(c.problem)}</span>` : c.canPost ? "subscribers · the bot can post" : "subscribers · the bot cannot post")).join("")}</div>`;
      const cm = tg.comments || {};
      html += `<p>Comments under the posts in the last ${Math.round((cm.hours || 168) / 24)} days: <strong>${U.number(cm.total || 0)}</strong>,
        ${U.number(cm.answered || 0)} answered by the bot, ${U.number(cm.toSupport || 0)} sent to support. <span class="muted-text small-text">Kept since the site last restarted.</span></p>
        ${(cm.latest || []).length ? `<ul class="growth-comments">${cm.latest.map((c) => `<li><div class="feedback-meta">${esc(U.formatDate(new Date(c.at * 1000).toISOString()))} · ${esc(c.from || "")}${c.escalated ? " · sent to support" : ""}</div>
          <p>${esc(c.text)}</p>${c.reply ? `<p class="muted-text">Bot: ${esc(c.reply)}</p>` : ""}</li>`).join("")}</ul>` : ""}`;
    }
    body.innerHTML = html;
    bindGrowthBars(body);
  }

  /* ================================================================ click handling */
  function onClick(e) {
    const el = e.target.closest("[data-action]");
    if (!el) return false;
    const a = el.dataset.action;
    if (a === "signin") { login().then((ok) => ok && window.app && window.app.route()); return true; }
    if (a === "signout") { logout(); return true; }
    if (a === "single-pass") { billing().then((b) => chooseSinglePass(b, el.dataset.scope)).then((pick) => pick && buy("plan", pick)); return true; }
    if (a === "cancel-sub") { cancelRenewal(el.dataset.scope); return true; }
    if (a === "buy-plan") { buy("plan", el.dataset.scope ? { scope: el.dataset.scope, months: el.dataset.months } : {}); return true; }
    if (a === "examiner-reviews") { showReviews(el.dataset.id); return true; }
    if (a === "choose-examiner") {
      chooseExaminer(el.dataset.id, Number(el.dataset.submission) || null, el.dataset.kind === "speaking" ? "speaking" : "writing");
      return true;
    }
    if (a === "order-writing-check") { location.hash = `#/examiners?submission=${Number(el.dataset.submission)}`; return true; }
    if (a === "receipt") { showReceipt(Number(el.dataset.order)); return true; }
    return false;
  }

  /* ================================================================ receipts */
  const PAID_WITH = { payme: "Payme", click: "Click", manual: "Card transfer", dodo: "Card (Dodo)" };

  /** What a paid order bought: the amount, when, how, and what it opened. */
  function receiptHTML(o) {
    const u = o.unlocked || {};
    const unlocked = u.plan
      ? t("{pass}: {papers}, {from} to {to}", { pass: t(PASS_NAMES[u.plan.scope] || "Pass"), papers: ({ full: "every test", speaking: "every Speaking test", writing: "every Writing test", lr: "every Listening and Reading test" })[u.plan.scope || "full"], from: longDate(u.plan.startsAt), to: longDate(u.plan.endsAt) })
      : u.check
        ? `${t(u.check.kind === "speaking" ? "Speaking check" : "Writing check")} · <a href="#/check/${Number(u.check.id)}">${t("Open the check")}</a>`
        : esc(o.title);
    const row = (label, value) => `<tr><th scope="row">${label}</th><td>${value}</td></tr>`;
    return `<table class="receipt-table"><tbody>
      ${row(t("Order"), `#MX${Number(o.id)}`)}
      ${row(t("Item"), esc(o.title))}
      ${row(t("Amount"), esc(orderMoney(o)))}
      ${row(t("Paid on"), esc(longDate(o.paidAt || o.createdAt)))}
      ${row(t("Paid with"), esc(PAID_WITH[o.provider] || o.provider || "–"))}
      ${row(t("Unlocked"), u.plan ? esc(unlocked) : unlocked)}
    </tbody></table>
    <p class="muted-text small-text">${t("Keep this receipt. If something is wrong, write to us and quote the order number.")}</p>`;
  }

  async function showReceipt(orderId) {
    const { orders } = await U.api("/api/orders").catch(() => ({ orders: [] }));
    const order = (orders || []).find((o) => o.id === orderId);
    if (!order) return U.toast(t("Could not load this page. Check your connection and try again."), "warn");
    U.modal({ title: t("Receipt #MX{id}", { id: orderId }), bodyHTML: receiptHTML(order),
      buttons: [{ label: t("Close"), className: "btn-primary", value: true }] });
  }

  window.Account = {
    state, commerce, checks, refreshMe, primeMe, user, planActive, hasModule, role, goal, daysUntil, planEndingHTML, goalFormHTML, bindGoalForm, login, logout, paywall, buy, billing, money, onClick, renderAccountSlot, renderPricing, renderAccount, renderExaminers, renderCheck, renderExaminerDashboard, renderAdmin,
    setConfig(config) { state.config = config || {}; armGoogleWarmUp(); },
  };
})();
