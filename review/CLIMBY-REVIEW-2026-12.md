# Climby: full review, 6 Dec 2026

Commit `775f26e` (v1.1.0). Read-only review: no code, config or dependencies were changed.
Paths are relative to `Documents/project/` unless they start with `../../` (repo root),
`.github/` or `review/`.

How it was done: the automated tools listed in the Appendix, then a manual read in four
parallel passes (authentication and per-route authorization; inputs, headers, XSS,
Electron, CI and privacy; frontend and accessibility with Playwright, axe-core and
Lighthouse; prior-audit verification and product gaps). Each pass proved what it could
with scripts kept outside the repo. I re-checked the headline claims of each pass against
the code myself: the role switch, the markdown escaping, the JWT guard, the phone wipe,
the offline list wipe, the live-region H1 and the absence of `aria-invalid`.

---

## 1. Executive summary

Climby is in better shape than most solo projects. There is **no horizontal IDOR**: every
route with an id filters by the caller. Codes, bcrypt, the Google sign-in, upload limits
and Electron isolation are done properly. The test suite passes (571 tests, 0 failed),
and nearly all of November's fixes are really in the code. The risks that remain are
about **trust in who a user says they are** (role and age are self-declared), **child-safety
surfaces** (no report or unblock; under-14 approval cannot work in production), **one
renderer bug** that lets an AI answer inject attributes, and **the release pipeline**.

**Fix first:**
1. **SEC-01.** Anyone can switch role at any time, and age in Friends is self-typed, so an adult can become a "15-year-old student".
2. **PRI-01 + GAP-01.** Under-14 Friends approval is impossible in production (needs SMS, which is not set up; re-entering a phone wipes verification). There is no report-a-user, no unblock and no in-app contact.
3. **SEC-02 + SEC-08.** The markdown renderer lets an AI answer inject attributes (`style=`, `onerror=`), and pdf.js 3.11 runs with eval on (CVE-2024-4367).
4. **GAP-02.** No database backup has ever been scheduled.
5. **SEC-06 + SEC-10.** The release job runs `npm ci` next to a write token, and the auto-updater checks no signature; Electron 43 is below the patched 43.8.x.

**Scores (1–10):**

| Area | Score | Reason |
|---|---|---|
| Security | **6** | Solid auth basics and no IDOR, but self-assigned roles, a renderer injection, a broad CSP and in-memory limits |
| Privacy | **5** | Good minimisation (parents see numbers only), but the photo is shared without asking, there is no retention sweep, and the policy is out of step with the code |
| Frontend polish | **6** | A coherent look with excellent reduced-motion coverage, but a 4.5 MB first load, layout collisions in Friends and a regressed offline wipe |
| Accessibility | **5** | Good keyboard flow and reflow, but unnamed checkboxes, unannounced errors, a rotating live H1 and light-theme contrast failures |
| Completeness | **6** | The core loop works, but the safety surfaces, backups, monitoring and JS tests are missing |

---

## 2. Findings table

Severity: Critical, High, Medium, Low, Info. Effort: S (≤ half a day), M (1–3 days), L (> 3 days).
Sorted by severity, then effort. There are no Critical findings.

