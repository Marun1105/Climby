// agegate.js — the month and year of birth, and a parent's yes below 14 (PRI-03).
//
// Every student account is asked once for a month and year of birth (the
// first-run questions ask it; this card asks anyone who skipped). Below 14 a
// parent has to allow ClimbAI: the student types a parent's email, the parent
// opens the link beside them and types the code shown here. The server refuses
// the AI until then (ages.py), so this card is the explanation, not the lock.
//
// Only ClimbAI waits. The rest of the app (homework, focus, friends) works as
// usual; the card opens when the student goes to ClimbAI, and "Not now" closes
// it again. Parents and teachers never see it.
const AgeGate = (() => {
  const $ = id => document.getElementById(id);
  const BACKEND = window.CLIMBY_BACKEND;
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);

  const ICONS = {
    cake: '<path d="M4 20h16M5 20v-7a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v7"/><path d="M5 15.5c1.2 1 2.3 1 3.5 0s2.3-1 3.5 0 2.3 1 3.5 0 2.3-1 3.5 0"/><path d="M12 11V8"/><path d="M12 4.5c.9.9.9 2 0 2.6-.9-.6-.9-1.7 0-2.6z"/>',
    parent: '<circle cx="9" cy="7" r="3"/><path d="M3.5 20a5.5 5.5 0 0 1 11 0"/><circle cx="17" cy="10" r="2.2"/><path d="M14.8 20a4 4 0 0 1 6.7-3"/>',
    mail: '<rect x="3" y="5" width="18" height="14" rx="2.5"/><path d="m3.8 6.8 8.2 6 8.2-6"/>',
    check: '<circle cx="12" cy="12" r="9"/><path d="m8.2 12.3 2.6 2.6 5-5.2"/>',
  };
  const icon = name => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name]}</svg>`;

  let poll = 0;
  let checking = false;
  let pending = null;    // the server's answer while ClimbAI waits, else null
  let wanted = false;    // the student went to ClimbAI before the answer came
  // 'unknown' until a check has answered, then 'clear' (the tour's offer waits
  // for it) — also while ClimbAI waits, because nothing else does.
  let gateState = 'unknown';
  function settle() {
    if (gateState === 'clear') return;
    gateState = 'clear';
    window.dispatchEvent(new CustomEvent('climby:age-gate-clear'));
  }

  async function api(path, options = {}) {
    try {
      const res = await Net.fetch(BACKEND + path, {
        ...options,
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${Auth.getToken()}`, ...(options.headers || {}) },
      });
      const data = await res.json().catch(() => ({}));
      return { ok: res.ok, status: res.status, data };
    } catch { return { ok: false, status: 0, data: {} }; }
  }

  function detail(r) {
    const d = r && r.data && r.data.detail;
    return typeof d === 'string' && d ? d : t('age.errGeneric');
  }

  // ---------------------------------------------------------------- open, close
  function isOpen() { return !$('ageGate').classList.contains('hidden'); }

  // Everything behind the card is out of reach for the keyboard and screen
  // readers too, not only hidden by the blur.
  let inerted = [];
  function show() {
    const gate = $('ageGate');
    if (!isOpen()) {
      gate.classList.remove('hidden');
      document.documentElement.classList.add('age-gate-open');
      // Every branch beside the card's own path to <body>; the card's
      // ancestors stay live, or the card would go dead with them.
      inerted = [];
      for (let node = gate; node && node !== document.body; node = node.parentElement) {
        for (const sib of node.parentElement.children) {
          if (sib !== node && !sib.inert && sib.tagName !== 'SCRIPT') inerted.push(sib);
        }
      }
      inerted.forEach(el => { el.inert = true; });
    }
  }

  function close() {
    clearInterval(poll);
    poll = 0;
    $('ageGate').classList.add('hidden');
    document.documentElement.classList.remove('age-gate-open');
    inerted.forEach(el => { el.inert = false; });
    inerted = [];
  }

  // The sign-in screen and the first-run questions come first; this waits.
  function waiting() {
    const entry = $('entryGate');
    return document.documentElement.classList.contains('onboarding-open')
      || (entry && !entry.classList.contains('hidden'));
  }

  function setPending(state) {
    pending = state && state.status !== 'ok' ? state : null;
    document.documentElement.classList.toggle('ai-waiting', !!pending);
  }

  async function check() {
    if (!window.Auth || !Auth.isLoggedIn() || Auth.getRole() !== 'student') { setPending(null); close(); settle(); return; }
    if (waiting()) { if (!isOpen()) gateState = 'unknown'; return; }
    if (checking) return;
    checking = true;
    const r = await api('/account/age');
    checking = false;
    // asleep or offline: the server still refuses the tutor; don't hold up the rest
    if (!r.ok) { settle(); return; }
    setPending(r.data);
    settle();
    if (!pending) { if (isOpen() && !$('ageGate').classList.contains('is-done')) close(); return; }
    if (isOpen() || wanted) { wanted = false; paint(pending); }
  }

  function paint(state) {
    if (!state || state.status === 'ok') { close(); return; }
    show();
    if (state.status === 'needs_birth') birthStep();
    else parentStep(state.check || { status: 'none' });
  }

  // Called on the way into ClimbAI (the chat, the ClimbAI page). True when
  // ClimbAI waits: the card is shown instead and the caller stops there.
  function blocksAI() {
    if (!window.Auth || !Auth.isLoggedIn() || Auth.getRole() !== 'student') return false;
    if (gateState === 'unknown') { wanted = true; check(); return false; }
    if (!pending) return false;
    if (!isOpen()) paint(pending);
    return true;
  }

  function card(iconName, titleKey, bodyHtml, inner, vars) {
    const c = $('ageGateCard');
    c.innerHTML = `
      <div class="onboarding-icon age-gate-icon">${icon(iconName)}</div>
      <h2 id="ageGateTitle" class="onboarding-title">${esc(t(titleKey, vars))}</h2>
      <p class="onboarding-body">${bodyHtml}</p>
      ${inner}`;
    return c;
  }

  function say(c, text) {
    const msg = c.querySelector('.age-msg');
    if (!msg) return;
    msg.textContent = text;
    msg.classList.toggle('hidden', !text);
  }

  // Nothing else waits, so the card can always be put away.
  function signOutLink() {
    return `<button class="btn-link" type="button" data-act="later">${esc(t('age.notNow'))}</button>`;
  }

  function wire(c) {
    const later = c.querySelector('[data-act="later"]');
    if (later) later.addEventListener('click', () => close());
  }

  // ---------------------------------------------------------------- month and year
  function birthStep(prefill) {
    clearInterval(poll);
    const lang = (window.I18n && I18n.get()) || 'bg';
    const months = Array.from({ length: 12 }, (_, i) =>
      new Date(2000, i, 1).toLocaleString(lang === 'bg' ? 'bg-BG' : 'en-GB', { month: 'long' }));
    const year = new Date().getFullYear();
    const years = [];
    for (let y = year - 5; y >= year - 30; y--) years.push(y);
    const p = prefill || {};
    const c = card('cake', 'age.birthTitle', esc(t('age.birthBody')), `
      <form class="age-form" novalidate>
        <div class="onboarding-fields">
          <div class="age-row">
            <label class="onboarding-field"><span class="onboarding-label">${esc(t('age.month'))}</span>
              <select class="onboarding-select" name="month" required><option value="">—</option>${months.map((m, i) => `<option value="${i + 1}"${p.month === i + 1 ? ' selected' : ''}>${esc(m)}</option>`).join('')}</select></label>
            <label class="onboarding-field"><span class="onboarding-label">${esc(t('age.year'))}</span>
              <select class="onboarding-select" name="year" required><option value="">—</option>${years.map(y => `<option value="${y}"${p.year === y ? ' selected' : ''}>${y}</option>`).join('')}</select></label>
          </div>
        </div>
        <p class="settings-note is-error age-msg hidden" role="alert"></p>
        <div class="onboarding-actions"><button class="btn-primary" type="submit">${esc(t('age.continue'))}</button></div>
      </form>
      <div class="age-links">${signOutLink()}</div>`);
    wire(c);
    const form = c.querySelector('form');
    form.addEventListener('submit', e => {
      e.preventDefault();
      const month = Number(form.month.value), y = Number(form.year.value);
      if (!month || !y) { say(c, t('age.needBoth')); (month ? form.year : form.month).focus(); return; }
      Net.guardSubmit(form, () => sendBirth(c, month, y, false));
    });
    setTimeout(() => form.month.focus(), 60);
  }

  async function sendBirth(c, month, year, confirm) {
    const r = await api('/account/birth', { method: 'POST', body: JSON.stringify({ birth_month: month, birth_year: year, confirm }) });
    if (r.status === 409 && r.data && r.data.detail && r.data.detail.needs === 'confirm') {
      confirmStep(month, year, r.data.detail);
      return;
    }
    if (!r.ok) { say(c, detail(r)); return; }
    const u = Auth.getUser();
    if (u && Auth.updateUser) Auth.updateUser({ ...u, birth_year: year, birth_month: month });
    setPending(r.data);
    if (pending) paint(pending); else doneStep();
  }

  // An age that does not fit the grade: asked again, never refused.
  function confirmStep(month, year, info) {
    const usual = (info.grade || 0) + 6;
    const c = card('cake', 'age.confirmTitle', esc(t('age.confirmBody', { age: info.age, grade: info.grade, usual })), `
      <div class="onboarding-actions">
        <button class="btn-ghost" type="button" data-act="change">${esc(t('age.change'))}</button>
        <button class="btn-primary" type="button" data-act="yes">${esc(t('age.itsRight'))}</button>
      </div>
      <p class="settings-note is-error age-msg hidden" role="alert"></p>`);
    c.querySelector('[data-act="change"]').addEventListener('click', () => birthStep({ month, year }));
    const yes = c.querySelector('[data-act="yes"]');
    yes.addEventListener('click', () => Net.guardClick(yes, () => sendBirth(c, month, year, true)));
    setTimeout(() => yes.focus(), 60);
  }

  // ---------------------------------------------------------------- a parent's yes
  function parentStep(check) {
    clearInterval(poll);
    if (check.status === 'pending') {
      const code = String(check.code || '');
      const c = card('mail', 'age.codeTitle', esc(t('age.codeBody', { email: check.email || '' })), `
        <p class="age-code" role="img" aria-label="${esc(t('age.codeAria', { code: code.split('').join(' ') }))}">${code.split('').map(d => `<span>${esc(d)}</span>`).join('')}</p>
        <p class="age-wait" role="status"><span class="age-wait-dot" aria-hidden="true"></span>${esc(t('age.waiting'))}</p>
        <div class="age-links">
          <button class="btn-link" type="button" data-act="other">${esc(t('age.other'))}</button>
          ${signOutLink()}
        </div>`);
      wire(c);
      const other = c.querySelector('[data-act="other"]');
      other.addEventListener('click', async () => {
        other.disabled = true;
        await api('/parent-check?purpose=account', { method: 'DELETE' });
        parentStep({ status: 'none' });
      });
      poll = setInterval(async () => {
        if (!isOpen()) { clearInterval(poll); return; }
        if (document.visibilityState !== 'visible') return;
        const r = await api('/account/age');
        if (!r.ok || !isOpen()) return;
        if (r.data.status === 'ok') { clearInterval(poll); setPending(null); doneStep(); }
        else if (r.data.check && r.data.check.status === 'none') parentStep(r.data.check);
      }, 5000);
      setTimeout(() => other.focus(), 60);
      return;
    }
    const c = card('parent', 'age.parentTitle', esc(t('age.parentBody')), `
      <form class="age-form" novalidate>
        <div class="onboarding-fields">
          <label class="onboarding-field"><span class="onboarding-label">${esc(t('age.parentEmail'))}</span>
            <input class="onboarding-input" name="email" type="email" inputmode="email" autocomplete="off" autocapitalize="none" spellcheck="false" maxlength="254" required></label>
        </div>
        <p class="settings-note is-error age-msg hidden" role="alert"></p>
        <div class="onboarding-actions"><button class="btn-primary" type="submit">${esc(t('age.send'))}</button></div>
      </form>
      <div class="age-links">${signOutLink()}</div>`);
    wire(c);
    const form = c.querySelector('form');
    form.addEventListener('submit', e => {
      e.preventDefault();
      const email = form.email.value.trim();
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
        form.email.setAttribute('aria-invalid', 'true');
        say(c, t('age.badEmail'));
        form.email.focus();
        return;
      }
      form.email.removeAttribute('aria-invalid');
      Net.guardSubmit(form, async () => {
        const lang = (window.I18n && I18n.get()) || 'bg';
        const r = await api('/parent-check?purpose=account', { method: 'POST', body: JSON.stringify({ email, lang }) });
        if (!r.ok) { say(c, detail(r)); form.email.focus(); return; }
        if (r.data.status === 'allowed') { setPending(null); doneStep(); return; }
        parentStep(r.data);
      });
    });
    setTimeout(() => form.email.focus(), 60);
  }

  function doneStep() {
    clearInterval(poll);
    const c = card('check', 'age.doneTitle', esc(t('age.doneBody')), `
      <div class="onboarding-actions"><button class="btn-primary" type="button" data-act="start">${esc(t('age.start'))}</button></div>`);
    $('ageGate').classList.add('is-done');
    const start = c.querySelector('[data-act="start"]');
    start.addEventListener('click', () => {
      $('ageGate').classList.remove('is-done'); close();
      if (window.Chat) Chat.open();
    });
    setTimeout(() => start.focus(), 60);
  }

  // ---------------------------------------------------------------- wiring
  function init() {
    if (!$('ageGate')) return;
    const later = () => setTimeout(check, 0);   // after onboarding has had its say
    window.addEventListener('climby:auth-changed', e => {
      if (e.detail && e.detail.loggedIn) { gateState = 'unknown'; later(); }
      else { setPending(null); close(); settle(); }
    });
    // Escape puts the card away: only ClimbAI waits behind it
    document.addEventListener('keydown', e => { if (e.key === 'Escape' && isOpen()) close(); });
    // the ClimbAI page shows a short "waiting" note in place of the camera
    // (style.css, .ai-waiting); its button opens this card
    document.addEventListener('click', e => {
      if (e.target.closest('[data-ai-wait-open]')) blocksAI();
    });
    // back to the app after a while: the parent may have answered, or withdrawn
    document.addEventListener('visibilitychange', () => { if (!document.hidden) check(); });
    window.addEventListener('climby:entry-gate-closed', later);
    window.addEventListener('climby:onboarding-done', later);
    // a profile edit elsewhere must not repaint a card mid-answer
    window.addEventListener('climby:user-updated', () => { if (!isOpen()) later(); });
    // the language changes inside this very window; ask the server again and repaint
    window.addEventListener('climby:lang-changed', () => { if (isOpen()) check(); });
    later();
  }

  document.addEventListener('DOMContentLoaded', init);
  return { check, blocksAI, state: () => gateState };
})();

window.AgeGate = AgeGate;
