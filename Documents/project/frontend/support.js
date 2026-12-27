// support.js — Settings › Help & contact (GAP-01), and the report window.
//
// In Settings "Report a problem" is one tap. The report is filed at once with
// the screen underneath Settings, the app version and the kind of device; only
// then is the person thanked and offered a box to say more. Closing Settings at
// that point loses nothing, because the report already exists.
//
// The same report has a button in the menu above the account, and one under an
// error that is Climby's fault. Those are easy to press by accident, so they
// open a small window with a box first, and the words go in the same report.
const Support = (() => {
  const $ = id => document.getElementById(id);
  const BACKEND = window.CLIMBY_BACKEND;
  let reportId = null;

  async function send(path, method, body) {
    const headers = { 'Content-Type': 'application/json' };
    const token = window.Auth && Auth.isLoggedIn() && Auth.getToken();
    if (token) headers.Authorization = `Bearer ${token}`;
    const res = await Net.fetch(BACKEND + path, { method, headers, body: JSON.stringify(body) });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : t('help.reportFailed'));
    return data;
  }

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

  async function facts(view) {
    const lang = (window.I18n && I18n.get()) || document.documentElement.lang || '';
    return { screen: view, app_version: await version(), platform: platform(), lang: /^[a-z]{2}$/.test(lang) ? lang : null };
  }

  function reset() {
    reportId = null;
    $('helpReportBtn').disabled = false;
    $('helpReportBtn').textContent = t('help.reportBtn');
    $('helpReportThanks').classList.add('hidden');
    $('helpReportError').classList.add('hidden');
    $('helpReportNote').value = '';
    $('helpReportNote').disabled = false;
    $('helpReportNoteBtn').disabled = false;
    $('helpReportNoteStatus').textContent = '';
  }

  async function report() {
    const btn = $('helpReportBtn');
    btn.disabled = true;
    btn.textContent = t('help.reportSending');
    $('helpReportError').classList.add('hidden');
    try {
      const res = await send('/support/problem', 'POST', await facts(screen()));
      reportId = res.id;
      btn.textContent = t('help.reportSent');
      $('helpReportThanks').classList.remove('hidden');
      // The button just went dead under the pointer; the next step is the box.
      $('helpReportNote').focus();
    } catch (err) {
      btn.disabled = false;
      btn.textContent = t('help.reportBtn');
      $('helpReportError').textContent = err.message || t('help.reportFailed');
      $('helpReportError').classList.remove('hidden');
    }
  }

  async function addNote() {
    const note = $('helpReportNote').value.trim();
    const status = $('helpReportNoteStatus');
    if (!note || !reportId) { $('helpReportNote').focus(); return; }
    $('helpReportNoteBtn').disabled = true;
    status.textContent = '';
    try {
      await send(`/support/problem/${encodeURIComponent(reportId)}`, 'PATCH', { note });
      $('helpReportNote').disabled = true;
      status.textContent = t('help.moreSent');
      status.focus();
    } catch (err) {
      $('helpReportNoteBtn').disabled = false;
      status.textContent = err.message || t('help.reportFailed');
    }
  }

  // ---------------------------------------------------------------- the window
  let about = 'unknown';        // the screen it was opened on

  function openReport(where) {
    if (window.Nav) Nav.closeSidebar();
    about = where || screen();
    const name = t('nav.' + about);
    $('reportWith').textContent = t('help.reportWith', { screen: name === 'nav.' + about ? 'Climby' : name });
    $('reportError').classList.add('hidden');
    $('reportDone').classList.add('hidden');
    $('reportForm').classList.remove('hidden');
    $('reportPanel').classList.remove('hidden');
  }

  function closeReport() { $('reportPanel').classList.add('hidden'); }

  async function submitReport(e) {
    e.preventDefault();
    const btn = $('reportSend');
    if (btn.disabled) return;
    const note = $('reportNote').value.trim();
    btn.disabled = true;
    btn.textContent = t('help.reportSending');
    $('reportError').classList.add('hidden');
    try {
      await send('/support/problem', 'POST', { ...await facts(about), ...(note ? { note } : {}) });
      $('reportNote').value = '';
      $('reportForm').classList.add('hidden');
      $('reportDone').classList.remove('hidden');
      $('reportThanks').focus();
    } catch (err) {
      // What they wrote stays in the box, also when the window is closed.
      $('reportError').textContent = err.message || t('help.reportFailed');
      $('reportError').classList.remove('hidden');
      // A disabled button drops the focus, and Escape and Tab with it.
      $('reportNote').focus();
    } finally {
      btn.disabled = false;
      btn.textContent = t('help.reportSend');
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
    if (!$('helpReportBtn')) return;
    $('reportOpen').addEventListener('click', () => openReport());
    $('reportClose').addEventListener('click', closeReport);
    $('reportDoneBtn').addEventListener('click', closeReport);
    $('reportForm').addEventListener('submit', submitReport);
    $('reportPanel').addEventListener('click', e => { if (e.target === e.currentTarget) closeReport(); });
    $('reportPanel').addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); closeReport(); } });
    $('helpReportBtn').addEventListener('click', report);
    $('helpReportNoteBtn').addEventListener('click', addNote);
    // A fresh report each time Settings opens: the last one is already filed.
    window.addEventListener('climby:settings-opened', reset);
    $('helpMenuBtn').addEventListener('click', () => AccountUI.open('setHelp'));
  }

  return { init, version, platform, offer };
})();

window.Support = Support;
document.addEventListener('DOMContentLoaded', Support.init);