| ID | Area | Title | Sev | Eff | Evidence | Why it matters | Proposed fix |
|---|---|---|---|---|---|---|---|
| PRI-01 | Privacy/child safety | Under-14 Friends approval cannot happen in prod; changing phone wipes "real parent" status | High | S | `auth.py:602-606` clears `is_phone_verified` and commits before the SMS; `sms_service.py:12-14` raises without Twilio; `auth.py:481-484` says SMS is not configured on Render; `crew.py:604-607` needs an SMS-verified parent | A promised feature is dead for grades 1–7, and a verified parent loses their status by retyping a number | Keep a `pending_phone` until the code is verified; configure SMS or another parent check (§3.1) |
| PRI-02 | Privacy | Profile photo is uploaded to Friends without asking; the policy contradicts itself | High | S | `frontend/crew.js:821,851-856,896-897`; `site/privacy.html:93` vs `:50` | A child's face is shared with other children without a choice; U10 was only half fixed | "Show my photo to friends" switch, off by default; fix the policy |
| SEC-01 | Security/AuthZ | Role can be changed at any time; Friends age is self-declared, with no age-gap rule | High | M | `auth.py:713-734` (any role, 10/hour); `crew.py:80,85,262-297`; PoC: student → teacher creates a class (200); parent → student aged 15 gets `needs: None` | Adults can reach children in Friends by exact username; the "teacher" role carries no trust | Role chosen once, then via support; an age-gap rule on requests (§3.1) |
| UI-01 | Frontend | Offline: one failed action empties the whole Homework list (regression of U4) | High | S | `frontend/checklist.js:341-346` → `render()` re-fetches and fails offline → `showListError`; `review/screenshots/offline-add-task-1440-light-en.png` | The student sees their list vanish under "Climby keeps working offline" | Re-render from `lastTasks` without fetching (§3.2) |
| UI-02 | Frontend | Friends headline collides with the points pill and is clipped at 390 px | High | S | `review/screenshots/friends-with-request-1440-light-en.png`, `friends-long-name-390-dark-bg.png`, `friends-guest-1440-light-en.png` | The first impression of the social screen looks broken | Pill in normal flow; headline at most 2 lines with `clamp()` and `text-wrap: balance` |
| UI-04 | Frontend | Done & dusted deletes tasks and saved chats with one click, no undo | High | S | `frontend/history.js:170-174, 250-254`, a 30×30 "×" | One stray tap loses a saved explanation for good; Homework already has Undo | Hide the row, show an Undo toast, send the DELETE when the toast expires (§3.2) |
| A11Y-01 | Accessibility | Friends H1 rotates every 5.2 s inside `aria-live` | High | S | `frontend/crew.js:179` (`<h1 … aria-live="polite">`), `crew.js:379` `setInterval(5200)`; keeps rotating with reduced motion on | Screen readers announce it forever; the page heading itself changes | Static H1; rotating line in a non-live `<p>` that pauses on focus or with reduced motion |
| A11Y-02 | Accessibility | Form errors are not announced or linked to fields | High | S | `index.html:245` `#authError` has no role; 0 uses of `aria-invalid` or `aria-describedby` in `frontend/` (grep) | Blind and low-vision users don't know why sign-in failed | `role="alert"`, `aria-invalid`, `aria-describedby`, focus the first invalid field (§3.3) |
| A11Y-03 | Accessibility | Task checkboxes and the Focus toggle have no accessible name | High | S | axe `label` (critical), 32 nodes; `#focusEnableToggle` | The most frequent action reads "checkbox, not checked" | `aria-labelledby` pointing at the task title; `role="switch"` and a label |
| A11Y-04 | Accessibility | Light-theme contrast failures | High | S | axe: subject pill `#8250df` on `#f3eefc` = 4.43:1 at 12 px; error `#ef4444` on white = 3.76:1 | Fails 1.4.3; contradicts the 15 Nov "no contrast failures" | Pill `#6e3fd1`, error `#b91c1c`, warning `#9a5b00` |
| UI-03 | Performance | Welcome screen loads ~4.5–5.9 MB and compiles OpenCV before sign-in | High | M | Lighthouse mobile: Performance 0.60, LCP 24.9 s, TTI 25.3 s; `index.html:1492` (opencv.js 2.39 MB), `:58` + `ai-activity.js:19-24` (1.1 MB webm), `:1509` face-api; three copies of a 111 KB logo | School wifi and cheap phones; most sessions never open the camera | Lazy-load OpenCV and face-api, `preload="none"` on the video, one 128 px and one 256 px logo (§3.2) |
| GAP-01 | Child safety | No report-a-user, no unblock, no in-app contact or support | High | M | No report or unblock route in `crew.py:200-568`; `grep -i unblock` → nothing; `site/terms.html:47` "write to us"; `crew.py:296` "write to support" with no link; Settings (`index.html:718-750`) and the menu (`desktop/main.js:243-258`) have no contact | A social feature for minors with no reporting path; stores and DSA minors guidance expect one | `/crew/report` that emails you, a Report action on the friend card, a blocked list with Unblock, Help & contact in Settings |
| GAP-02 | Operations | No database backup or restore drill | High | M | No `pg_dump` anywhere in the repo; `docs/baza-danni.md:8,100` records a suspended DB that could not be dumped | One Neon incident loses every child's history | Nightly Action: `pg_dump`, encrypt, keep 14 (§3.4) |
| SEC-02 | Security/XSS | The AI-answer renderer allows attribute injection | Med | S | `frontend/markdown.js:10` `esc` doesn't escape `"`/`'`; fixed token `climbymath<N>end` (`:15`) restored after DOMPurify (`:22`). Reproduced with the bundled marked 15.0.12 + DOMPurify 3.2.4: `<img src="$x"onerror="alert(1)//$">`, `<a href="$y"style="position:fixed;inset:0;opacity:0$">`. Sinks: `chat.js:256`, `tutor.js:63`, `history.js:219` (stored) | The answer can be steered by a photographed page or a web result. Script is stopped only by the CSP; `style=` passes, so an invisible full-window link → `shell.openExternal` | Random nonce in the token and escape quotes, or restore only in text nodes (§3.1) |
| SEC-03 | Security/AuthN | Reverse pre-sign-up takeover (F4 is half fixed) | Med | S | `auth.py:379-417` lets the last registrant set the password; `verify_email` checks only the code (`:459-487`); PoC: after the victim verifies, the attacker's password logs in (200) | A classmate within the 15-minute window gets into the account | Require the password together with the code at verification; purge unverified rows |
| SEC-04 | Security/AuthN | Anyone can lock a child's password reset and email verification | Med | S | `auth.py:214-262, 672-697`, lock is per account; PoC: 5 wrong codes → the owner's correct code is refused (400) | Two IPs keep a reset blocked permanently (DoS) | Burn the code, not the account; cap codes issued per account per hour, in the DB |
| SEC-05 | Security | Login limited per IP only; all rate limits and TTS caps live in process memory | Med | M | `auth.py:562`; `rate_limit.py:6-19`; `tts.py:99-105`; comments say Render runs several workers | Limits scale with the worker count and reset on deploy; usernames are public in Friends | Per-account failed-login counter in the DB (reuse `CodeAttempt`); limiter in Postgres or Redis |
| SEC-06 | Supply chain | Release job's write token is on disk during `npm ci`; updates are not signature-checked | Med | M | `.github/workflows/linux-release.yml:21-22,28,39`; `actions/checkout` persists credentials; `desktop/package.json` has no `publisherName` or cert; `updater.js` `autoInstallOnAppQuit` | One malicious npm package could `--clobber` the release and every copy installs it on quit | Split build (read-only, `--ignore-scripts`, `persist-credentials: false`) and attach (write, no npm); sign Windows |
| SEC-07 | Security/CSP | CSP allows all of `cdn.jsdelivr.net` plus `'unsafe-eval'` | Med | S | `frontend/index.html:26-28` | jsDelivr serves any npm or GitHub file, a known CSP bypass | List exact file URLs; later, OpenCV in a Worker so the page can drop `unsafe-eval` |
| SEC-08 | Security | pdf.js 3.11.174 with eval enabled (CVE-2024-4367) | Med | S | `frontend/papers.js:14-15,157` `getDocument({url})` | A crafted PDF runs JS inside `app://climby` (needs mon.bg or the cache compromised) | `getDocument({ url, isEvalSupported: false })` now; pdfjs-dist ≥ 4.2.67 later |
| SEC-09 | Security/CORS | `allow_origins=["*"]` with all methods and headers | Med | S | `server.py:190-198`; semgrep `wildcard-cors` | Any site a child visits can spend guest AI calls and trigger emails from the child's IP | Allowlist `app://climby` plus localhost outside production (§3.1) |
| SEC-10 | Dependencies | Electron 43.4 below the patched 43.8.x; build chain has a critical (cross-spawn) and several highs | Med | S | `npm audit` (Appendix): electron **high, direct**; cross-spawn critical, tar, undici, xmldom, js-yaml, brace-expansion, fast-uri high (transitive, build-time) | Electron is the runtime that renders children's data; the rest touches the release build | `npm i electron@^43.8` then `npm audit fix`; re-run the smoke and pagecheck |
| PRI-03 | Privacy | Consent for under-14s is a single checkbox; age is never checked against grade | Med | M | `auth.py:352`; `crew.py:46,288-297` (any age 6–20 accepted, set once, no correction path) | Lawyer question: is this verifiable parental consent for AI processing? | Linked parent confirms or corrects the birth year from Family; see §5 |
| PRI-04 | Privacy | More reaches Anthropic than the policy says; web search is not disclosed | Med | S | `server.py:296` (12 turns × 4000 chars), `relay.py:121` (grade), `server.py:703-785` (memory, on by default), `relay.py:150` (web search) | The processor line says "photo and question" | List chat history, grade, memory, page text and search queries; disclose web search |
| PRI-05 | Privacy | Public text out of date: phone "required", Haiku tutor, ages 12–18, all papers | Med | S | `site/privacy.html:22,31,76`; `../../README.md:7,87`; `README.md` "Haiku 4.5"; `store-listing.md:36-38,73-75`; phone optional at `schemas.py:43-46` | The policy must describe what the code does | One pass over the policy, both READMEs and the listing |
| PRI-06 | Privacy | Nothing is ever purged: unverified users, expired codes, invites, inactive accounts | Med | S | `auth.py:379-408` reuses but never deletes; codes and invites removed only on account deletion (`account.py:274,280`) | An abandoned sign-up keeps a child's email, name and phone forever, and the child can't log in to delete it | Sweep on the way past, like `_sweep_guest_briefs`; state the rule in the policy |
| PRI-07 | Privacy/legal | Both READMEs say the camera "counts attention" | Med | S | `README.md:131`, `../../README.md:129` | EU AI Act Art. 5(1)(f) is the top risk named in your own research; the app copy is already correct | "It checks whether someone is at the desk, not attention or emotion." |
| GAP-03 | Operations | `print` logging, no error tracking, frontend errors never reported | Med | M | 41 `print(` in app modules, no `logging`; `climby-health.yml` checks liveness only | Failures in production stay invisible (F8 and F10 are "plausible" for this reason) | `logging` with JSON lines; Sentry (or similar) on backend and frontend, with PII scrubbing |
| GAP-04 | CI | Tests run only on backend pushes to `main`; no PR trigger; frontend checks skipped | Med | S | `.github/workflows/deploy-backend.yml` path filters; `test_frontend_checks.py` (114 tests) never runs on frontend pushes | A frontend change ships untested | `ci.yml` on `pull_request` and every push, no path filter |
| GAP-05 | Tests | No JS tests; OAuth routes, `/tts`, `tasks.py`, `scans.py` barely tested; nothing runs on Postgres | Med | M | No `*.test.js`; `test_oauth.py:64-97` only covers `sign_in_with_claims`; `tasks.py`/`scans.py` covered only by `test_smoke.py:103-117` | SEC-02, U1, U2, U6 and UI-01 are all pure-JS bugs | `node --test` over `markdown.js`, `mirror.js`, `net.js`, `checklist.js`; route tests; a Postgres service job |
| GAP-06 | Release | Windows build manual and unsigned; Store publisher placeholder; no store screenshots | Med | M | `desktop/package.json:69-75,87` (`CN=0000…`); `desktop/RELEASE.md` §3 uses a classic `repo` PAT locally; `docs/store/` missing | Blue SmartScreen warning; a leaked PAT can push to every copy | Windows release workflow on tag with `GITHUB_TOKEN`; signing; Partner Center account |
| GAP-07 | Product | Two streak algorithms still exist (U6 partial) | Med | S | `frontend/focus.js:117-135` vs `mirror.js:49-61` | Focus and Home can show different streaks | Focus uses `Mirror.streakOf` (`mirror.js:279`) |
| GAP-12 | Cost | Guests share the one global AI budget (B6, still open) | Med | S | `usage.py:75-97` | A few IPs can exhaust the day for every signed-in student | Your decision (§5) |
| UI-05 | Frontend | "Mark all done" uses native `confirm()` and has no undo | Med | S | `frontend/checklist.js:386` | Feels like a cheat button that also awards points | `InlineConfirm` plus Undo; show only when ≥ 3 tasks are open |
| UI-06 | Frontend | Settings side-nav highlights two items at once | Med | S | `frontend/appearance.js:249` scroll-spy; `review/screenshots/settings-setAppearance-1440-dark-bg.png` | Confusing navigation | Remove the scroll-spy; set `aria-current` on the shown item only |
| UI-07 | Frontend | Mobile home: first action below a 90-word note; "Your phone" offered on a phone | Med | S | `i18n.js:1176`; `review/screenshots/home-new-student-390-light-en.png` | Children won't read 90 words | One-sentence note plus "More"; hide `#entryPhoneBtn` on touch |
| UI-08 / A11Y-07 | Frontend/a11y | Without a camera, no visible upload button | Med | S | `review/screenshots/scanner-no-camera-1440-light-en.png`; `#noCameraUploadBtn` (`index.html:1088`) not shown | Many school PCs have no webcam; paste and drag-drop are invisible and not keyboard-friendly | Turn the greyed card into "Choose a photo from this computer" |
| UI-09 | Frontend | Sign-up and login errors sit far below the fields | Med | S | `review/screenshots/signup-inline-validation-1440-light-en.png` | Error is below the fold; the field gets no error style | Error above the submit button; focus and style the field |
| UI-10 | Frontend | Login shows two explainer boxes, one of them encryption legalese | Med | S | `i18n.js:1232`; `review/screenshots/login-1440-light-en.png` | The users include 6-year-olds | One-line "How we protect your data" link |
| UI-11 | Frontend | Focus copy contradicts itself about the face check; sessions unsorted | Med | S | `i18n.js:1826` vs the card text; `review/screenshots/focus-1440-light-en.png` | Trust and clarity | "A quiet timer. Camera optional." Disclaimer once; sort newest first |
| UI-12 | Frontend | Bulgarian letter forms in headings only ("Марти" looks like "Mapmu") | Med | S | `review/screenshots/settings-accountRows-1440-dark-bg.png`, `home-climbai-390-dark-bg.png` | The child's own name looks misspelt; harder for young readers | `font-feature-settings: "locl" 0` on headings, or match Inter |
| UI-13 | Emotional design | Zeros everywhere; the guest preview reads as a leaderboard with LIVE badges | Med | M | `review/screenshots/friends-guest-1440-light-en.png`; new user sees "0" four times | Your own research says no "who is ahead" and no loss framing | Hide zero counters; no numbers in the preview; don't order by points |
| UI-14 | Frontend | Floating ClimbAI button covers content on mobile and sits above overlays | Med | S | `review/screenshots/homework-long-bulgarian-word-390-dark-bg.png`, `sidebar-open-long-name-390-light-en.png` | Hides the delete × and task text | Bottom padding with `env(safe-area-inset-bottom)`; hide it while overlays are open |
| UI-15 | Frontend | Two toasts stack after a delete | Med | S | `homework-reminders.js:111`; `review/screenshots/homework-delete-undo-toast-390-dark-en.png` | The Undo toast is covered | One toast at a time; offer the reminder after an add |
| UI-16 | Frontend | Parents and teachers land on the student scanner; Family and Class are buried in Settings | Med | M | `review/screenshots/parent-home-1440-light-en.png`, `teacher-class-1440-light-en.png`; "Overdue" in red | Wrong home for two of three roles; red invites punishment | Role-based home and a sidebar item; neutral Overdue |
| A11Y-05 | Accessibility | Entry dialog unnamed; chat panel falsely `aria-modal` | Med | S | axe `aria-dialog-name` on `#entryGate`; `dialog.js:13,48` | Screen-reader confusion | Label the entry dialog; drop `aria-modal` and the trap on chat (keep Esc) |
| A11Y-06 | Accessibility | Scanner crop corners are drag-only and all named "Corner" | Med | M | `index.html:1124-1127`, `scanner.js:618-650` | WCAG 2.5.7 and 2.1.1 | Distinct names; arrow keys move them |
| A11Y-08 | Accessibility | Screen changes not announced; no skip link; no `aria-current` | Med | S | `nav.js:22`; `document.title` never changes | Screen-reader users don't know the screen changed | `aria-current="page"`, title per screen, focus the H1, skip link |
| A11Y-09 | Accessibility | Focus lost after delete; Undo toast unreachable | Med | S | `toast.js:13-20` (region created with the first message; pauses on hover only) | Keyboard users can't undo | Region at startup; focus the next task; pause on focus |
| A11Y-10 | Accessibility | Small touch targets | Med | S | Measured at 390 px: "Split into steps" 103×15 (< 24, fails 2.5.8); 30 of 44 Homework controls < 44 px | Children and motor control | 44 px minimum or an enlarged hit area on touch |
| A11Y-11 | Accessibility | ARIA misuse | Med | S | axe: `aria-pressed` on 6 `<select>`s; `#paperExams` missing required children; bubble name mismatch | Wrong announcements | Remove `aria-pressed`; `role="group"`; names start with the visible text |
| SEC-11 | Security/AuthN | Google-only account: a stolen session sets a password without re-auth | Low | S | `account.py:66-71`, `auth.py:753-756`; PoC 200 | The attacker locks the owner out and keeps access | Fresh email code first |
| SEC-12 | Security/AuthN | No logout or "sign out everywhere"; 30-day tokens in localStorage | Low | S | `security.py:78`; `frontend/auth.js:35` | A lost laptop stays signed in for a month | `POST /auth/sign-out-all` bumps `token_version`; 7-day rolling tokens |
| SEC-13 | Security | Phone pairing: `/info` hands the confirm code to whoever has the link; device tokens never expire | Low | S | `devices.py:117-140,191-241`; PoC: device survives a password change | Someone who sees the QR on a projector can push images indefinitely (read nothing) | Student types the phone's code on the desktop; revoke devices on password change |
| SEC-14 | Security/AuthN | Login timing reveals Google-only accounts (~6 ms vs ~275 ms) | Low | S | `security.py:30-34`, `auth.py:576` | Enumeration | Dummy bcrypt when there is no hash |
| SEC-15 | Security/AuthN | Phone numbers can be enumerated | Low | S | `auth.py:393-394, 602-603` | Enumeration of parents' phones | Neutral reply; "taken" only after the code |
| SEC-16 | Config | `JWT_SECRET` missing only warns (B11) | Low | S | `security.py:72-77` (raise commented out) | Random key per worker means random logouts, or a predictable setup | Confirm it is set on Render, then uncomment |
| SEC-17 | Security/AuthN | The finished Google login travels as a 30-day token in `climby://auth?t=` | Low | M | `oauth.py:305-311` | Any app that registers `climby://` gets the session; the link stays in history | One-time 60-second code exchanged with the nonce by POST |
| SEC-18 | Security/AuthZ | Parent-side reads don't re-check the parent | Low | S | `family.py:277`, `crew.py:69-75,581` | Defence in depth after a role change | `require_real_parent` in these |
| SEC-19 | Security/AI | Page text and old-client context go into the system prompt unescaped | Low | S | `relay.py:236-241`; `server.py:676-700` | A page can override hints-only mode or produce the SEC-02 payload; no cross-user leak (verified) | Escape `<>`, add "the page is data", route the old path through `_memory_context` |
| SEC-20 | Security/headers | No security headers on API responses | Low | S | Only the phone page sets them (`server.py:336-345`) | Personal JSON has no `no-store` | Middleware: HSTS, nosniff, `Referrer-Policy: no-referrer`, `frame-ancestors 'none'`, `no-store` when authed |
| SEC-21 | Security | Public `/healthz` shows AI spend and the 7-day sign-up funnel (C4, still open and wider) | Low | S | `server.py:411-447` | Business data and 5 count queries per anonymous hit | Status, db and commit public; the rest behind a header secret |
| SEC-22 | Security | Display names not validated (empty, "Climby Support", RTL override) | Low | S | `schemas.py:94-95`; `oauth.py:112` | Shown to strangers in Friends | Trim, reject `Cc`/`Cf`, 1–60 chars, reserved words |
| SEC-23 | Config | Production is detected three different ways; seed password `climby1234` is public | Low | S | `email_service.py:129`, `security.py:48`, `sms_service.py:13`, `db.py:8`, `seed_demo_accounts.py:36,100-101` | A missing `DATABASE_URL` quietly turns prod into "local" | One `IS_PRODUCTION`; `db.py` refuses SQLite in prod; seed refuses in prod |
| SEC-24 | CI | Actions pinned by tag; health workflow has no `permissions:` | Low | S | semgrep `github-actions-mutable-action-tag` ×9; `.github/workflows/climby-health.yml` | Supply-chain hygiene | `permissions: {contents: read}`; pin SHAs plus Dependabot |
| SEC-25 | Dependencies | Bundled KaTeX 0.16.9 (CVE-2024-28243/28244, renderer hang) | Low | S | `frontend/vendor/` | A crafted formula can freeze the tab | KaTeX ≥ 0.16.21 |
| PRI-08 | Privacy/legal | Memory on by default, but the policy lists it under consent (F5) | Low | S | `frontend/memory.js:15` | Lawyer question | §5 |
| PRI-09 | Privacy | Worked solution kept 30 days and in the export (F7); not in the policy | Low | S | `account.py:176-181`, `models.py:235` | Mid-problem answer leak; undisclosed | §5 |
| PRI-10 | Privacy | Export omits sharing switches, approver identity, device `last_seen_at`, pending invites | Low | S | `account.py:147-195` | GDPR access completeness | Add them |
| PRI-11 | Privacy | A deleted user's id survives in friends' cheer refs | Low | S | `holds.py:192`, `account.py:290` | Deletion incomplete | Rewrite refs to `deleted:` on delete |
| PRI-12 | Privacy/UX | Deletion has no grace period and no parent path | Low | M | `account.py:237`; `privacy.html:102` (email only) | A child deletes by accident; a parent can't act | 7-day soft delete; a request form for parents |
| GAP-08 | Product | Cancel doesn't stop server spend; streaming not started | Low | M | `tutor.js:120-125` vs `server.py:1063-1081` | Cost and wait time | SSE streaming (Nov review §2.1) |
| GAP-09 | Product | Leftover small bugs | Low | S | `checklist.js:533` (UUID "newest"), `papers.js:173` race, `schemas.py:95,229` empty names and tasks, `oauth.py:117-135` IntegrityError, English-only updater and menu, Bulgarian validation messages for English users (`schemas.py:48,61-63`) | Paper cuts | Each a few lines |
| GAP-10 | Product | Missing settings: friend-request notifications, blocked list, reduce-motion and sound switches, settings search | Low | M | `plan-2026-10-social.md:261-268` | — | Add with GAP-01 |
| UI-17 | Frontend | Offline banner is alarm-red and shifts the layout | Low | S | `review/screenshots/offline-banner-homework-1440-light-en.png` | Alarming for a normal state | Fixed neutral chip |
| UI-18 | Performance | SW caches 3.8 MB of video it can never serve; no network timeout; offline page BG-only | Low | S | `sw.js:109-112` vs `:146-149` (Range skipped); `:130-134` | Wasted storage; a stalled network hangs the app | Drop the videos from the cache; 3 s timeout; bilingual offline page |
| UI-19 | Motion | Endless shimmer on the ClimbAI title (9 s) and pulse on the AI button (3.2 s) | Low | S | `climby-ai-wave`, `climby-halo` in `style.css` | Distraction for ADHD users, Climby's second audience | Run once on load, then stop |
| UI-20 | Emotional design | Sounds on by default | Low | S | `holds-fx.js:31` | A classroom surprise | Off by default; ask at the first celebration |
| UI-21 | Frontend | "Change password" styled as a destructive red button | Low | S | `review/screenshots/settings-accountRows-1440-light-en.png` | Louder than Delete | Secondary style |
| UI-22 | Frontend | Purple (reserved for AI) used for Overdue; due chips inconsistent | Low | S | `index.html:776-778` | Breaks the colour language | Amber overdue; one chip style |
| UI-23 | Frontend | Onboarding: uneven buttons; 4 dots vs "3 questions left" | Low | S | `review/screenshots/onboarding-dialog-1440-light-en.png` | Polish | Three equal rows; matching count |
| UI-24 | Frontend | The AI error has no Retry | Low | S | `review/screenshots/chat-panel-ai-error-1440-light-en.png` | Retyping a question | "Try again" resends |
| UI-25 | Frontend | Busy button label ~1.8:1 during a cold start | Low | S | `review/screenshots/login-cold-server-waking-390-dark-en.png` | Unreadable exactly when the user is waiting | Full-contrast label plus spinner and `aria-busy` |
| UI-26 | Frontend | No branded 404 | Low | S | `review/screenshots/404-static-path-1440-light-en.png` | Polish | Bilingual `404.html` |
| A11Y-12 | Accessibility | Weak focus ring on some text inputs | Low | S | `style.css:804,1434,1670,3179,4958`; `crew.css:411,520,526` | Low visibility | One shared `:focus-visible` outline |
| A11Y-13 | Accessibility | Thin heading structure; hidden `<main>`s via a class | Low | S | Homework and Done & dusted have only an H1 | Navigation by headings | H2s; the `hidden` attribute |
| A11Y-16 | Accessibility | Dyslexia and young readers: 60–90-word notes, heavy italic gradient headings | Low | M | Help notes; `crew.css` | Readability for grades 1–4 | ~20-word first-visit copy by grade; the easy-reading setting switches fonts |
| SEC-26 | Electron | Fuses unset; `resources/frontend` outside asar; camera permission handler doesn't check origin | Info | S | `desktop/main.js`, `desktop/package.json` | Hardening | `afterPack` fuses; check `app://` in the handler |
| SEC-27 | Tooling | bandit B608 and semgrep `avoid-sqlalchemy-text` in `migrations.py` | Info | — | `migrations.py:556-576` | **False positive**: only fixed table and column names are interpolated; values are bound | None (optionally a `# nosec` with a reason) |
| GAP-11 | Product | Groups always `[]`; points can't be spent | Info | — | `crew.py:246`; `holds.py` | Keep them out of Store copy | — |
| GAP-13 | Housekeeping | Stale passlib comment; `.python-version` 3.12 while the suite also passes on 3.13 | Info | S | `.github/workflows/deploy-backend.yml:20` | — | — |
| UI-27–29, A11Y-14, A11Y-15 | — | Delight ideas, spacing, assets, reflow, camera alternatives | Info | — | See §3.2 and §3.3 | — | — |

