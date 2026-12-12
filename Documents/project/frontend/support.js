// support.js — Settings › Help & contact (GAP-01).
//
// "Report a problem" is one tap. The report is filed at once with the screen
// underneath Settings, the app version and the kind of device; only then is
// the person thanked and offered a box to say more. Closing Settings at that
// point loses nothing, because the report already exists.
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
      const lang = (window.I18n && I18n.get()) || document.documentElement.lang || '';
      const res = await send('/support/problem', 'POST', {
        screen: screen(), app_version: await version(), platform: platform(),
        lang: /^[a-z]{2}$/.test(lang) ? lang : null,
      });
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

  function init() {
    if (!$('helpReportBtn')) return;
    $('helpReportBtn').addEventListener('click', report);
    $('helpReportNoteBtn').addEventListener('click', addNote);
    // A fresh report each time Settings opens: the last one is already filed.
    window.addEventListener('climby:settings-opened', reset);
    $('helpMenuBtn').addEventListener('click', () => AccountUI.open('setHelp'));
  }

  return { init, version, platform };
})();

window.Support = Support;
document.addEventListener('DOMContentLoaded', Support.init);
