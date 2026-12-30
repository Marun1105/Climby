// auth.js — регистрация, вход, потвърждение на имейл, изход. Пази сесията в local/sessionStorage.
const Auth = (() => {
  const $ = id => document.getElementById(id);
  const BACKEND = window.CLIMBY_BACKEND;
  const TOKEN_KEY = 'climby-token';
  const USER_KEY = 'climby-user';
  const GUEST_KEY = 'climby-guest-skip';

  // "Remember me" checked -> localStorage (survives browser restarts).
  // Unchecked -> sessionStorage (cleared when the browser/tab closes).
  function getToken() { return localStorage.getItem(TOKEN_KEY) || sessionStorage.getItem(TOKEN_KEY); }

  function getUser() {
    const raw = localStorage.getItem(USER_KEY) || sessionStorage.getItem(USER_KEY);
    try { return JSON.parse(raw); }
    catch { return null; }
  }

  function isLoggedIn() { return !!getToken(); }

  // Whose things are on the screen. Signing out never reloads the page, so
  // what one student left there has to be put away before the next one comes:
  // `climby:account-left` is fired on "Log out", while the session still works,
  // and when a different account signs in. Not when a session runs out by itself
  // (the same student usually signs straight back in), and not for a guest who
  // signs in and keeps what they were doing.
  let owner = userId();
  function userId() { const u = isLoggedIn() && getUser(); return u ? String(u.id) : ''; }
  function accountLeft(next) {
    const left = owner;
    owner = next;
    if (left && left !== next) window.dispatchEvent(new CustomEvent('climby:account-left'));
  }

  function _setSession(token, user, remember) {
    accountLeft(String(user.id));
    try { localStorage.setItem(KNOWN_KEY, '1'); } catch { /* the welcome shows again; harmless */ }
    const store = remember ? localStorage : sessionStorage;
    const other = remember ? sessionStorage : localStorage;
    other.removeItem(TOKEN_KEY);
    other.removeItem(USER_KEY);
    store.setItem(TOKEN_KEY, token);
    store.setItem(USER_KEY, JSON.stringify(user));
    window.dispatchEvent(new CustomEvent('climby:auth-changed', { detail: { loggedIn: true, user } }));
  }

  // showGate: true for an explicit "Log out" click (bring back the entry gate);
  // false for a silent session-expiry logout (401), which shouldn't interrupt whatever else is on screen.
  function logout(showGate) {
    if (showGate) accountLeft('');
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
    sessionStorage.removeItem(TOKEN_KEY);
    sessionStorage.removeItem(USER_KEY);
    if (showGate) localStorage.removeItem(GUEST_KEY);
    window.dispatchEvent(new CustomEvent('climby:auth-changed', { detail: { loggedIn: false, showGate: !!showGate } }));
    if (showGate) showEntryGate();
  }

  // ---------- entry gate (full-screen login/register shown before the app) ----------

  // Everyone signed out gets the opening screen. Where somebody has signed in
  // before, Log in is the big button there; elsewhere it is Create account.
  const KNOWN_KEY = 'climby-known';
  function isKnown() { try { return localStorage.getItem(KNOWN_KEY) === '1'; } catch { return false; } }

  function showEntryGate() { $('entryGate').classList.remove('hidden'); }

  // Opening the gate from inside the app. A button that names a form goes
  // straight to it; the others get the sign-in menu. A code that is on its way
  // is never thrown away: that step stays where it was.
  function openGate(form) {
    if (!['verify', 'verifyPhone', 'reset', 'role'].includes(current)) {
      showForm(form || 'welcome');
      if (form === 'register') loadCommonPasswords();
    }
    showEntryGate();
    // after dialog.js has put focus on the dialog's first button
    const field = { login: 'loginEmail', register: 'registerUsername' }[current];
    if (field) setTimeout(() => $(field).focus(), 60);
  }

  function hideEntryGate() {
    const wasOpen = !$('entryGate').classList.contains('hidden');
    $('entryGate').classList.add('hidden');
    // въведението чака бариерата да се махне, за да не се застъпват двата слоя
    if (wasOpen) window.dispatchEvent(new CustomEvent('climby:entry-gate-closed'));
  }

  function updateEntryGateVisibility() {
    if (isLoggedIn() || localStorage.getItem(GUEST_KEY) === '1') hideEntryGate();
    else showEntryGate();
  }

  function skipEntryGate() {
    localStorage.setItem(GUEST_KEY, '1');
    hideEntryGate();
  }

  async function _post(path, body) {
    let res;
    try {
      res = await Net.fetch(BACKEND + path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    } catch {
      throw new Error(t('auth.errOffline'));
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error(_errorMessage(data.detail));
      err.detail = data.detail;       // {needs: ...} tells the form what comes next
      throw err;
    }
    return data;
  }

  function _errorMessage(detail) {
    if (typeof detail === 'string' && detail) return detail;
    if (Array.isArray(detail) && detail.length) return detail.map(d => d.msg).join(' ');
    return t('auth.errGeneric');
  }

  async function register(displayName, email, password, role, username, phone, heardFrom) {
    // Празните полета се пращат като null, а не като "" — сървърът приема липса,
    // но празен низ би минал за избрано име и би се блъснал в уникалността.
    return _post('/auth/register', {
      display_name: displayName, email, password, role,
      username: username || null,
      phone: phone || null,
      heard_from: heardFrom || null,
      accept_terms: true,           // handleRegister stops before here unless it is ticked
    });
  }

  function getRole() {
    const user = getUser();
    return (user && user.role) || 'student';
  }

  async function verifyEmail(email, code, password) {
    return _post('/auth/verify-email', { email, code, password });
  }

  async function verifyRegistrationPhone(email, code) {
    const data = await _post('/auth/verify-registration-phone', { email, code });
    _setSession(data.token, data.user, true);
    return data;
  }

  async function resendRegistrationPhone(email) {
    return _post('/auth/resend-registration-phone', { email });
  }

  async function resendCode(email) {
    return _post('/auth/resend-code', { email });
  }

  async function login(identifier, password, remember, code) {
    const data = await _post('/auth/login', code ? { identifier, password, code } : { identifier, password });
    _setSession(data.token, data.user, remember);
    return data;
  }

  async function forgotPassword(email) {
    return _post('/auth/forgot-password', { channel: 'email', contact: email });
  }

  async function resetPassword(email, code, newPassword) {
    return _post('/auth/reset-password', { channel: 'email', contact: email, code, new_password: newPassword });
  }

  // ---------- UI ----------

  let pendingVerifyEmail = null;
  // The password just typed at sign-up, kept in memory until the code is in:
  // the server checks both, so only the person who chose this password can
  // switch the account on (SEC-03). Never written anywhere.
  let pendingVerifyPassword = null;
  let pendingPhoneEmail = null;
  let pendingResetEmail = null;

  // Where "Back" leads from each step. The role question has none: it has to be
  // answered, and there is nothing behind it.
  const BACK_TO = { login: 'welcome', register: 'welcome', verify: 'register', verifyPhone: 'login', forgot: 'login', reset: 'forgot' };
  let current = null;

  function orderMenu() {
    const first = isKnown() ? 'welcomeLogin' : 'welcomeStart';
    ['welcomeStart', 'welcomeLogin'].forEach(id => $(id).classList.toggle('is-main', id === first));
    $('welcomeMenu').prepend($(first));
  }

  function showForm(name) {
    // 'role' belongs here even though nothing calls showForm('role'): without it
    // the role screen is only ever closed by answering it, so dismissing the gate
    // and coming back leaves three role buttons stacked under the login form.
    ['login', 'register', 'verify', 'verifyPhone', 'forgot', 'reset', 'role'].forEach(f => {
      const el = $(`${f}Form`);
      if (el) el.classList.toggle('hidden', f !== name);
    });
    // The welcome is its own screen, not a form inside the card.
    const welcome = name === 'welcome';
    $('welcomePanel').classList.toggle('hidden', !welcome);
    $('entryGateCard').classList.toggle('hidden', welcome);
    if (welcome) { orderMenu(); if (window.Welcome) Welcome.reveal(); }
    // The way past: the welcome has its own, and at the role question the
    // person is already signed in.
    $('entrySkip').classList.toggle('hidden', welcome || name === 'role');
    current = name;
    $('entryGateBack').classList.toggle('hidden', !BACK_TO[name]);
    clearError();
  }

  // kind 'error' (red, something went wrong) vs 'success' (green, informational — code sent, password changed)
  // #authError is role="alert", so whatever lands here is read out (A11Y-02).
  // With `fieldId` the message also belongs to that field: aria-invalid,
  // aria-describedby pointing here, and the focus goes to it, so a screen
  // reader user hears what is wrong where they have to fix it.
  function setError(msg, kind, fieldId) {
    clearFieldErrors();
    const el = $('authError');
    el.textContent = msg;
    el.classList.remove('hidden');
    el.classList.toggle('is-error', kind !== 'success');
    el.classList.toggle('is-success', kind === 'success');
    const field = fieldId && $(fieldId);
    if (field && kind !== 'success') {
      field.setAttribute('aria-invalid', 'true');
      const ids = (field.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean);
      if (!ids.includes('authError')) field.setAttribute('aria-describedby', ids.concat('authError').join(' '));
      field.focus();
    }
  }

  function setNotice(msg) {
    setError(msg, 'success');
  }

  function clearFieldErrors() {
    document.querySelectorAll('#entryGate [aria-invalid="true"]').forEach(f => {
      f.removeAttribute('aria-invalid');
      const ids = (f.getAttribute('aria-describedby') || '').split(/\s+/).filter(id => id && id !== 'authError');
      if (ids.length) f.setAttribute('aria-describedby', ids.join(' '));
      else f.removeAttribute('aria-describedby');
    });
  }

  function clearError() {
    $('authError').classList.add('hidden');
    clearFieldErrors();
  }

  // The first of these fields that is empty, for "fill in everything".
  const firstEmpty = (...ids) => ids.find(id => $(id) && !$(id).value.trim());

  // Заявката към сървъра може да отнеме близо минута, ако Render е заспал (виж net.js).
  // Без видим знак бутонът изглежда счупен: натискаш и не се случва нищо, натискаш пак
  // и тръгват няколко влизания едновременно. Затова бутонът се заключва и го казва.
  async function _withBusy(btn, fn) {
    if (btn.disabled) return;
    const label = btn.textContent;
    btn.disabled = true;
    btn.textContent = t('auth.busy');
    try {
      await fn();
    } finally {
      btn.disabled = false;
      btn.textContent = label;
    }
  }

  // These are real <form>s so that password managers offer to save and fill
  // them, and Enter reaches the primary button natively. The one thing a real
  // form must not do here is navigate: the button's click handler does the work.
  function _submitOnEnter(formId, btnId) {
    $(formId).addEventListener('submit', e => e.preventDefault());
  }

  // ---------- password strength meter (register + reset) ----------

  const PW_MIN = 8;   // the same minimum the server enforces

  // The ten thousand passwords everyone already knows (common-passwords.txt,
  // built by tools/build_common_passwords.py from a published list). Fetched
  // the first time a new password is being typed; the server checks the same
  // list, so this only makes the answer arrive while typing.
  let commonPasswords = null;
  let commonLoading = null;
  function loadCommonPasswords() {
    if (commonPasswords || commonLoading) return;
    commonLoading = fetch('common-passwords.txt')
      .then(r => (r.ok ? r.text() : ''))
      .then(text => {
        commonPasswords = new Set(text.split('\n').filter(Boolean));
        // whatever is already typed is judged again now that the list is here
        updatePwStrength('registerPassword', 'registerPwStrength', 'registerPwBar', 'registerPwLabel');
        updatePwStrength('resetPassword', 'resetPwStrength', 'resetPwBar', 'resetPwLabel');
      })
      .catch(() => { commonLoading = null; });
  }
  function isCommonPassword(pw) {
    return !!(commonPasswords && commonPasswords.has(String(pw).trim().toLowerCase()));
  }

  // ---------- username: free or taken, said while typing ----------
  //
  // The check waits until typing pauses (a request per keystroke would be
  // noise, and "taken" flashing under a half-typed name is wrong more often
  // than right). A newer keystroke makes an older answer irrelevant.
  const USERNAME_SHAPE = /^[a-zA-Z0-9_.]{3,20}$/;
  let usernameTimer = null;
  let usernameSeq = 0;
  let usernameState = 'unknown';     // unknown | ok | taken | invalid

  function usernameStatus(kind, text, ideas) {
    const el = $('registerUsernameStatus');
    el.className = 'field-status' + (kind ? ' is-' + kind : ' hidden');
    el.textContent = text || '';
    for (const idea of ideas || []) {
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.className = 'field-chip';
      chip.textContent = idea;
      chip.addEventListener('click', () => {
        $('registerUsername').value = idea;
        usernameState = 'ok';            // the server just said these are free
        usernameStatus('ok', t('auth.usernameFree'));
        $('registerEmail').value ? $('registerPassword').focus() : $('registerEmail').focus();
      });
      el.appendChild(chip);
    }
  }

  async function askUsername(name, forIdeas) {
    const mine = ++usernameSeq;
    try {
      const res = await fetch(BACKEND + '/auth/username-check?username=' + encodeURIComponent(name));
      if (!res.ok || mine !== usernameSeq) return null;
      return await res.json();
    } catch {
      return null;      // no answer is not "taken": the form still submits and the server decides
    }
  }

  function checkUsernameSoon() {
    clearTimeout(usernameTimer);
    usernameSeq++;
    usernameState = 'unknown';
    const name = $('registerUsername').value.trim();
    if (!name) { usernameStatus(null); return; }
    if (!USERNAME_SHAPE.test(name)) {
      // the rule is only said once they have typed enough to have broken it
      if (name.length >= 3 || /[^a-zA-Z0-9_.]/.test(name)) { usernameState = 'invalid'; usernameStatus('bad', t('auth.usernameRule')); }
      else usernameStatus(null);
      return;
    }
    usernameStatus('wait', t('auth.usernameChecking'));
    usernameTimer = setTimeout(async () => {
      const data = await askUsername(name);
      if (!data || $('registerUsername').value.trim() !== name) { if (!data) usernameStatus(null); return; }
      if (data.ok) { usernameState = 'ok'; usernameStatus('ok', t('auth.usernameFree')); }
      else { usernameState = 'taken'; usernameStatus('bad', t('auth.usernameTaken'), data.suggestions); }
    }, 450);
  }

  // No username yet and an email just typed: offer one made from the address.
  async function suggestUsernameFromEmail() {
    if ($('registerUsername').value.trim()) return;
    const local = ($('registerEmail').value.split('@')[0] || '').replace(/[^a-zA-Z0-9_.]/g, '');
    if (local.length < 3) return;
    const data = await askUsername(local);
    if (!data || $('registerUsername').value.trim()) return;
    const ideas = data.ok ? [local.toLowerCase()] : data.suggestions;
    if (ideas && ideas.length) usernameStatus('hint', t('auth.usernameSuggest'), ideas);
  }

  function pwScore(pw) {
    if (!pw) return 0;
    let score = 0;
    if (pw.length >= 8) score++;
    if (pw.length >= 12) score++;
    if (/[a-z]/.test(pw) && /[A-Z]/.test(pw)) score++;
    if (/\d/.test(pw)) score++;
    if (/[^a-zA-Z0-9]/.test(pw)) score++;
    return score;
  }

  function updatePwStrength(inputId, wrapId, barId, labelId) {
    const pw = $(inputId).value;
    const wrap = $(wrapId);
    if (!pw) { wrap.classList.add('hidden'); return; }
    wrap.classList.remove('hidden');
    const score = pwScore(pw);
    const bar = $(barId);
    const label = $(labelId);
    const pct = pw.length < PW_MIN ? Math.max(8, (pw.length / PW_MIN) * 33) : isCommonPassword(pw) ? 33 : score <= 2 ? 66 : 100;
    bar.style.width = pct + '%';
    // Силата се показваше с цвят — а в черно-бяла тема --danger, --warn, --blue
    // и --accent са едно и също бяло. Тоест "слаба" се рисуваше най-ярко от
    // всички, точно обратното на смисъла. Затова степента вече е клас, а
    // плътността расте заедно с нея (виж .pw-strength-fill в style.css).
    // Three states, each with its own colour AND its own words, so it reads
    // without colour too: red — does not meet the requirement (8 characters);
    // yellow — accepted, but easy to guess; green — good.
    let level, text;
    if (pw.length < PW_MIN) { level = 'is-bad'; text = t('auth.pwTooShort', { n: PW_MIN }); }
    else if (isCommonPassword(pw)) { level = 'is-bad'; text = t('auth.pwCommon'); }
    else if (score <= 2) { level = 'is-ok'; text = t('auth.pwFair'); }
    else { level = 'is-strong'; text = t('auth.pwStrong'); }
    bar.className = 'pw-strength-fill ' + level;
    label.className = 'pw-strength-label ' + level;
    label.textContent = text;
  }

  async function handleRegister() {
    clearError();
    // Sign-up asks for four things. The name people see starts as the
    // username; "who are you" and the rest are asked after the first sign-in
    // (onboarding.js), where they can be skipped.
    const username = $('registerUsername').value.trim();
    const email = $('registerEmail').value.trim();
    const password = $('registerPassword').value;
    const phone = $('registerPhone').value.trim();
    if (!username || !email || !password) {
      setError(t('auth.errFillAll'), 'error', firstEmpty('registerUsername', 'registerEmail', 'registerPassword'));
      return;
    }
    if (!USERNAME_SHAPE.test(username)) {
      setError(t('auth.usernameRule'), 'error', 'registerUsername');
      return;
    }
    if (usernameState === 'taken') {
      setError(t('auth.usernameTaken'), 'error', 'registerUsername');
      return;
    }
    if (password.length < PW_MIN) {
      setError(t('auth.pwTooShort', { n: PW_MIN }), 'error', 'registerPassword');
      return;
    }
    if (isCommonPassword(password)) {
      setError(t('auth.pwCommon'), 'error', 'registerPassword');
      return;
    }
    if (!$('registerTerms').checked) {
      setError(t('auth.termsNeeded'), 'error', 'registerTerms');
      return;
    }
    try {
      // Отговорът "откъде чу за нас" е даден още във въпросника при първото
      // отваряне — пътува с регистрацията, вместо да се пита пак.
      await register(username, email, password, 'student', username, phone, null);
      pendingVerifyEmail = email;
      pendingVerifyPassword = password;
      showForm('verify');
    } catch (err) {
      setError(err.message);
    }
  }

  async function handleLogin() {
    clearError();
    const identifier = $('loginEmail').value.trim();
    const password = $('loginPassword').value;
    if (!identifier || !password) {
      setError(t('auth.errFillLogin'), 'error', firstEmpty('loginEmail', 'loginPassword'));
      return;
    }
    // After many wrong passwords in a row the server also asks for a code it
    // emailed (SEC-05). The box appears only then, under the password.
    const codeBox = $('loginCodeField');
    const code = codeBox.classList.contains('hidden') ? '' : $('loginCode').value.trim();
    if (!codeBox.classList.contains('hidden') && !code) {
      setError(t('auth.errEnterCode'), 'error', 'loginCode');
      return;
    }
    try {
      await login(identifier, password, $('loginRemember').checked, code);
      codeBox.classList.add('hidden');
      $('loginCode').value = '';
    } catch (err) {
      if (err.detail && err.detail.needs === 'email_code') {
        codeBox.classList.remove('hidden');
        setNotice(t('auth.loginCodeSent'));
        $('loginCode').focus();
        return;
      }
      setError(err.message, 'error', codeBox.classList.contains('hidden') ? undefined : 'loginCode');
    }
  }

  async function handleVerify() {
    clearError();
    const code = $('verifyCode').value.trim();
    if (!code || !pendingVerifyEmail) {
      setError(t('auth.errEnterCode'), 'error', 'verifyCode');
      return;
    }
    try {
      const result = await verifyEmail(pendingVerifyEmail, code, pendingVerifyPassword);
      if (result.status === 'phone_verification_required') {
        pendingPhoneEmail = pendingVerifyEmail;
        showForm('verifyPhone');
        setNotice(t(result.sms_sent ? 'auth.phoneCodeSent' : 'auth.phoneCodeUnavailable'));
      } else {
        _setSession(result.token, result.user, true);
        pendingVerifyEmail = null;
        pendingVerifyPassword = null;
      }
    } catch (err) {
      setError(err.message, 'error', 'verifyCode');
    }
  }

  async function handleVerifyPhone() {
    clearError();
    const code = $('verifyPhoneCode').value.trim();
    if (!code || !pendingPhoneEmail) {
      setError(t('auth.errEnterCode'), 'error', 'verifyPhoneCode');
      return;
    }
    try {
      await verifyRegistrationPhone(pendingPhoneEmail, code);
      pendingVerifyEmail = null;
      pendingVerifyPassword = null;
      pendingPhoneEmail = null;
    } catch (err) {
      setError(err.message);
    }
  }

  async function handleResendPhoneCode() {
    if (!pendingPhoneEmail) return;
    clearError();
    try {
      const result = await resendRegistrationPhone(pendingPhoneEmail);
      setNotice(t(result.sms_sent ? 'auth.phoneCodeSent' : 'auth.phoneCodeUnavailable'));
    } catch (err) {
      setError(err.message);
    }
  }

  async function handleResend() {
    if (!pendingVerifyEmail) return;
    clearError();
    try {
      await resendCode(pendingVerifyEmail);
      setNotice(t('auth.newCodeSent'));
    } catch (err) {
      setError(err.message);
    }
  }

  async function handleForgot() {
    clearError();
    const email = $('forgotEmail').value.trim();
    if (!email) {
      setError(t('auth.errEnterEmail'), 'error', 'forgotEmail');
      return;
    }
    try {
      await forgotPassword(email);
      pendingResetEmail = email;
      showForm('reset');
      setNotice(t('auth.resetCodeSentMaybe'));
    } catch (err) {
      setError(err.message);
    }
  }

  async function handleReset() {
    clearError();
    const code = $('resetCode').value.trim();
    const password = $('resetPassword').value;
    if (!pendingResetEmail || !code || !password) {
      setError(t('auth.errFillReset'), 'error', firstEmpty('resetCode', 'resetPassword'));
      return;
    }
    try {
      await resetPassword(pendingResetEmail, code, password);
      pendingResetEmail = null;
      $('loginEmail').value = '';
      showForm('login');
      setNotice(t('auth.passwordChanged'));
    } catch (err) {
      setError(err.message);
    }
  }

  async function handleResendReset() {
    if (!pendingResetEmail) return;
    clearError();
    try {
      await forgotPassword(pendingResetEmail);
      setNotice(t('auth.resetCodeSent'));
    } catch (err) {
      setError(err.message);
    }
  }

  function handleLogout() {
    logout(true);
  }

  function resetFormsOnLogout(e) {
    // Only touch the entry gate on a real login or an explicit "Log out" click —
    // a silent session-expiry logout (401) must not interrupt whatever's on screen.
    if (e.detail.loggedIn || e.detail.showGate) updateEntryGateVisibility();
    if (e.detail.loggedIn) return;
    ['loginForm', 'registerForm', 'verifyForm', 'verifyPhoneForm', 'forgotForm', 'resetForm'].forEach(id => {
      $(id).querySelectorAll('input:not([type="radio"]):not([type="checkbox"])').forEach(i => { i.value = ''; });
    });
    $('loginRemember').checked = false;
    $('registerPwStrength').classList.add('hidden');
    $('resetPwStrength').classList.add('hidden');
    usernameState = 'unknown';
    usernameStatus(null);
    pendingVerifyEmail = null;
    pendingVerifyPassword = null;
    pendingPhoneEmail = null;
    pendingResetEmail = null;
    showForm('welcome');
  }

  function init() {
    if ($('googleSignIn')) $('googleSignIn').addEventListener('click', startGoogle);
    revealGoogleIfAvailable();
    document.querySelectorAll('.role-choice').forEach(btn => {
      btn.addEventListener('click', () => chooseRole(btn.dataset.role));
    });
    if (window.CLIMBY_DESKTOP && window.CLIMBY_DESKTOP.onSignIn) {
      window.CLIMBY_DESKTOP.onSignIn(receiveDesktopSignIn);
    }
    updateEntryGateVisibility();
    window.addEventListener('climby:auth-changed', resetFormsOnLogout);
    // Decision 8: a guest gets no ClimbAI. One class lets the page swap every
    // AI control for the "Sign in or sign up" button (style.css, data-ai-only).
    const markGuest = () => document.documentElement.classList.toggle('is-guest', !isLoggedIn());
    markGuest();
    window.addEventListener('climby:auth-changed', markGuest);
    document.addEventListener('click', e => {
      const btn = e.target.closest && e.target.closest('[data-ai-signin]');
      if (!btn) return;
      const chat = $('chatPanel');
      if (chat && !chat.classList.contains('hidden') && window.Chat && Chat.close) Chat.close();
      openGate(btn.dataset.aiSignin);
    });
    renewIfOld();
    document.addEventListener('visibilitychange', () => { if (!document.hidden) renewIfOld(); });
    setInterval(renewIfOld, 6 * 60 * 60 * 1000);   // a window left open for days

    $('entrySkip').addEventListener('click', skipEntryGate);
    $('entryGateBack').addEventListener('click', () => { 
      if (!BACK_TO[current]) return;
      showForm(BACK_TO[current]);
      // the button may just have hidden itself: the keyboard goes on from the
      // first thing on the step it led to
      const step = current === 'welcome' ? 'welcomeMenu' : `${current}Form`;
      const next = $(step).querySelector('button, input');
      if (next) next.focus();
    });
    // Typing into a field marked invalid takes the mark off it; the message
    // stays until the next attempt.
    $('entryGate').addEventListener('input', e => {
      if (e.target.getAttribute && e.target.getAttribute('aria-invalid') === 'true') {
        e.target.removeAttribute('aria-invalid');
      }
    });
    $('checklistLoginBtn').addEventListener('click', () => openGate('login'));

    $('showRegister').addEventListener('click', e => { e.preventDefault(); showForm('register'); loadCommonPasswords(); });
    $('showLogin').addEventListener('click', e => { e.preventDefault(); showForm('login'); });
    $('showForgot').addEventListener('click', e => { e.preventDefault(); showForm('forgot'); $('forgotEmail').focus(); });
    $('showLoginFromForgot').addEventListener('click', e => { e.preventDefault(); showForm('login'); });
    $('resendCodeLink').addEventListener('click', e => { e.preventDefault(); handleResend(); });
    $('resendPhoneCodeLink').addEventListener('click', e => { e.preventDefault(); handleResendPhoneCode(); });
    $('resendResetLink').addEventListener('click', e => { e.preventDefault(); handleResendReset(); });

    $('loginBtn').addEventListener('click', () => _withBusy($('loginBtn'), handleLogin));
    $('registerBtn').addEventListener('click', () => _withBusy($('registerBtn'), handleRegister));
    $('verifyBtn').addEventListener('click', () => _withBusy($('verifyBtn'), handleVerify));
    $('verifyPhoneBtn').addEventListener('click', () => _withBusy($('verifyPhoneBtn'), handleVerifyPhone));
    $('forgotBtn').addEventListener('click', () => _withBusy($('forgotBtn'), handleForgot));
    $('resetBtn').addEventListener('click', () => _withBusy($('resetBtn'), handleReset));
    $('logoutBtn').addEventListener('click', handleLogout);

    $('welcomeStart').addEventListener('click', () => { showForm('register'); loadCommonPasswords(); $('registerUsername').focus(); });
    $('welcomeLogin').addEventListener('click', () => { showForm('login'); $('loginEmail').focus(); });
    $('welcomeGuest').addEventListener('click', skipEntryGate);
    $('welcomeGoogle').addEventListener('click', startGoogle);
    showForm('welcome');

    _submitOnEnter('loginForm', 'loginBtn');
    // A different account is a fresh start: the emailed code belonged to the last one.
    $('loginEmail').addEventListener('input', () => {
      $('loginCodeField').classList.add('hidden');
      $('loginCode').value = '';
    });
    _submitOnEnter('registerForm', 'registerBtn');
    _submitOnEnter('verifyForm', 'verifyBtn');
    _submitOnEnter('verifyPhoneForm', 'verifyPhoneBtn');
    _submitOnEnter('forgotForm', 'forgotBtn');
    _submitOnEnter('resetForm', 'resetBtn');

    $('registerUsername').addEventListener('input', checkUsernameSoon);
    $('registerEmail').addEventListener('blur', suggestUsernameFromEmail);
    // E-mail and phone: said when the field is left, not while it is first being
    // typed ("that is not an address" three letters in is noise). Once a
    // message is showing it is re-checked on every key, so it goes away the
    // moment the field is right.
    const watch = (inputId, statusId, problem) => {
      const input = $(inputId), status = $(statusId);
      const check = () => {
        const key = input.value.trim() ? problem(input.value.trim()) : null;
        status.textContent = key ? t(key) : '';
        status.classList.toggle('hidden', !key);
        status.classList.toggle('is-bad', !!key);
      };
      input.addEventListener('blur', check);
      input.addEventListener('input', () => { if (!status.classList.contains('hidden')) check(); });
    };
    watch('registerEmail', 'registerEmailStatus', v => (/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(v) ? null : 'auth.emailLooksOff'));
    watch('registerPhone', 'registerPhoneStatus', v => (/^\+?[\d\s().-]{7,}$/.test(v) ? null : 'auth.phoneLooksOff'));
    $('registerPassword').addEventListener('focus', loadCommonPasswords);
    $('resetPassword').addEventListener('focus', loadCommonPasswords);
    $('registerPassword').addEventListener('input', () =>
      updatePwStrength('registerPassword', 'registerPwStrength', 'registerPwBar', 'registerPwLabel'));
    $('resetPassword').addEventListener('input', () =>
      updatePwStrength('resetPassword', 'resetPwStrength', 'resetPwBar', 'resetPwLabel'));
  }

  // --- Google ---------------------------------------------------------------
  //
  // The browser leg has to happen in the REAL browser: Google refuses to run its
  // consent screen inside an embedded webview, so an in-app window would only
  // ever show an error.
  const NONCE_KEY = 'climby-oauth-nonce';

  // The button stays hidden until the server says the flow exists here. It is a
  // cheap request and it fails closed: no answer, no button, and the password
  // form — which always works — is untouched either way.
  function revealGoogleIfAvailable() {
    const block = $('googleBlock');
    if (!block) return;
    // Only the desktop shell can catch climby://auth. In a browser the tab would
    // reach the end of the flow and stop there, with the token undeliverable —
    // a button that looks like it works and does not.
    if (!(window.CLIMBY_DESKTOP && window.CLIMBY_DESKTOP.onSignIn)) return;
    fetch(BACKEND + '/auth/providers')
      .then(res => (res.ok ? res.json() : Promise.reject(res.status)))
      .then(info => { if (info && info.google) { block.classList.remove('hidden'); $('welcomeGoogle').classList.remove('hidden'); } })
      .catch(() => { /* asleep or unreachable: leave it hidden */ });
  }

  // SHA-256 in base64url without padding, as oauth.nonce_hash makes it.
  async function nonceHash(nonce) {
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(nonce));
    return btoa(String.fromCharCode(...new Uint8Array(digest))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }

  async function startGoogle() {
    // A value only this copy of Climby knows. Its hash travels to the server and
    // comes back in the climby:// link, and a link that does not carry it is ignored
    // below — otherwise a link someone mails you signs your app into their
    // account, and everything you write afterwards lands in their profile.
    // crypto.getRandomValues, not Math.random: this is a security token, and
    // Math.random's next output can be derived from its previous ones. 128 bits,
    // hex — which also keeps it inside the character set the server accepts.
    const bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    const nonce = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
    try { sessionStorage.setItem(NONCE_KEY, nonce); } catch { /* private mode: the check below fails closed */ }
    // v=3: the link brings back a one-time code and only the hash of the nonce.
    // The nonce itself is never in an address; it goes with the exchange below.
    window.open(BACKEND + '/auth/google/start?v=3&app=' + await nonceHash(nonce), '_blank');
  }

  // The desktop shell catches climby://auth and hands the payload here.
  async function receiveDesktopSignIn(payload) {
    if (!payload || !payload.code) return;
    let expected = null;
    try { expected = sessionStorage.getItem(NONCE_KEY); } catch { /* nothing remembered */ }
    if (!expected || payload.nonce !== await nonceHash(expected)) {
      // We never asked for this sign-in. Say nothing and change nothing.
      return;
    }
    try { sessionStorage.removeItem(NONCE_KEY); } catch { /* it was one-use anyway */ }

    // The link carried a 60-second, one-use code. Only this copy of the app
    // knows the nonce that goes with it, so a program that caught the link
    // has nothing it can use.
    fetch(BACKEND + '/auth/google/exchange', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code: payload.code, nonce: expected }),
    })
      .then(res => (res.ok ? res.json() : Promise.reject(res.status)))
      .then(data => {
        _setSession(data.token, data.user, true);
        if (data.is_new) showRoleChoice();
        else hideEntryGate();
      })
      .catch(googleFailed);
  }

  // The message has its place in the sign-in card, which the menu hides.
  function googleFailed() {
    if (current === 'welcome') showForm('login');
    setError(t('auth.googleFailed'));
  }

  function showRoleChoice() {
    current = 'role';
    clearError();
    $('entrySkip').classList.add('hidden');
    ['loginForm', 'registerForm', 'verifyForm'].forEach(id => {
      if ($(id)) $(id).classList.add('hidden');
    });
    if ($('roleForm')) $('roleForm').classList.remove('hidden');
    // the role question lives in the card, which the welcome screen hides
    $('welcomePanel').classList.add('hidden');
    $('entryGateBack').classList.add('hidden');
    $('entryGateCard').classList.remove('hidden');
    // The gate has to be re-opened, not merely left alone. _setSession fires
    // climby:auth-changed, whose listener sees a signed-in user and closes the
    // gate — and #roleForm lives inside it. Without this line the question is
    // asked into a hidden overlay and every Google account silently stays a
    // student, which is the one thing this screen exists to prevent.
    showEntryGate();
  }

  function chooseRole(role) {
    // The one question a Google sign-up hasn't answered yet. Asked here, not
    // after: the server refuses the role without it.
    if ($('roleTerms') && !$('roleTerms').checked) {
      $('roleTermsError').classList.remove('hidden');
      return;
    }
    if ($('roleTermsError')) $('roleTermsError').classList.add('hidden');
    // The answer is remembered locally whatever the server says: the person is
    // already signed in, and a failed request here must not trap them on this
    // screen. The role is final once answered; a wrong one is fixed by writing
    // to us, which beats a dead end.
    fetch(BACKEND + '/auth/role', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + getToken() },
      body: JSON.stringify({ role, accept_terms: true }),
    }).finally(() => {
      // If the session ended while this was in flight (an expired token
      // elsewhere logs out silently), writing the cached user back would leave a
      // user record with no token — getUser() answering while isLoggedIn() says
      // no. Better to leave nothing behind; the server holds the real role.
      if (!getToken()) return;
      const user = getUser() || {};
      user.role = role;
      user.role_locked = true;
      const store = localStorage.getItem(TOKEN_KEY) ? localStorage : sessionStorage;
      store.setItem(USER_KEY, JSON.stringify(user));
      if ($('roleForm')) $('roleForm').classList.add('hidden');
      // answered here already: the questions after sign-in start from the next one
      try { sessionStorage.setItem('climby-role-asked', '1'); } catch { /* asked twice, at worst */ }
      hideEntryGate();
      window.dispatchEvent(new CustomEvent('climby:auth-changed', { detail: { loggedIn: true, user } }));
    });
  }

  // After a password change the server hands back a fresh token; every other
  // session is over. Keep the same storage as before (remembered or not).
  // remember: pass it when the stored token may already be gone (a 401 in
  // between clears it), otherwise it is read from where the token is now.
  function replaceSession(token, user, remember) {
    _setSession(token, user, typeof remember === 'boolean' ? remember : !!localStorage.getItem(TOKEN_KEY));
  }

  // Same session, newer token: no sign-in to announce, nothing to repaint.
  function swapToken(token) {
    const store = localStorage.getItem(TOKEN_KEY) ? localStorage : sessionStorage;
    if (store.getItem(TOKEN_KEY)) store.setItem(TOKEN_KEY, token);
  }

  // Sessions last 7 days and renew while the app is used (SEC-12). The token
  // says when it was made; once it is a day old the app asks for a fresh one,
  // so someone who opens Climby each week stays signed in, and a lost laptop
  // goes cold a week after its last use. Tokens from before this change carry
  // no date and are swapped at once.
  const RENEW_AFTER_MS = 24 * 60 * 60 * 1000;
  let renewing = false;
  function tokenAgeMs(token) {
    try {
      const part = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
      const iat = JSON.parse(atob(part)).iat;
      return typeof iat === 'number' ? Date.now() - iat * 1000 : Infinity;
    } catch { return 0; }   // unreadable: leave it to the server to judge
  }
  async function renewIfOld() {
    const token = getToken();
    if (!token || renewing || tokenAgeMs(token) < RENEW_AFTER_MS) return;
    renewing = true;
    try {
      const res = await fetch(BACKEND + '/auth/refresh', {
        method: 'POST', headers: { Authorization: 'Bearer ' + token },
      });
      if (res.ok) {
        const data = await res.json();
        // signed out, or signed in as someone else, while it was on its way
        if (data && data.token && getToken() === token) swapToken(data.token);
      }
      // a 401 is not handled here: the next ordinary request meets it and
      // signs out the usual way
    } catch { /* offline: try again next time the app comes to the front */ }
    finally { renewing = false; }
  }

  // The profile changed (grade, town); the stored user should say so too,
  // without a new token and without re-announcing a sign-in.
  function updateUser(user) {
    const store = localStorage.getItem(TOKEN_KEY) ? localStorage : sessionStorage;
    store.setItem(USER_KEY, JSON.stringify(user));
    window.dispatchEvent(new CustomEvent('climby:user-updated', { detail: { user } }));
  }

  return { getToken, getUser, getRole, isLoggedIn, logout, init, openEntryGate: openGate, replaceSession, swapToken, updateUser };
})();

// Модулите се пишат като `const X = (() => {...})()`, а `const` на най-горно ниво
// НЕ става свойство на window — попада в лексикалната среда на скрипта. Затова
// проверки от вида `window.Auth && ...` в други файлове мълчаливо виждаха
// "няма Auth" и се отказваха: фокус сесиите не се записваха на никого, а менюто
// не скриваше чуждите роли. Затова връзката се прави тук изрично.
window.Auth = Auth;

document.addEventListener('DOMContentLoaded', Auth.init);