---

## 3. Detail by phase

### Phase 0: orientation

**Architecture.**
- `server.py` is the FastAPI app: CORS, the body-size brake, `/ask`, `/read`, `/healthz`, the phone pages `/p/{secret}` and `/phone`, `/ai/memory`. It mounts these routers: `auth`, `oauth`, `account`, `family`, `classes`, `crew`, `activity`, `tasks`, `scans`, `devices`, `focus_sessions`, `papers`, `planner` and `tts`.
- Prompts live in `prompts.py`. The Anthropic tutor and page reader live in `relay.py`; it uses an Opus advisor and server-side web search for signed-in users only.
- Data goes through SQLAlchemy into Neon Postgres in production and SQLite locally, with hand-written `migrations.py` run at start-up.
- **Auth.** Email or username with bcrypt, 6-digit email and SMS codes, and Google sign-in (state cookie, app nonce). The JWT is HS256, lasts 30 days, carries `token_version`, and sits in localStorage or sessionStorage.
- **Roles.** Student, parent and teacher. A parent needs a verified phone to link or approve. Friends needs a student and, under 14, a parent's approval.
- **Frontend.** Vanilla JS with no build step, served as `app://climby` inside Electron. `sw.js` uses network-first with a cache fallback.
- **Electron.** Context isolation, sandbox, a narrow preload, and electron-updater from GitHub Releases.
- **Phone pairing.** The desktop makes a 256-bit, 10-minute, single-use secret. The phone opens `/p/{secret}`, claims a device token and uploads photos into the owner's queue. The desktop polls the queue, and each photo is deleted once read.

