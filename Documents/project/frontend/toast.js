// toast.js — a short line at the bottom of the screen, with an optional way back.
//
// Until now the app had two ways to say something went well or went wrong: a
// full-screen state, or nothing. A one-line message that fades is what every
// app uses for "saved", "deleted", "no connection" — small enough not to
// interrupt, visible enough to be read. The optional action is what makes
// deleting safe without a confirmation box standing in the way.
const Toast = (() => {
  let host = null;
  // the toasts on screen that offer a way back, newest last (for Ctrl/Cmd+Z)
  const undoable = [];
  // offers that step aside when a dialog opens over the app
  const offers = new Set();
  for (const opened of ['climby:settings-opened', 'climby:report-opened']) {
    window.addEventListener(opened, () => { for (const close of [...offers]) close(); });
  }

  function stage() {
    if (!host) {
      host = document.createElement('div');
      host.className = 'toast-host';
      // announced once, politely: a screen reader gets the same message
      host.setAttribute('role', 'status');
      host.setAttribute('aria-live', 'polite');
      document.body.appendChild(host);
    }
    return host;
  }

  // show('Task deleted', { action: { label: 'Undo', onClick }, onClose })
  // onClose runs once when the toast goes away by itself or is closed by the
  // caller, never after its action was pressed: that is how a delete waits for
  // the Undo window to pass before it is sent.
  function show(message, opts = {}) {
    const { action = null, timeout = action ? 8000 : 4000, tone = '', onClose = null, offer = false } = opts;
    const el = document.createElement('div');
    el.className = 'toast' + (tone ? ' toast-' + tone : '');

    const text = document.createElement('span');
    text.className = 'toast-text';
    text.textContent = message;
    el.appendChild(text);

    let closed = false;
    const close = (viaAction = false) => {
      if (closed) return;
      closed = true;
      clearTimeout(timer);
      el.classList.add('is-going');
      setTimeout(() => el.remove(), 200);
      const at = undoable.indexOf(entry);
      if (at !== -1) undoable.splice(at, 1);
      offers.delete(close);
      if (!viaAction && onClose) onClose();
    };
    const entry = { run: null };

    if (action) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'toast-action';
      btn.textContent = action.label;
      btn.setAttribute('aria-keyshortcuts', 'Control+Z Meta+Z');
      entry.run = () => { close(true); action.onClick(); };
      btn.addEventListener('click', entry.run);
      el.appendChild(btn);
      // an offer ("Want a tour?") is not something to undo with Ctrl+Z
      if (!offer) undoable.push(entry);
    }
    // Anything that asks for a press can also be waved away, instead of
    // sitting over the screen for 15 seconds.
    if (action) {
      const x = document.createElement('button');
      x.type = 'button';
      x.className = 'toast-close';
      x.setAttribute('aria-label', (window.t && t('toast.close')) || 'Close');
      x.innerHTML = '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg>';
      x.addEventListener('click', () => close());
      el.appendChild(x);
    }
    if (offer) offers.add(close);

    stage().appendChild(el);
    // one frame later, so the transition has a starting point to move from
    requestAnimationFrame(() => el.classList.add('is-in'));
    let timer = setTimeout(() => close(), timeout);
    // reading it — or tabbing to its button — should not cost you the chance to press it
    const hold = () => clearTimeout(timer);
    const resume = () => { clearTimeout(timer); if (!closed) timer = setTimeout(() => close(), 3000); };
    el.addEventListener('mouseenter', hold);
    el.addEventListener('mouseleave', resume);
    el.addEventListener('focusin', hold);
    el.addEventListener('focusout', resume);
    return { close: () => close() };
  }

  // The region exists from the start: a live region created together with its
  // first message is often not announced at all (A11Y-09).
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', stage);
  else stage();

  // Ctrl+Z (Cmd+Z on a Mac) presses the newest toast's action, so Undo does
  // not depend on reaching a button that is about to disappear. Not while
  // typing: there the browser's own undo belongs to the text.
  document.addEventListener('keydown', e => {
    if (e.key !== 'z' && e.key !== 'Z') return;
    if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey) return;
    const el = document.activeElement;
    const typing = el && (el.isContentEditable || el.tagName === 'TEXTAREA' ||
      (el.tagName === 'INPUT' && !/^(checkbox|radio|button|submit|reset|range|color|file)$/.test(el.type)));
    if (typing) return;
    const last = undoable[undoable.length - 1];
    if (!last) return;
    e.preventDefault();
    last.run();
  });

  return { show };
})();

window.Toast = Toast;
