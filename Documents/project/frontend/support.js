// support.js: "Report a problem" (GAP-01), in two steps.
//
// First a tap on what went wrong, then a few words, with a picture of the
// screen where the desktop app can take one. Everything else that helps (the
// screen, the version, the kind of device) is known without asking. It opens
// from the menu above the account, from Settings › Help & contact, and from
// "Report this" under an error that is Climby's fault.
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

  // --------------------------------------------------------------- the picture
  // { base: canvas, boxes: [[x, y, w, h], ...] } in the picture's own pixels.
  // What is hidden is painted into the pixels that leave, never laid over them.
  let shot = null;
  let hiding = false;

  const frame = () => new Promise(done => requestAnimationFrame(done));
  const within = (ms, work) => Promise.race([work, new Promise(done => setTimeout(done, ms, null))]);
  const bridge = () => { const d = window.CLIMBY_DESKTOP; return d && typeof d.capture === 'function' ? d : null; };

  const cameraBoxes = () => [...document.querySelectorAll('video')].filter(v => v.srcObject).map(v => v.getBoundingClientRect());

  // The page as it is before the window covers it. No picture is not an error:
  // the report works without one.
  async function takeShot() {
    const settings = $('settingsOverlay');
    try {
      // Opened from Settings, the picture is of the page underneath. Opacity,
      // not display: the button that was pressed keeps the focus.
      settings.style.opacity = '0';
      // Climby promises that nothing from the camera is ever sent. Measured
      // before and after: a session can end while the picture is being taken.
      const cameras = cameraBoxes();
      const url = await within(1500, (async () => { await frame(); await frame(); return bridge().capture(); })());
      cameras.push(...cameraBoxes());
      settings.style.opacity = '';
      if (!url) return null;
      const img = new Image();
      img.src = url;
      await img.decode();
      const base = Object.assign(document.createElement('canvas'), { width: img.naturalWidth, height: img.naturalHeight });
      const ctx = base.getContext('2d');
      ctx.drawImage(img, 0, 0);
      const k = base.width / window.innerWidth;
      for (const r of cameras) if (r.width && r.height) ctx.fillRect((r.left - 8) * k, (r.top - 8) * k, (r.width + 16) * k, (r.height + 16) * k);
      return { base, boxes: [] };
    } catch {
      return null;
    } finally {
      settings.style.opacity = '';
    }
  }

  function drawShot(extra) {
    $('reportShot').classList.toggle('hidden', !shot);
    if (!shot) return;
    const canvas = $('reportCanvas');
    canvas.width = shot.base.width;
    canvas.height = shot.base.height;
    const ctx = canvas.getContext('2d');
    ctx.drawImage(shot.base, 0, 0);
    ctx.fillStyle = '#000';
    for (const box of extra ? [...shot.boxes, extra] : shot.boxes) ctx.fillRect(...box);
  }

  function setHiding(on) {
    hiding = on;
    $('reportCard').classList.toggle('is-hiding', on);
    for (const id of ['reportHide', 'reportRemove', 'reportBack']) $(id).classList.toggle('hidden', on);
    for (const id of ['reportHideHint', 'reportUndo', 'reportHideDone']) $(id).classList.toggle('hidden', !on);
    $('reportTitle').textContent = t(on ? 'help.hide' : 'help.kind.' + kind);
    $('reportUndo').disabled = !shot || !shot.boxes.length;
  }

  function startHiding() { setHiding(true); $('reportHideDone').focus(); }
  function stopHiding() { setHiding(false); $('reportHide').focus(); }

  function dragToHide(down) {
    if (!hiding || !shot) return;
    down.preventDefault();
    const canvas = $('reportCanvas'), edge = canvas.getBoundingClientRect(), of = shot;
    const at = e => [Math.min(Math.max(e.clientX - edge.left, 0), edge.width) * canvas.width / edge.width,
                     Math.min(Math.max(e.clientY - edge.top, 0), edge.height) * canvas.height / edge.height];
    const [x, y] = at(down);
    const box = e => { const [a, b] = at(e); return [Math.min(x, a), Math.min(y, b), Math.abs(a - x), Math.abs(b - y)]; };
    const move = e => { if (shot === of) drawShot(box(e)); };
    const stop = e => {
      canvas.removeEventListener('pointermove', move);
      canvas.removeEventListener('pointerup', stop);
      canvas.removeEventListener('pointercancel', stop);
      if (shot !== of) return;
      const done = box(e);
      if (e.type === 'pointerup' && done[2] > 5 && done[3] > 5) shot.boxes.push(done);
      drawShot();
      $('reportUndo').disabled = !shot.boxes.length;
    };
    canvas.setPointerCapture(down.pointerId);
    canvas.addEventListener('pointermove', move);
    canvas.addEventListener('pointerup', stop);
    canvas.addEventListener('pointercancel', stop);
  }

  // ------------------------------------------------------------------ the form
  let kind = '';                // what was tapped in the first step
  let about = 'unknown';        // the screen it was opened on
  let opening = 0;              // which opening the form belongs to now
  let who = '';                 // whose words are in it

  const userId = () => { const u = window.Auth && Auth.getUser(); return u ? String(u.id) : ''; };

  // The whole report in one place: whatever is kept, cleared or put back is
  // all of it, never one part.
  const read = () => ({ kind, screen: about, note: $('reportNote').value.trim(), shot });
  function write(form) {
    kind = form.kind;
    about = form.screen;
    $('reportNote').value = form.note;
    shot = form.shot;
    drawShot();
  }
  const clear = () => write({ kind: '', screen: 'unknown', note: '', shot: null });

  // A report that failed comes back. If another is being written by then, that
  // one stands, picture and all, and the words of both are kept.
  function putBack(old) {
    if (hiding) setHiding(false);
    const now = read();
    write(now.note
      ? { ...now, note: `${old.note}\n\n${now.note}`.slice(0, $('reportNote').maxLength) }
      : old);
    if (!$('reportForm').classList.contains('hidden')) $('reportTitle').textContent = t('help.kind.' + kind);
  }

  // 1: what went wrong. 2: the words and the picture. 3: thanks.
  function show(step) {
    if (hiding) setHiding(false);
    $('reportKinds').classList.toggle('hidden', step !== 1);
    $('reportForm').classList.toggle('hidden', step !== 2);
    $('reportDone').classList.toggle('hidden', step !== 3);
    $('reportBack').classList.toggle('hidden', step !== 2);
    $('reportTitle').textContent = t(step === 1 ? 'help.kindAsk' : step === 2 ? 'help.kind.' + kind : 'help.reportTitle');
    $('reportPanel').scrollTop = 0;
  }

  function pick(value) {
    kind = value;
    missing(false);
    $('reportError').classList.add('hidden');
    show(2);
    $('reportNote').focus();
  }

  function back() {
    show(1);
    $('reportKinds').querySelector(`[data-kind="${kind}"]`).focus();
  }

  // Unsent words belong to whoever wrote them, not to the next one here.
  function forgetOthers() {
    if (who === userId()) return;
    who = userId();
    opening++;
    closeReport();
    clear();
    ready();
  }

  function lock(on) {
    $('reportFields').disabled = on;      // changes made now would not be in it
    $('reportBack').disabled = on;
    $('reportSend').disabled = on;
    $('reportSend').textContent = t(on ? 'help.reportSending' : 'help.reportSend');
  }
  const ready = () => lock(false);

  function missing(on) {
    $('reportNoteError').classList.toggle('hidden', !on);
    $('reportNote').setAttribute('aria-invalid', String(on));
  }

  // `where`: the screen, when that is not the page underneath. `known`: the
  // kind, when the error it was opened from already says it.
  async function openReport(where, known) {
    if (window.Nav) Nav.closeSidebar();
    forgetOthers();
    const mine = ++opening;
    // The last one is still on its way with its words: this is a new report.
    if ($('reportSend').disabled || !read().note) clear();
    ready();
    // Offers at the bottom of the screen would sit on top of Send.
    window.dispatchEvent(new CustomEvent('climby:report-opened'));
    const picture = !read().note && bridge() ? await takeShot() : null;
    if (mine !== opening) return;         // pressed twice, or somebody else signed in
    if (!read().note) write({ kind: known || '', screen: where || screen(), note: '', shot: picture });
    missing(false);
    $('reportError').classList.add('hidden');
    show(kind ? 2 : 1);
    $('reportPanel').classList.remove('hidden');
    // dialog.js puts the focus on the first control, which here is Back.
    if (kind) setTimeout(() => { if (mine === opening && !$('reportForm').classList.contains('hidden')) $('reportNote').focus(); }, 60);
  }

  function closeReport() {
    if (hiding) setHiding(false);
    $('reportPanel').classList.add('hidden');
  }

  async function submitReport(e) {
    e.preventDefault();
    if ($('reportSend').disabled || hiding) return;
    const form = read();
    missing(!form.note);
    if (!form.note) { $('reportNote').focus(); return; }
    const picture = form.shot ? $('reportCanvas').toDataURL('image/jpeg', 0.82) : null;
    const mine = opening, from = who;
    lock(true);
    $('reportError').classList.add('hidden');
    try {
      await send('/support/problem', 'POST', { ...await facts(), kind: form.kind, screen: form.screen, note: form.note, ...(picture ? { picture } : {}) });
      if (mine !== opening) return;       // the form holds another report by now
      // Unless an earlier one failed meanwhile and put its words back.
      if (read().note === form.note) clear();
      show(3);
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
        if (!$('reportError').classList.contains('hidden')) $('reportSend').focus();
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
    btn.addEventListener('click', () => openReport(where, status === 'slow' ? 'slow' : 'broken'));
    under.append(btn);
  }

  function init() {
    if (!$('reportForm')) return;
    $('reportOpen').addEventListener('click', () => openReport());
    $('helpReportBtn').addEventListener('click', () => openReport());
    $('reportKinds').addEventListener('click', e => { const row = e.target.closest('[data-kind]'); if (row) pick(row.dataset.kind); });
    $('reportBack').addEventListener('click', back);
    $('reportNote').addEventListener('input', () => { if ($('reportNote').value.trim()) missing(false); });
    $('reportHide').addEventListener('click', startHiding);
    $('reportHideDone').addEventListener('click', stopHiding);
    $('reportUndo').addEventListener('click', () => { shot.boxes.pop(); drawShot(); $('reportUndo').disabled = !shot.boxes.length; if (!shot.boxes.length) $('reportHideDone').focus(); });
    $('reportRemove').addEventListener('click', () => { shot = null; drawShot(); $('reportNote').focus(); });
    $('reportCanvas').addEventListener('pointerdown', dragToHide);
    $('reportClose').addEventListener('click', closeReport);
    $('reportDoneBtn').addEventListener('click', closeReport);
    $('reportForm').addEventListener('submit', submitReport);
    $('reportPanel').addEventListener('click', e => { if (e.target === e.currentTarget) closeReport(); });
    // On the document, not the window: a click on plain text or a disabled button
    // leaves the focus on the page, and Escape would close the chat behind.
    document.addEventListener('keydown', e => {
      if ($('reportPanel').classList.contains('hidden')) return;
      if (e.key === 'Escape') { e.stopImmediatePropagation(); if (hiding) stopHiding(); else closeReport(); }   // crew.js listens here too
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
