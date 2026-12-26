// whosees.js — Settings → "Who can see what".
//
// The rules about who sees what were true but scattered: a line under Family,
// a line on the Focus screen, two switches on a card in Friends. A student
// should not have to collect them. This section says it once, and shows the
// live state of the three things a student can switch: whether friends see
// "studying now", points and days in a row, and the photo.
//
// It says who can read your messages, and deletes them all (messages.py).
//
// It also lists the people you blocked, with Unblock (GAP-01): a block was
// final, and there was nowhere to see whom it covered.
const WhoSees = (() => {
  const $ = id => document.getElementById(id);
  const BACKEND = window.CLIMBY_BACKEND;
  const t = (k, v) => (window.t ? window.t(k, v) : k);

  function put(el, on) {
    el.textContent = on === null ? t('whosees.notSet') : t(on ? 'whosees.on' : 'whosees.off');
  }

  async function refresh() {
    const live = $('whoseesLive'), points = $('whoseesPoints'), photo = $('whoseesPhoto');
    if (!live || !points || !photo) return;
    const none = () => { put(live, null); put(points, null); put(photo, null); };
    if (!window.Auth || !Auth.isLoggedIn()) { none(); return; }
    try {
      const res = await Net.fetch(BACKEND + '/crew', { headers: { Authorization: `Bearer ${Auth.getToken()}` } });
      const data = res.ok ? await res.json() : null;
      // "needs" means Friends is not set up: nothing is shared with anyone.
      if (!data || data.needs || !data.me) { none(); return; }
      put(live, !!data.me.share_live);
      put(points, !!data.me.share_points);
      put(photo, !!data.me.share_photo);
    } catch {
      none();
    }
  }

  function call(path, opts = {}) {
    return Net.fetch(BACKEND + path, {
      ...opts,
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${Auth.getToken()}` },
    });
  }

  async function refreshBlocked() {
    const list = $('whoseesBlockedList'), empty = $('whoseesBlockedEmpty');
    if (!list || !empty) return;
    const showEmpty = key => {
      list.textContent = '';
      empty.textContent = t(key);
      empty.classList.remove('hidden');
    };
    if (!window.Auth || !Auth.isLoggedIn()) { showEmpty('whosees.blockedEmpty'); return; }
    let people;
    try {
      const res = await call('/crew/blocked');
      if (!res.ok) throw new Error(String(res.status));
      people = await res.json();
    } catch {
      showEmpty('whosees.blockedError');
      return;
    }
    list.textContent = '';
    people.forEach(p => list.appendChild(blockedRow(p)));
    empty.textContent = t('whosees.blockedEmpty');
    empty.classList.toggle('hidden', people.length > 0);
  }

  function blockedRow(p) {
    const label = p.name || '@' + p.username;
    const li = document.createElement('li');
    const who = document.createElement('span');
    who.className = 'blocked-who';
    const name = document.createElement('strong');
    name.textContent = label;
    const handle = document.createElement('small');
    handle.textContent = '@' + p.username;
    who.append(name, handle);
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn-secondary';
    btn.textContent = t('whosees.unblock');
    btn.setAttribute('aria-label', t('whosees.unblockAria', { name: label }));
    btn.addEventListener('click', () => unblock(p, label, li, btn));
    li.append(who, btn);
    return li;
  }

  // Unblocking is one tap with an Undo, not a confirmation: it is easy to
  // put back for a few seconds, and after that the person can be blocked
  // again from Friends.
  async function unblock(p, label, li, btn) {
    btn.disabled = true;
    try {
      const res = await call('/crew/unblock', { method: 'POST', body: JSON.stringify({ username: p.username }) });
      if (!res.ok) throw new Error(String(res.status));
    } catch {
      btn.disabled = false;
      if (window.Toast) Toast.show(t('crew.error'));
      return;
    }
    const next = li.nextElementSibling || li.previousElementSibling;
    li.remove();
    if (next) {
      next.querySelector('button').focus();
    } else {
      $('whoseesBlockedEmpty').classList.remove('hidden');
      $('whoseesBlockedEmpty').focus();
    }
    if (window.Toast) Toast.show(t('whosees.unblocked', { name: label }), {
      action: {
        label: t('checklist.undo'),
        onClick: async () => {
          await call('/crew/block', { method: 'POST', body: JSON.stringify({ username: p.username }) }).catch(() => {});
          await refreshBlocked();
        },
      },
    });
  }

  // "Delete all my messages" is here and not in the chat, because it also
  // covers chats that are closed: with someone unfriended or blocked.
  function drawDelete() {
    const box = $('whoseesMessages');
    if (!box) return;
    box.textContent = '';
    if (!window.Auth || !Auth.isLoggedIn()) return;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn-secondary';
    btn.textContent = t('whosees.messagesDelete');
    box.appendChild(btn);
    InlineConfirm.wire(btn, btn, t('whosees.messagesSure'), t('whosees.messagesWhy'), async () => {
      const res = await call('/messages', { method: 'DELETE' }).catch(() => null);
      if (window.Toast) Toast.show(t(res && res.ok ? 'whosees.messagesGone' : 'crew.error'));
      if (!res || !res.ok) return;          // the question stays, to try again
      Messages.wiped();
      drawDelete();
      box.querySelector('button').focus();
    });
  }

  function init() {
    window.addEventListener('climby:settings-opened', refresh);
    window.addEventListener('climby:lang-changed', refresh);
    window.addEventListener('climby:settings-opened', refreshBlocked);
    window.addEventListener('climby:lang-changed', refreshBlocked);
    window.addEventListener('climby:settings-opened', drawDelete);
    window.addEventListener('climby:lang-changed', drawDelete);
    const btn = $('whoseesFriendsBtn');
    if (btn) btn.addEventListener('click', () => {
      if (window.AccountUI) AccountUI.close();
      if (window.Nav) Nav.activate('crew');
    });
  }

  document.addEventListener('DOMContentLoaded', init);
  return { refresh, refreshBlocked };
})();

window.WhoSees = WhoSees;
