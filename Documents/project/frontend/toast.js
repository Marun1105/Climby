// toast.js — a short line at the bottom of the screen, with an optional way back.
//
// Until now the app had two ways to say something went well or went wrong: a
// full-screen state, or nothing. A one-line message that fades is what every
// app uses for "saved", "deleted", "no connection" — small enough not to
// interrupt, visible enough to be read. The optional action is what makes
// deleting safe without a confirmation box standing in the way.
const Toast = (() => {
  let host = null;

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
    const { action = null, timeout = action ? 8000 : 4000, tone = '', onClose = null } = opts;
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
      if (!viaAction && onClose) onClose();
    };

    if (action) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'toast-action';
      btn.textContent = action.label;
      btn.addEventListener('click', () => { close(true); action.onClick(); });
      el.appendChild(btn);
    }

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

  return { show };
})();

window.Toast = Toast;