**Trust boundaries.**
1. App or browser → API, using a Bearer token.
2. Phone → API, using a device token.
3. API → Postgres.
4. API → Anthropic (prompts with the child's study data), Azure Speech (answer text), Resend (email), Twilio (SMS) and Google (OAuth).
5. App → jsDelivr (OpenCV, face-api, pdf.js and the face model weights).
6. App → mon.bg PDFs, through the server.
7. GitHub Actions → Render (deploy hook) and → GitHub Releases, which reach every installed app through the updater.

**Tests.** `python -m pytest -q` gave **571 passed, 0 failed**, with 503 warnings (sqlite date-adapter deprecation), in 287 s on Python 3.13.18.

### Phase 1: security

#### Authentication checklist

| Item | Verdict | Evidence |
|---|---|---|
| bcrypt cost 12; 72-byte cut handled | pass | `security.py:17-27` |
| Common-password check on register, reset, change and set | pass (list has 2,087 entries; the comment says 10k) | `schemas.py:51-63,91`; `account.py:44-49` |
| Minimum length 8 | pass | `schemas.py:58-60` |
| Login rate limit | **partial**: 20 per 15 min per IP, in memory, nothing per account (SEC-05) | `auth.py:562` |
| Register rate limit | pass: 40 an hour per IP, in memory | `auth.py:348` |
| Enumeration by message (email) | pass | `auth.py:372-398` and the others |
| Enumeration by timing, unknown address | pass: dummy bcrypt | `auth.py:574` |
| Enumeration, Google-only accounts and phone numbers | **fail** (SEC-14, SEC-15) | — |
| Codes: 6 digits from `secrets`, bcrypt-hashed, 15 min, single use, old ones invalidated | pass | `security.py:118`; `auth.py:177-247` |
| Code brute-force lockout (DB-backed) | pass | `auth.py:90,254-260` |
| Code lockout as DoS | **fail** (SEC-04) | — |
| JWT HS256 pinned; `token_version` enforced | pass | `security.py:162`; `auth.py:136-150` |
| Token lifetime and logout | **fail**: 30 days, no refresh, no server-side logout (SEC-12) | — |
| Google `state`, app nonce, fixed redirect URI, `email_verified` | pass | `oauth.py:98,148,232-309` |
| PKCE and OIDC nonce | n/a: server-side confidential client | `oauth.py:53-61,255-273` |
| Codes and emails in logs | pass: masked; development only | `email_service.py:119-132`; `sms_service.py:12-17` |

#### Authorization table (every route)

Auth: Y = signed in, opt = optional, Dev = phone device token, N = none.

| Route | Method | Auth | Ownership | Role | Verdict |
|---|---|---|---|---|---|
| /auth/username-check | GET | N | – | – | ok |
| /auth/register | POST | N | unverified-row logic | role chosen freely | SEC-03, SEC-15 |
| /auth/verify-email | POST | N | email + code | – | SEC-03 |
| /auth/verify-registration-phone, /auth/resend-registration-phone, /auth/resend-code | POST | N | email + code | – | ok |
| /auth/login | POST | N | – | – | SEC-05, SEC-14 |
| /auth/me | GET | Y | self | – | ok |
| /auth/phone | POST | Y | self | – | PRI-01, SEC-15 |
| /auth/verify-phone | POST | Y | self | – | ok |
| /auth/forgot-password | POST | N | – | – | ok (feeds SEC-04) |
| /auth/reset-password | POST | N | contact + code | – | SEC-04 |
| **/auth/role** | POST | Y | self | **none; changeable at any time** | **SEC-01** |
| /auth/set-password | POST | Y | self, only if no password yet | – | SEC-11 |
| /auth/providers, /auth/google/start | GET | N | – | – | ok |
| /auth/google/callback | GET | N | state cookie | – | ok; SEC-17 |
| /account/password | POST | Y | self | – | SEC-11 |
| /account/profile | PATCH | Y | self; whitelisted fields | – | ok |
| /account/export | GET | Y | self | – | ok (PRI-10) |
| /account | DELETE | Y | self + password or typing "DELETE" | – | ok |
| /activity | GET | Y | `user_id` | – | ok |
| /tasks, /tasks/{id} | GET, POST, PATCH, DELETE | Y | id + `user_id` | – | ok |
| /scans, /scans/{id} | GET, DELETE | Y | id + `user_id` | – | ok |
| /focus | GET, POST | Y | self; duration capped by server time | – | ok |
| /family/invite | POST | Y | self | any role | ok |
| /family/link | POST | Y | one-time code, 48 h, single use | parent + verified phone | ok |
| /family/students | GET | Y | parent = self | not re-checked | SEC-18 |
| /family/students/{id}, /family/parents, /family/parents/{id} | GET, DELETE | Y | link involves self | – | ok |
| /classes | POST | Y | – | teacher, but self-assigned | SEC-01 |
| /classes | GET | Y | teacher = self | teacher | ok |
| /classes/join, /classes/mine, /classes/mine/{id} | POST, GET, DELETE | Y | code; member = self | – | ok |
| /classes/{cid}/students/{sid}, /classes/{id} | DELETE | Y | teacher = self | teacher | ok |
| /crew, /crew/holds | GET | Y | self; friends minus blocked; strangers see no photo or stats | student | ok |
| /crew/profile | POST | Y | self; birth date set once | student | SEC-01 (self-declared age) |
| /crew/avatar | POST, DELETE | Y | self | – | ok (PRI-02 is client-side) |
| /crew/search | GET | Y | exact username; blocks filtered | Friends set up | ok |
| /crew/requests, /requests/accept, /requests/decline, /unfriend, /block, /cheer | POST | Y | pair involves self; block and friend checks | Friends set up | ok |
| /crew/live, /crew/sharing, /crew/break | POST | Y | self | – | ok |
| /crew/approvals | GET | Y | own links | not re-checked | SEC-18 |
| /crew/approvals | POST | Y | linked to the child | parent + verified phone | ok |
| /devices/pair | POST | Y | self | – | ok |
| /devices/pair/{secret}/info | GET | N | 256-bit secret | – | SEC-13 (leaks the confirm code) |
| /devices/pair/{secret}/claim | POST | N | secret, single use, 10 min | – | SEC-13 (no desktop approval) |
| /devices/me | GET | Dev | device | – | ok |
| /devices/photos | POST | Dev | writes into the owner's queue only | – | ok |
| /devices/photos | GET | Y | owner only; read deletes; row lock | – | ok |
| /devices, /devices/{id} | GET, DELETE | Y | id + `user_id` | – | ok |
| /papers, /papers/{id}.pdf | GET | N | allow-listed ids | – | ok (no SSRF or traversal) |
| /plan, /plan/split | POST | opt | – | – | ok |
| /tts/voices | GET | N | – | – | ok |
| /tts | POST | Y | per-user cap, in memory | – | SEC-05 |
| /p/{secret}, /phone | GET | N | static page; strict CSP, no-referrer, no-store | – | ok |
| /healthz | GET | N | – | – | SEC-21 |
| /ai/memory | POST | Y | self | – | ok |
| /read | POST | opt | owned or guest brief | – | ok |
| /ask | POST | opt | owned brief only for its owner; guest needs its random id | – | ok |

**Result: no horizontal IDOR.** The vertical problem is that the role (and with it, parent, teacher and Friends eligibility) is self-service.

#### Input handling, headers, XSS, secrets, Electron, CI

- **Pass: limits and uploads.**
  - Pydantic length limits are on every text field.
  - The 8 MB body brake runs before parsing and also counts chunked bodies (B8).
  - Images: at most 8, 1.4M base64 characters each and 7M in total. Length is checked before decoding, followed by a magic-byte check and strict base64. Phone photos get the same checks.
  - The avatar must be at most 120 KB and its declared type must match its real type.
- **Pass: SQL, SSRF and deserialisation.** The only raw SQL is `migrations.py`, which interpolates fixed identifiers and binds every value (SEC-27, a false positive). Papers come from a fixed list of https://www.mon.bg URLs with a 12 MB cap. There is no pickle, yaml, eval or subprocess in app code.
- **Prompt injection.** The only prompt content that is not the caller's own is the photographed page and web results. There is **no path to another user's data**: prompts only ever hold the caller's own records, and `img-src` blocks exfiltration through markdown images. Remaining risk: SEC-19 and SEC-02.
- **XSS.** There are 99 `innerHTML`/`insertAdjacentHTML`/`outerHTML` uses across 24 files: about 54 clear an element, about 30 insert fixed markup, and 15 insert data.

  | Sink | Data | Protection | Verdict |
  |---|---|---|---|
  | `chat.js:256`, `tutor.js:63`, `history.js:219` | AI answer (stored in history) | `Md.toHtml` | **SEC-02** |
  | `ai-planner.js:17` | AI advice | DOMPurify over marked | sound |
  | `crew.js` (288, 321, 335, 366, 461-520, 584, 637, 790, 827, 841) | names, usernames, grade, errors, avatar | `esc` escapes `&<>"'`; avatar must match a data-URL regex | sound |
  | `focus.js:1293`, `holds-fx.js:153` | numbers only | — | sound |

  Family, classes, dialog, toast and the phone page use `textContent`.
- **Token storage.** The JWT is in localStorage, so any script running in the app means account takeover. The preload bridge exposes nothing that escalates to Node.
- **Secrets.** None in HEAD or anywhere in the 272-commit history (Appendix). `.env` and `climby.db` are git-ignored. `.env.example` is missing several variables (SEC-23).
- **Electron, pass:**
  - `contextIsolation` on, `nodeIntegration` off, `sandbox` on.
  - `setWindowOpenHandler` denies new windows, and `will-navigate` is blocked; only http, https and mailto open, in the system browser.
  - The `app://` handler blocks traversal.
  - DevTools only when unpacked.
  - Remaining items are SEC-06, SEC-10 and SEC-26.
- **Workflows.**
  - No `pull_request_target` anywhere.
  - `${{ }}` values reach shell steps only through `env:`, so there is no script injection.
  - `linux-release.yml` now builds the tag.
  - Deploy waits for the tests (F11).
  - Remaining items are SEC-06, SEC-24 and GAP-04.
- **Phone pairing.** The secret is strong (256-bit, single use, 10 minutes). Only the owner's session can read photos, and each photo is deleted once read. Remaining items are in SEC-13.

#### Children's data: code vs policy

| Topic | Code | Policy, listing, README | Gap |
|---|---|---|---|
| Phone at sign-up | optional (`schemas.py:43-46`) | "must verify a phone" (`privacy.html:76`) | PRI-05 |
| Sent to Anthropic | 12 turns, grade, memory (on by default), page text, web-search queries | "photo and question" | PRI-04 |
| Profile photo | auto-uploaded to Friends | "stays on the device" (`:93`) vs shared (`:50`) | PRI-02 |
| Points and live status | opt-in (`models.py:390-391`) | "shown" (`:31`) | PRI-05 |
| Camera | presence only (in the app) | "counts attention" (READMEs) | PRI-07 |
| Retention | guest briefs 24 h, owned briefs 30 days; nothing else purged | "short" or not stated | PRI-06 |
| Policy date | edited after 29 Oct | "29 October 2026" | PRI-05 |
| Ages, papers | grades 1–12, 11 papers (grade-7 maths) | root README: 12–18, "all papers" | PRI-05 |

**For a lawyer** (no legal advice here):
1. Is a checkbox enough as parental consent for AI processing of under-14s?
2. Can memory that is on by default rest on consent?
3. Is Anthropic's web search a further recipient that must be disclosed?
4. Do provider log retention periods fit "deletion is immediate and total"?
5. What retention periods apply to unverified and inactive accounts?
6. Is an age-gap rule expected in Friends?
7. The contact is a personal Gmail address. Is a controller identity and postal address needed?
8. Is the production Azure region (A14) inside the EU?

#### Fix snippets for the High findings (security and privacy)

**SEC-01: role chosen once, plus an age-gap rule** (`auth.py` `set_role`, `crew.py` `send_request`)
```python
# auth.set_role
if user.terms_accepted_at is not None:
    if body.role == (user.role or "student"):
        return {"status": "ok"}
    raise HTTPException(409, "Your account type is already set. Contact support to change it.")
if not body.accept_terms:
    raise HTTPException(400, TERMS_NEEDED)
user.terms_accepted_at = datetime.now(timezone.utc)
user.role = body.role
db.commit()

# crew.send_request, after resolving `other`
ya = age_of(db.get(SocialProfile, user.id))
yb = age_of(db.get(SocialProfile, other.id))
if abs(ya - yb) > 3 and min(ya, yb) < 16:
    raise HTTPException(404, "Nobody with that username.")   # same as not found
```
Password sign-ups already set `terms_accepted_at` at registration (`auth.py:408,427`), so they are locked from the start.

**PRI-01: keep the verified phone until the new one is confirmed** (`auth.py:590-615`, `models.py`)
```python
# models.User:  pending_phone = Column(String(32), nullable=True)   + migration
user.pending_phone = phone                # was: user.phone = phone; user.is_phone_verified = False
db.commit()
...
# verify_phone, on success:
user.phone, user.pending_phone, user.is_phone_verified = user.pending_phone, None, True
```
Production also needs Twilio configured, or another parent check (§5).

**PRI-02: ask before sharing the photo** (`frontend/crew.js:821,896`)
```js
// only upload when the student has said yes
if (Prefs.get('crew.sharePhoto') === true) await uploadAvatar(dataUrl);
// Settings › Who sees what: a "Show my photo to friends" switch, default off;
// switching it off calls DELETE /crew/avatar
```

**SEC-02: renderer** (`frontend/markdown.js`, Medium, but the fix is small)
```js
const esc = s => s.replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function toHtml(text) {
  if (!(window.marked && window.DOMPurify)) return null;
  const nonce = crypto.getRandomValues(new Uint32Array(2)).join('');
  const kept = [];
  const hold = m => { kept.push(m); return `cmath${nonce}x${kept.length - 1}e`; };
  const lifted = String(text).replace(/\$\$[\s\S]+?\$\$/g, hold)
                             .replace(/\$(?!\s)(?:\\.|[^$\\\n])+?(?<!\s)\$/g, hold);
  const html = DOMPurify.sanitize(marked.parse(lifted));
  return html.replace(new RegExp(`cmath${nonce}x(\\d+)e`, 'g'), (m, i) => kept[+i] !== undefined ? esc(kept[+i]) : m);
}
```
Better still, sanitise with `RETURN_DOM_FRAGMENT` and restore formulas only in text nodes.
Add a regression test with the payload `$x"onerror="alert(1)//$ ![a](climbymath0end)`.

**SEC-09: CORS allowlist** (`server.py:190`)
```python
_ORIGINS = ["app://climby"]
if os.environ.get("CLIMBY_ENV") != "production":
    _ORIGINS += ["http://localhost:8000", "http://127.0.0.1:8000", "http://localhost:5500"]
app.add_middleware(CORSMiddleware, allow_origins=_ORIGINS,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"], allow_credentials=False)
```
Before switching, confirm that an installed build sends `Origin: app://climby` and that no old build loads from `file://`. Never allowlist `null`.

**SEC-06: split the release job** (`.github/workflows/linux-release.yml`)
```yaml
permissions: { contents: read }
jobs:
  build:
    steps:
      - uses: actions/checkout@<sha>
        with: { ref: ..., persist-credentials: false }
      - run: npm ci --ignore-scripts && npx electron-builder install-app-deps
      - run: npx electron-builder --linux --publish never
      - uses: actions/upload-artifact@<sha>
  attach:
    needs: build
    permissions: { contents: write }
    steps: [download-artifact, "gh release upload ... --clobber"]   # no npm here
```

### Phase 2: frontend, design and "feels good"

All 115 screenshots are in `review/screenshots/`, taken at 2× scale. They cover the full matrix of 1440/768/390 widths × light/dark × EN/BG for **home**, **Focus** and **sign-up**, plus every other screen at least once: welcome, login, cold start, onboarding, scanner (camera, no camera, crop), papers, chat (empty, thinking, error), Homework (list, empty, guest, long word, undo), Done & dusted, Focus running, Friends (with a request, long name, guest), sidebar, account menu, all 7 Settings sections in both themes, parent and teacher views, offline, backend down, slow API, 404, reflow at 320 px and 200 % zoom.

What I most want you to open first:
- `review/screenshots/offline-add-task-1440-light-en.png` (UI-01)
- `review/screenshots/friends-with-request-1440-light-en.png` (UI-02)
- `review/screenshots/home-new-student-390-light-en.png` (UI-07, UI-14)
- `review/screenshots/settings-accountRows-1440-dark-bg.png` (UI-12: "Mapmu")
- `review/screenshots/friends-guest-1440-light-en.png` (UI-13)
- `review/screenshots/parent-home-1440-light-en.png` (UI-16)

**Typography.**
- Inter for body text and Geologica for headings is a good pairing. The bundled fonts are 12 variable WOFF2 subsets (332 KB) with `font-display: swap`, and Inter is preloaded.
- Geologica is not preloaded, so headings visibly swap on load.
- Bulgarian letter forms appear in headings only (UI-12).
- Friends uses its own heavy-italic, gradient type and radii (`crew.css`, UI-28). Decide whether Friends is meant to be a separate, playful style or should match the rest.

**Colour.**
- Dark theme: no axe contrast failures.
- Light theme fails on subject pills and error red (A11Y-04).
- Purple is meant to signal AI only but is reused for Overdue (UI-22).
- 15 of the 17 colour themes were not measured.

**Layout and spacing.**
- No horizontal page scroll anywhere, even at 320 px.
- Specific problems are covered in UI-02, UI-07 and UI-14.
- Spacing is uneven: about 75 px between the paste hint and "Next in homework", against 24–32 px elsewhere.
- Touch targets are too small in many places (A11Y-10).

**Motion.**
- **Reduced motion is handled well:** with the setting on, there are zero running animations on every screen. The catch-all rule is at `style.css:213`, and `holds-fx.js`, `crew.js`, `focus.js`, `scanner.js`, `ai-activity.js` and `tour.js` all check the setting.
- Two things are still wrong:
  - Two decorative animations never stop (UI-19).
  - The Friends headline keeps rotating even with reduced motion on (A11Y-01).
- Not checked: whether easing and durations are consistent, and whether only `transform` and `opacity` are animated. That was the scope of the motion review you started; I can add it as a follow-up.

**Interaction states.**
- Hover and focus-visible are present on buttons (outline contrast 5.05:1 in light, 4.11:1 in dark).
- Some text inputs have a weak focus ring (A11Y-12).
- Destructive actions are inconsistent:
  - Homework has Undo.
  - Family and Class use `InlineConfirm`.
  - Done & dusted has nothing (UI-04).
  - "Mark all done" uses native `confirm()` (UI-05).
- The busy label is unreadable during a cold start (UI-25).
- The AI error has no Retry (UI-24).

**Emotional design.**
- Error copy is calm and kind.
- The punishing or cold moments:
  - A new user sees four zeros.
  - The guest preview ranks friends by number and shows LIVE badges (UI-13).
  - A red "Overdue" is shown to parents (UI-16).
  - Sounds are on by default (UI-20).
- Delight ideas (UI-27; no climbing or mountain theme, per your 6 Dec rule; full list in `CLIMBY-SOLUTIONS-2026-12.md`):
  - The ClimbAI ring does a small happy loop when a hard question gets solved.
  - "Nothing due. Enjoy it." as the empty Homework state.
  - This week as seven dots that fill as you study, never with a number.
  - "Rest day, back tomorrow" in place of any "streak lost".
  - All of them gated by reduced motion, and none showing zeros.

**Performance.**
- Lighthouse 12.8.2 on the welcome page (mobile): Performance 0.60, FCP 4.1 s, LCP 24.9 s, TBT dominated by 13.5 s of script evaluation, 5.9 MB in total. Accessibility 0.96, Best practices 1.00.
- Signed-in home: 87 requests, 57 scripts, 4.5 MB.
- CLS on home is 0.005, which is good.
- `frontend/` is 7.3 MB in total: `media/` 3.9 MB, `vendor/` 692 KB (KaTeX 604 KB), `fonts/` 332 KB.
- The service worker has problems (UI-18).
- Cold start: the "waking up" state shows, but its 1.1 MB video is downloaded on every first load.

**Fix snippets for the High findings (frontend).**

UI-01 (`frontend/checklist.js:341`):
```js
function showActionError(err) {
  const msg = (err && err.message) || t('checklist.errLoad');
  if (!window.Toast) { showListError(err); return; }
  Toast.show(msg);
  drawList(lastTasks);                       // redraw from memory, no fetch
  if (!navigator.onLine) window.addEventListener('online', () => render(), { once: true });
}
```

UI-04 (`frontend/history.js:170, 250`), the same pattern as `checklist.js:309`:
```js
row.hidden = true;
const timer = setTimeout(() => Net.authed(`/tasks/${id}`, { method: 'DELETE' }), 8000);
Toast.show(t('history.deleted'), { action: t('common.undo'),
  onAction: () => { clearTimeout(timer); row.hidden = false; } });
```

UI-02 (`frontend/crew.css`):
```css
.crew-headline { font-size: clamp(1.6rem, 4vw, 2.6rem); text-wrap: balance;
                 display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.crew-points-pill { position: static; margin-top: .5rem; }   /* in flow, under the headline */
```

UI-03 (`frontend/index.html`):
```html
<!-- remove the eager <script src=".../opencv.js"> and face-api tags; load on demand -->
<video id="wakeVideo" preload="none" poster="media/climbai-reading.webp" muted loop playsinline></video>
```
```js
// scanner.js / focus.js
const loadScript = (src, integrity) => new Promise((ok, no) => {
  const s = Object.assign(document.createElement('script'), { src, integrity, crossOrigin: 'anonymous', onload: ok, onerror: no });
  document.head.append(s);
});
// when the camera opens:  await loadScript(OPENCV_URL, OPENCV_SRI);
```

### Phase 3: accessibility (WCAG 2.2 AA)

**axe-core 4.11 over 32 scans:**

| Rule | Impact | Scans | Nodes | Where |
|---|---|---|---|---|
| color-contrast | serious | 13 | 49 | subject pills, error red (light only) |
| label | critical | 8 | 32 | task checkboxes, Focus toggle |
| aria-allowed-attr | critical | 2 | 7 | `aria-pressed` on Settings selects |
| aria-dialog-name | serious | 5 | 5 | `#entryGate` |
| label-content-name-mismatch | serious | 3 | 6 | Friends bubbles |
| label-title-only | serious | 2 | 4 | Done & dusted checkboxes |
| aria-required-children | critical | 1 | 1 | `#paperExams` |
| aria-prohibited-attr | serious | 1 | 1 | onboarding dialog |

**What works.**
- Keyboard order on home is logical: 5 nav items → account → help → 3 entry cards → tasks → ClimbAI button.
- Every stop has a visible outline.
- The chat panel and Settings trap focus and close on Escape, returning focus to where it was.
- Reflow at 320 px and 200 % zoom works (A11Y-14).
- Focus runs fully without the camera (A11Y-15).

**Gaps** are A11Y-01 to A11Y-13 and A11Y-16 above. For the camera and face check:
- Announce face-check progress using the existing `focus.verifyProgress` text.
- When the face match keeps failing (glasses, lighting, a facial difference), offer "Continue without the camera" instead of only "stop and restart".

**Fix snippet for A11Y-02** (`frontend/auth.js`, `index.html:245`):
```html
<p id="authError" class="auth-error" role="alert" hidden></p>
```
```js
function fieldError(input, msg) {
  input.setAttribute('aria-invalid', 'true');
  input.setAttribute('aria-describedby', 'authError');
  authError.textContent = msg; authError.hidden = false;
  input.focus();
}
```

**Fix for A11Y-01** (`crew.js:179, 379`): use `<h1 id="crewTitle">Friends</h1><p id="crewHeadline" class="crew-headline"></p>` with no `aria-live`. Don't start the rotation interval when `matchMedia('(prefers-reduced-motion: reduce)').matches`, and pause it on `focusin`.

**Fix for A11Y-03:**
```js
cb.id = `task-${task.id}`;  title.id = `task-title-${task.id}`;
cb.setAttribute('aria-labelledby', title.id);
```

### Phase 4: missing parts and product gaps

- **Claimed but absent or partial:**
  - Groups in Friends always return `[]`.
  - Points can't be spent.
  - Under-14 approval doesn't work in production (PRI-01).
  - The root README promises "all papers", but there are 11.
  - The listing calls the camera check mandatory (`store-listing.md:36-38`) and says the app "uploads nothing" (`:73-75`).
- **Dead ends:**
  - "Write to support" leads nowhere (GAP-01).
  - The only way out of a failing face match is to stop the session (A11Y-15).
  - Without a camera there is no visible upload button (UI-08).
- **Missing states:** offline and loading states exist and are mostly good. Exceptions: the UI-01 regression, the unstyled Bulgarian-only SW offline page (UI-18), and no branded 404 (UI-26).
- **Missing settings:** friend-request notifications, a blocked list and Unblock, sound and motion switches, settings search (GAP-10).
- **Legal and support surfaces:** no Help & contact, no report-a-user, no report-a-problem, no deletion grace period and no parent deletion path (GAP-01, PRI-12).
- **Riskiest untested code:**
  1. `frontend/markdown.js` (SEC-02, U1)
  2. `frontend/checklist.js` action error path (UI-01) and `removeNewestMatching`
  3. `mirror.js` and `focus.js` streaks (GAP-07)
  4. `net.js` `trimHistory` and 401 handling
  5. The OAuth `start` and `callback` routes
  6. `POST /tts`
  7. `add_phone` ordering (PRI-01)
  8. Anything on Postgres (the suite runs only on SQLite)
- **Monitoring and logging:** GAP-03. The health workflow checks liveness and the deployed commit only.
- **Backup and recovery:** GAP-02. There has been no restore drill.
- **Release and store readiness:** GAP-06 and SEC-06.

**GAP-02 starter** (`.github/workflows/db-backup.yml`):
```yaml
on: { schedule: [{ cron: '17 2 * * *' }], workflow_dispatch: {} }
permissions: { contents: read }
jobs:
  dump:
    runs-on: ubuntu-latest
    steps:
      - run: sudo apt-get install -y postgresql-client-16
      - env: { DATABASE_URL: "${{ secrets.BACKUP_DATABASE_URL }}", PASS: "${{ secrets.BACKUP_PASSPHRASE }}" }
        run: |
          pg_dump "$DATABASE_URL" -Fc -f climby.dump
          gpg --batch --pinentry-mode loopback --passphrase "$PASS" -c climby.dump
      - uses: actions/upload-artifact@<sha>
        with: { name: "climby-${{ github.run_id }}", path: climby.dump.gpg, retention-days: 14 }
```
Use a read-only database role. Write a restore drill into `desktop/RELEASE.md` and run it once.

**Quick wins (an evening or less each):**
1. Fix the README "counts attention" line and the age, papers, Haiku and SMS claims (PRI-05, PRI-07).
2. Fix `privacy.html:31,76,93` and its date; fix `store-listing.md:36-38,73-75`.
3. `pending_phone` (PRI-01).
4. The photo-sharing switch, off by default (PRI-02).
5. `isEvalSupported: false` in `papers.js` (SEC-08).
6. Nonce and quote escaping in `markdown.js` (SEC-02).
7. `drawList(lastTasks)` in `showActionError` (UI-01).
8. Undo toast in Done & dusted (UI-04).
9. A static Friends H1 (A11Y-01), `role="alert"` on auth errors (A11Y-02), checkbox labels (A11Y-03), the two contrast colours (A11Y-04).
10. A Help & contact row in Settings and the menu (part of GAP-01).
11. `permissions: {contents: read}` on the health workflow, plus a `ci.yml` on pull requests (SEC-24, GAP-04).
12. `npm i electron@^43.8` and `npm audit fix` in `desktop/` (SEC-10).
13. Focus uses `Mirror.streakOf` (GAP-07).
14. Uncomment `security.py:76` once `JWT_SECRET` on Render is confirmed (SEC-16).

---

## 4. Already fixed and verified / promised but not fixed

### Verified in code (solid)

**review-2026-11**
- F1 (`net.js:161-167`, `tutor.js:271`, `chat.js:326`), F2, F3 (`focus.js:1346`, `:190`), F6 (`family.js:129-141`).
- F9 (`server.py:61` timeout 120, `max_retries=1`; `db.commit()` before the model call at `:1062`), F10 (`server.py:1084-1087`), F11.
- B1 (email), B3 (`schemas.py:15,32`; `crew.py:50,282`), B4 (`holds.py:51-57`), B5 (`models.py:147,173`), B7 (`focus_sessions.py:47-49`), B8 (`server.py:101-130`), B9, B10 (`server.py:799,824-827`), B12 (`server.py:1073`).
- U1 (`markdown.js:12-23`, though see SEC-02), U2, U3, U5, U7, U8, U9 (Later is the default), U11, U12.
- The smaller items:
  - Backend: reset marks the email verified (`auth.py:704`); emails and codes masked; register limit 40 an hour; all exceptions caught; the Linux release builds the tag.
  - Frontend: HEIC handling, no old answers read aloud, Escape in a confirm, tour Enter, heartbeat after logout, mutual friends, labels on the three question boxes, no DevTools in production.

**Third pass (15 Nov):** DB uniqueness and indexes, `bcrypt` used directly, `prompts.py`, `tutor.py` and `ingest.py` deleted.

**gaps-2026-10-29:** A1, A2, A4, A6–A13, C1, C2, C5, C6, C8, D1, D2, E2.

**ux-research:** username check and suggestion, common passwords, guest nudge, offered tour, funnel, `/read`, Cancel (client side), "can be wrong", streak switch and rest days, reminder opt-in, theme auto, "who sees", "what I tried", read-aloud speed, Settings one category at a time.

**review-2026-09:** §1.1–1.4 and §1.6.

**Security confirmations:** no IDOR (see the table); codes and lockout are DB-backed; Google sign-in is sound; uploads and limits are sound; Electron isolation is sound; no secrets in the history.

### Promised or claimed, but not (fully) fixed

| Item | Status | Evidence |
|---|---|---|
| **U4** (a failed action must not empty the list) | **Regressed** | UI-01, `checklist.js:341-346` |
| **F4** (pre-sign-up takeover) | Partial: the reverse race is open and unverified rows are never purged | SEC-03, PRI-06 |
| **F8** (AI cost cap) | Partial: cache tokens counted, but no model weighting, no web-search fees, cap still in tokens | `usage.py:96,116-145` |
| **U6** (one streak) | Partial: two algorithms | GAP-07 |
| **U10** (photo uploaded without asking) | Wording fixed; the upload is unchanged | PRI-02 |
| **A3 / A5** (policy) | Stale or contradictory | PRI-05, PRI-02 |
| **gaps B2, B4** (root README) | **Regressed** in `../../README.md:7,87` | PRI-05 |
| **gaps B3** (camera "optional") | Listing still says it is mandatory | `store-listing.md:36-38` |
| **UX research: "presence only"** | In the app yes; both READMEs say "counts attention" | PRI-07 |
| **15 Nov "no contrast failures"** | Not true for the light theme | A11Y-04 |
| **B2** (phone wipe) | Open | PRI-01 |
| **B11** (JWT_SECRET) | Open; waiting for you to confirm on Render | SEC-16 |
| **Reset-lockout DoS**, **sign out everywhere** | Open | SEC-04, SEC-12 |
| **Google first-login race**, **deleted-user cheer refs**, **empty names and tasks**, **planner on Haiku**, **Suggest-undo UUIDs**, **papers race**, **English-only updater and menu** | Open | GAP-09, PRI-11 |
| **C3, C4, C7** (in-memory voice cap, public `/healthz`, in-memory rate limits) | Open (C4 is wider now) | SEC-05, SEC-21 |
| **"Left, not started"** (streaming, per-student budget, JS tests, `style.css` split now 5,870 lines, Windows signing, DB dump, bundling OpenCV/face-api) | All still open | GAP-02, GAP-05, GAP-06, GAP-08 |
| **Build-next** (report a person, groups, spending points, one more like this, mistakes notebook, exam mode, teacher homework, PWA) | All open except the rest day | GAP-01, GAP-11 |
| **gaps B5, B6, D3–D6, E3** | Open | GAP-06, GAP-11 |

---

## 5. Not checked / needs a human

### Not verified (outside the repo or the environment)

**Render settings**
- Is Twilio (SMS) configured? This decides PRI-01.
- Is `JWT_SECRET` set (SEC-16)?
- What is `AZURE_SPEECH_REGION` (A14)?
- How many workers run? I assumed several from code comments.
- Does the real proxy chain match `TRUSTED_PROXY_HOPS=1`? Every per-IP limit depends on it.
- How long are logs kept?

**Other**
- Whether installed desktop builds send `Origin: app://climby` (needed before SEC-09).
- Whether old GitHub tokens were revoked.
- Whether the usage object includes the Opus advisor's tokens (F8).
- Real screen readers (NVDA, JAWS, VoiceOver, TalkBack), real phones, iOS Safari, Windows High Contrast, 15 of the 17 themes.
- The desktop app and its updater, run live.
- Real AI answers (KaTeX rendering, read-aloud), Google sign-in, SMS and email codes, phone pairing end to end. There were no API keys.
- Lighthouse on signed-in screens and on production hosting.
- Motion easing and duration consistency, and which properties animate.
- The secrets scan was a regex scan, not gitleaks (Appendix).
- The Semgrep Guardian findings: its login needs a browser. I ran the open-source Semgrep CLI instead.

### Decisions that are yours

1. **Who may change role (SEC-01).**
   - (a) Chosen once, then only through support.
   - (b) Changeable, but a change resets Friends, parent links and classes.
   - (c) As today.

   *Recommendation: (a).* Very few people legitimately change role.
2. **How a parent is verified (PRI-01).**
   - (a) Configure Twilio (costs money per SMS).
   - (b) Email from a different address, plus a short call or video with the child present (manual).
   - (c) A card check through a payment provider (strong, costs per check, and adds friction).

   *Recommendation: (a) now, because it is already coded. Ask the lawyer whether it is enough.*
3. **Friends age-gap rule (SEC-01, PRI-03).** ±3 years under 16, or same school grade ±2.

   *Recommendation: the grade-based rule, because the grade is already stored.*
4. **F7, the worked solution in the export.** Delete `solution_text` once the conversation closes, or keep it for completeness.

   *Recommendation: delete on close.*
5. **F5, memory on by default.** Keep it on and reword the policy to rely on legitimate interest, or turn it off.

   *Recommendation: let the lawyer decide (question 2). Off is the safe default for children.*
6. **B6, guest photos.**
   - (a) Signed-in users only.
   - (b) A small separate guest budget.

   *Recommendation: (b), about 5 % of the daily cap.*
7. **OpenCV and face-api (UI-03).** Lazy-load from the CDN, or bundle them (+18 MB).

   *Recommendation: lazy-load now; bundle later in a Worker together with the SEC-07 CSP tightening.*
8. **Sounds and visible points (UI-13, UI-20).**

   *Recommendation: sounds off by default, and hide points while they are zero.*

---

## 6. Prioritized roadmap

**Today (under 2 hours)**
- SEC-08 `isEvalSupported:false` · SEC-02 markdown nonce and escaping · UI-01 `drawList(lastTasks)`.
- A11Y-01 static H1 · A11Y-04 two colours · PRI-07 README sentence.
- SEC-24 health-workflow permissions · SEC-10 `npm i electron@^43.8 && npm audit fix` (then smoke-test).

**This week**
- SEC-01 role lock and age-gap rule · PRI-01 `pending_phone`, then configure SMS · PRI-02 photo switch.
- GAP-01 report, unblock, Help & contact · GAP-02 nightly backup and one restore drill.
- SEC-03 password at verification · SEC-04 burn the code, not the account.
- UI-04 undo in Done & dusted · A11Y-02, A11Y-03.
- PRI-05 policy, README and listing pass · GAP-04 CI on PRs.

**This month**
- SEC-06 split the release job and sign Windows · SEC-09 CORS allowlist · SEC-07 exact-file CSP.
- SEC-05 per-account login counter and limiter in the DB · SEC-12 sign-out-all and shorter tokens · SEC-20 headers · SEC-21 private health details.
- PRI-06 retention sweep · UI-03 lazy-load camera libraries and slim assets.
- UI-02, UI-07, UI-14, UI-16 layout and role homes · A11Y-05 to A11Y-11.
- GAP-03 logging and error tracking · GAP-05 JS tests for the pure modules · GAP-07 one streak.

**Later**
- SEC-11, 13, 14, 15, 17, 18, 19, 22, 23, 25, 26.
- PRI-03 parent-confirmed age · PRI-10 to PRI-12 · GAP-06 Store.
- GAP-08 streaming · UI-13 points redesign and the delight moments (UI-27) · the remaining Low UI and A11Y items.
- The motion consistency review.

---

## 7. Appendix

### Tool versions
- Python 3.13.18 (the repo pins 3.12) · Node 22.23.5 · npm 10.9.9.
- bandit 1.9.4 · pip-audit 2.10.1 · semgrep (OSS CLI) 1.188.0.
- Playwright 1.63.0 with Chrome for Testing 158 · axe-core 4.11 · Lighthouse 12.8.2.

### Commands and summarised output

```
python -m pytest -q
  → 571 passed, 503 warnings in 287.10s (0:04:47)

bandit -q -r . -x ./test_*,./desktop,./frontend
  → 6,094 LOC; High 0, Medium 3, Low 5
    B608 ×3 migrations.py:557,561,564 (fixed identifiers; false positive)
    B105 ×3 (strings "reset_password", the Google token URL, a common-password message; false positives)
    B110 server.py:836 (try/except/pass around a rollback; intended)
    B406 tts.py:20 (xml.sax.saxutils.escape used to *escape* output, not to parse; false positive)

pip-audit -r requirements.txt
  → No known vulnerabilities found

npm audit --package-lock-only   (Documents/project/desktop)
  → 19 vulnerabilities: 1 critical, 7 high, 11 moderate
    critical cross-spawn 7.0.0-7.1.0 (transitive, build)
    high     electron 43.0.0-43.8.0 (DIRECT, runtime), @xmldom/xmldom, brace-expansion, fast-uri, js-yaml, tar, undici (transitive, build)
    moderate electron-builder chain (@electron/asar, app-builder-lib, dmg-builder, glob, minimatch, rimraf, temp, electron-winstaller)

semgrep scan --metrics=off --config p/python --config p/javascript --config p/github-actions --config p/secrets --config p/xss
  → 22 results: avoid-sqlalchemy-text ×12 (migrations.py; false positive), github-actions-mutable-action-tag ×9, wildcard-cors ×1 (server.py:192)
  (p/electron no longer exists in the registry, 404. Semgrep Guardian MCP not used: its login needs a browser.)

Secrets in git history (272 commits, all branches):
  git log --all -p | grep -E '<Anthropic, AWS, Google API, Resend, Twilio, GitHub, Slack, private key, GOCSPX, postgres-with-password, JWT patterns>'
  → only test fixtures (postgresql://climby:secret@db.example.test) and placeholders ("<YOUR TOKEN — DO NOT WRITE IT IN THIS FILE>")
  git log --all --name-only | grep '.env|.pem|.p12|.pfx|credentials|.db|.sqlite'
  → none ever committed
  (gitleaks was not run: downloading its binary was refused in this environment.)

Workflows: manual read of .github/workflows/*.yml
  → no pull_request_target; ${{ }} only via env:; climby-health.yml has no permissions block; linux-release.yml contents: write for the whole job

Lighthouse (mobile) http://localhost:5500/ (welcome page)
  → Performance 0.60 (FCP 4.1 s, LCP 24.9 s, TTI 25.3 s), Accessibility 0.96, Best practices 1.00, 5.9 MB transferred

axe-core 4.11, 32 scans across the screens: see §3 Phase 3

Proofs of concept (scratch only, not in the repo): pytest + TestClient on a temp SQLite DB
  → 6 passed (role switch, reverse takeover, reset lockout, Google-only set-password, device survives a password change, login timing)
  jsdom + the app's own marked 15.0.12 / DOMPurify 3.2.4 → SEC-02 payload reproduced
```

### Local run used for Phase 2
- Backend: `uvicorn server:app --port 8000` against a scratch SQLite DB with a fixed `JWT_SECRET`, seeded by `seed_demo_accounts.py` plus two extra students (one with a long Bulgarian name, one with no tasks).
- Frontend: `python -m http.server 5500` over `frontend/`; `config.js` points localhost at `:8000` by itself.
- The CSP was bypassed in the test browser only, so axe could be injected.
- No AI, voice, SMS or email keys, so only the error states of those features were reachable.
