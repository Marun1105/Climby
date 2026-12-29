// support.js: "Report a problem" (GAP-01).
//
// One form, opened from the menu above the account, from Settings › Help &
// contact, and from "Report this" under an error that is Climby's fault. It asks
// for the kind of problem, the screen, what happened, what should have happened
// and how often. The kind and what happened are required; the screen is filled in.
const Support = (() => {
  const $ = id => document.getElementById(id);
  const BACKEND = window.CLIMBY_BACKEND;

  async function send(path, method, body) {
    const headers = { 'Content-Type': 'application/json' };
    const token = window.Auth && Auth.isLoggedIn() && Auth.getToken();
    if (token) headers.Authorization = `Bearer ${token}`;
    const res = await Net.fetch(BACKEND + path, { method, headers, body: JSON.stringify(body) });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : t('help.reportFailed'));
    return data;
  }

  // What to say when it fails. The errors made above and in net.js are written
  // for people; the browser's own (TypeError, AbortError) say "Failed to fetch".
  const why = err => (err.name === 'Error' && err.message) || t('help.reportFailed');

  // The operating system in a word, and whether this is the app or a browser.
  // Not the full user agent: that is more than a bug report needs.
  function platform() {
    const ua = navigator.userAgent;
    const os = /Windows/.test(ua) ? 'Windows'
      : /Android/.test(ua) ? 'Android'
      : /iPhone|iPad|iPod/.test(ua) ? 'iOS'
      : /CrOS/.test(ua) ? 'ChromeOS'
      : /Mac OS X/.test(ua) ? 'macOS'
      : /Linux/.test(ua) ? 'Linux' : 'other';
    return `${os}, ${window.CLIMBY_DESKTOP ? 'desktop app' : 'browser'}`;
  }

  async function version() {
    const bridge = window.CLIMBY_DESKTOP;
    if (bridge && typeof bridge.version === 'function') {
      try { return String(await bridge.version()); } catch { /* fall through */ }
    }
    // On the web the service worker's shell cache names the build.
    try {
      const shell = (await caches.keys()).find(k => k.startsWith('climby-shell-'));
      if (shell) return 'web ' + shell.slice('climby-shell-'.length);
    } catch { /* no caches on this page */ }
    return 'web';
  }

  function screen() {
    const view = window.Nav && Nav.currentView ? Nav.currentView() : '';
    return /^[\w-]{1,40}$/.test(view) ? view : 'unknown';
  }

  async function facts() {
    const lang = (window.I18n && I18n.get()) || document.documentElement.lang || '';
    return { app_version: await version(), platform: platform(), lang: /^[a-z]{2}$/.test(lang) ? lang : null };
  }

  // ------------------------------------------------------------------ the form
  let opening = 0;              // which opening the form belongs to now
  let who = '';                 // whose words are in it

  const userId = () => { const u = window.Auth && Auth.getUser(); return u ? String(u.id) : ''; };
  const chosen = name => { const r = $('reportForm').querySelector(`[name="${name}"]:checked`); return r ? r.value : ''; };
  const choose = (name, value) => $('reportForm').querySelectorAll(`[name="${name}"]`).forEach(r => { r.checked = r.value === value; });

  // Everything a person fills in, in one place: whatever is kept, cleared or
  // put back is the whole form, never one field of it.
  function read() {
    return { kind: chosen('kind'), screen: $('reportWhere').value, note: $('reportNote').value.trim(),
             expected: $('reportExpected').value.trim(), frequency: chosen('often') };
  }
  function write(form) {
    choose('kind', form.kind);
    $('reportWhere').value = form.screen;
    $('reportNote').value = form.note;
    $('reportExpected').value = form.expected;
    choose('often', form.frequency);
  }
  const clear = () => write({ kind: '', screen: 'other', note: '', expected: '', frequency: '' });
  const started = form => !!(form.note || form.expected);

  // A report that failed comes back. If another is being written by then, its
  // choices stand and the words of both are kept.
  function putBack(old) {
    const now = read();
    if (!started(now)) { write({ ...old, kind: now.kind || old.kind }); return; }
    const both = id => (a, b) => [a, b].filter(Boolean).join('\n\n').slice(0, $(id).maxLength);
    write({ kind: now.kind || old.kind, screen: now.screen, note: both('reportNote')(old.note, now.note),
            expected: both('reportExpected')(old.expected, now.expected), frequency: now.frequency || old.frequency });
  }

  function listScreens() {
    const role = window.Auth && Auth.isLoggedIn() && Auth.getRole ? Auth.getRole() : '';
    const own = role === 'parent' ? ['week'] : role === 'teacher' ? ['myclasses'] : ['home'];
    const names = [...own, 'tutor', 'checklist', 'focus', 'history', 'crew'].map(v => [v, t('nav.' + v)])
      .concat(['settings', 'sign-in', 'other'].map(v => [v, t('help.where.' + v)]));
    const kept = $('reportWhere').value;
    $('reportWhere').replaceChildren(...names.map(([value, text]) => Object.assign(document.createElement('option'), { value, textContent: text })));
    pickScreen(kept);
  }
  function pickScreen(view) {
    $('reportWhere').value = view;
    if (!$('reportWhere').value) $('reportWhere').value = 'other';
  }

  // Unsent words belong to whoever wrote them, not to the next one here.
  function forgetOthers() {
    if (who === userId()) return;
    who = userId();
    opening++;
    clear();
    ready();
    closeReport();
  }

  function ready() {
    $('reportFields').disabled = false;
    $('reportSend').disabled = false;
    $('reportSend').textContent = t('help.reportSend');
  }

  function missing(field, on) {
    $(field + 'Error').classList.toggle('hidden', !on);
    if (field === 'reportNote') $('reportNote').setAttribute('aria-invalid', String(on));
  }

  function openReport(where) {
    if (window.Nav) Nav.closeSidebar();
    forgetOthers();
    opening++;
    listScreens();
    // The last one is still on its way with its words: this is a new report.
    const sending = $('reportSend').disabled;
    ready();
    if (sending || !started(read())) { clear(); pickScreen(where || screen()); }
    missing('reportKind', false);
    missing('reportNote', false);
    $('reportError').classList.add('hidden');
    $('reportDone').classList.add('hidden');
    $('reportForm').classList.remove('hidden');
    $('reportPanel').classList.remove('hidden');
    $('reportPanel').scrollTop = 0;
    // The tour offer would sit on top of Send.
    window.dispatchEvent(new CustomEvent('climby:report-opened'));
  }

  function closeReport() { $('reportPanel').classList.add('hidden'); }

  async function submitReport(e) {
    e.preventDefault();
    const btn = $('reportSend');
    if (btn.disabled) return;
    const form = read();
    missing('reportKind', !form.kind);
    missing('reportNote', !form.note);
    if (!form.kind) { $('reportForm').querySelector('[name="kind"]').focus(); return; }
    if (!form.note) { $('reportNote').focus(); return; }
    const mine = opening, from = who;
    btn.disabled = true;
    btn.textContent = t('help.reportSending');
    $('reportFields').disabled = true;    // changes made now would not be in it
    $('reportError').classList.add('hidden');
    try {
      const filled = Object.fromEntries(Object.entries(form).filter(([, value]) => value));
      await send('/support/problem', 'POST', { ...await facts(), ...filled });
      if (mine !== opening) return;       // the form holds another report by now
      // Unless an earlier one failed meanwhile and put its words back.
      const now = read();
      if (now.note === form.note && now.expected === form.expected) clear();
      $('reportForm').classList.add('hidden');
      $('reportDone').classList.remove('hidden');
      $('reportPanel').scrollTop = 0;
      $('reportThanks').focus();
    } catch (err) {
      if (from !== who) return;           // somebody else is signed in now
      // What they wrote stays in the form, also when the window is closed.
      if (mine !== opening) putBack(form);
      if (mine !== opening || $('reportPanel').classList.contains('hidden')) {
        if (window.Toast) Toast.show(t('help.reportNotSent'));
        return;
      }
      $('reportError').textContent = why(err);
      $('reportError').classList.remove('hidden');
    } finally {
      if (mine === opening) {
        ready();
        // A disabled button drops the focus; the next step is to try again.
        if (!$('reportError').classList.contains('hidden')) btn.focus();
      }
    }
  }

  // "Report this" under an error. Only for one that is Climby's fault: a limit,
  // a missing sign-in or no internet is not a problem with the app.
  // `status` is the answer's HTTP status, or 'slow' when there was none in time.
  // `where`: the screen it belongs to, when that is not the page underneath.
  function offer(under, status, where) {
    if (!(status === 'slow' || status === 200 || status >= 500)) return;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'report-this';
    btn.textContent = t('help.reportThis');
    btn.addEventListener('click', () => openReport(where));
    under.append(btn);
  }

  function init() {
    if (!$('reportForm')) return;
    $('reportOpen').addEventListener('click', () => openReport());
    $('helpReportBtn').addEventListener('click', () => openReport());
    $('reportForm').addEventListener('change', () => { if (chosen('kind')) missing('reportKind', false); });
    $('reportNote').addEventListener('input', () => { if ($('reportNote').value.trim()) missing('reportNote', false); });
    $('reportClose').addEventListener('click', closeReport);
    $('reportDoneBtn').addEventListener('click', closeReport);
    $('reportForm').addEventListener('submit', submitReport);
    $('reportPanel').addEventListener('click', e => { if (e.target === e.currentTarget) closeReport(); });
    // On the document, not the window: a click on plain text or a disabled button
    // leaves the focus on the page, and Escape would close the chat behind.
    document.addEventListener('keydown', e => {
      if ($('reportPanel').classList.contains('hidden')) return;
      if (e.key === 'Escape') { e.stopImmediatePropagation(); closeReport(); }   // crew.js listens here too
      else if (e.key === 'Tab' && !$('reportPanel').contains(document.activeElement)) { e.preventDefault(); $('reportClose').focus(); }
    }, true);
    who = userId();
    window.addEventListener('climby:auth-changed', e => {
      // A session that runs out by itself interrupts nobody (auth.js): an open
      // window stays, and its words go the next time it is opened.
      const byItself = !e.detail.loggedIn && !e.detail.showGate;
      if (!byItself || $('reportPanel').classList.contains('hidden')) forgetOthers();
    });
    $('helpMenuBtn').addEventListener('click', () => AccountUI.open('setHelp'));
  }

  return { init, version, platform, offer };
})();

window.Support = Support;
document.addEventListener('DOMContentLoaded', Support.init);
