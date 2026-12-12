// errors.js — tells the server when the app itself breaks (GAP-03).
//
// Before this, a script error on a student's computer was seen by nobody: the
// screen just stopped working. Now the message, the file and the line go to
// /client-errors, where they become one log line next to the server's own.
//
// What is sent: the error's message (cut to 300 characters), which of the
// app's files and which line, the app version, the kind of device, and the
// screen that was open. What is never sent: who is signed in, the page's
// address with its query (a sign-in or parent-check link carries a code
// there), anything typed, or the full stack. At most 5 reports per page load,
// and the same error only once.
(function () {
  'use strict';
  const MAX = 5;
  const seen = new Set();
  let sent = 0;

  // Only the file name: "https://…/frontend/chat.js?v=3" → "chat.js".
  function fileOf(url) {
    if (!url) return '';
    try { return new URL(url, location.href).pathname.split('/').pop().slice(0, 60); }
    catch { return ''; }
  }

  function view() {
    // The screen, from the hash ("#week") — never the query.
    return (location.hash || '').replace(/^#/, '').replace(/[^a-z0-9-]/gi, '').slice(0, 30);
  }

  async function report(kind, message, source, line, column) {
    if (sent >= MAX) return;
    const text = String(message || '').slice(0, 300);
    const file = fileOf(source);
    const key = kind + '|' + text + '|' + file + '|' + line;
    if (!text || seen.has(key)) return;
    seen.add(key);
    sent += 1;
    let version = '';
    try { version = window.Support ? await window.Support.version() : ''; } catch { /* not yet loaded */ }
    const body = {
      kind, message: text, file, line: Number(line) || 0, column: Number(column) || 0,
      app_version: version, platform: window.Support && window.Support.platform ? window.Support.platform() : '',
      view: view(),
    };
    try {
      await fetch((window.CLIMBY_BACKEND || '') + '/client-errors', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        keepalive: true,
        credentials: 'omit',
      });
    } catch { /* offline: nothing to do */ }
  }

  window.addEventListener('error', (e) => {
    // A failed <img> or <script> load also fires "error", without a message.
    if (!e || !e.message) return;
    report('error', e.message, e.filename, e.lineno, e.colno);
  });

  window.addEventListener('unhandledrejection', (e) => {
    const reason = e && e.reason;
    // A request the network dropped is not a bug in the app.
    if (reason && (reason.name === 'AbortError' || /Failed to fetch|NetworkError|Load failed/i.test(String(reason.message)))) return;
    const message = reason instanceof Error ? `${reason.name}: ${reason.message}` : String(reason);
    let file = '', line = 0, column = 0;
    const frame = reason && typeof reason.stack === 'string'
      && reason.stack.match(/(https?:|app:)\/\/[^\s)]+?:(\d+):(\d+)/);
    if (frame) { file = frame[0].replace(/:\d+:\d+$/, ''); line = frame[2]; column = frame[3]; }
    report('promise', message, file, line, column);
  });

  window.ClientErrors = { report, fileOf };
})();
