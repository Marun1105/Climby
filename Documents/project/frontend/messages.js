// messages.js: messages between two friends, in a panel beside the Friends stage.
//
// The idea of the design: every friend has their own colour of paper. What you
// write to them is a folded sheet of it, and a chat with something unread is a
// bright note in the list. Everything else in the panel stays dark and quiet.
//
// Every message is checked before it is delivered (message_check.py), which
// takes a second or two. So it appears at once, marked "Sending…", and the
// answer turns it into a sent message, one that was held back with the reason,
// or one that can be tried again. The server knows each message by the id made
// here, so trying again never sends it twice.
//
// New messages are asked for every few seconds while a chat is on screen, and
// once a minute for the badges. Nothing pops up or makes a sound, and during a
// focus session the badges are not asked for at all.
const Messages = (() => {
  const $ = id => document.getElementById(id);
  const t = (k, v) => (window.t ? window.t(k, v) : k);

  const PAPERS = ['pink', 'amber', 'sky', 'coral', 'leaf', 'violet'];
  const MAX = 1000;                    // characters in one message, as on the server
  const PAGE = 50, MOST = 500;         // messages asked for at first, and at most
  const CHAT_EVERY = 4000, LIST_EVERY = 10000, BADGES_EVERY = 60000;
  const SIDE_BY_SIDE = 960;            // from this stage width on, in pixels
  const TOGETHER = 5 * 60 * 1000;      // messages this close are one group

  const ICONS = {
    back: '<path d="M15 5l-7 7 7 7"/>',
    close: '<path d="M6 6l12 12M18 6 6 18"/>',
    more: '<path stroke-width="4" d="M5.5 12h.01M12 12h.01M18.5 12h.01"/>',
    send: '<path d="M12 19V5.5M6 11l6-6 6 6"/>',
    down: '<path d="M12 5v13.5M6 13l6 6 6-6"/>',
    bin: '<path d="M5 7h14M10 7V4.8h4V7M7 7l.8 12h8.4L17 7"/>',
    flag: '<path d="M6 21V4.5M6 5h11l-2.2 4L17 13H6"/>',
  };
  const icon = name => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name]}</svg>`;

  // ---------------------------------------------------------------- state
  let view = null;                     // null: closed | { kind: 'list' } | { kind: 'chat', friend, … }
  let unread = { unread: 0, by: {} };
  let opener = null;                   // what had the focus before the panel opened
  let timer = 0;
  const outbox = new Map();            // username → messages not delivered yet, oldest first
  const sending = new Set();           // usernames whose outbox is being worked through
  const drafts = new Map();            // username → text not sent yet
  const helped = new Set();            // usernames whose chat shows the helpline to this person

  const signedIn = () => !!(window.Auth && Auth.isLoggedIn());
  const onScreen = () => !!view && document.visibilityState === 'visible' && !$('view-crew').classList.contains('hidden');
  const waiting = username => outbox.get(username) || [];

  // ---------------------------------------------------------------- small things
  function hash(text) {
    let h = 0;
    for (const c of String(text || '')) h = (h * 33 + c.charCodeAt(0)) >>> 0;
    return h;
  }
  const paperOf = username => PAPERS[hash(username) % PAPERS.length];

  // "👍" and "😂😂" are shown large, without paper.
  const EMOJI = /^(?:\p{Extended_Pictographic}[\p{Emoji_Modifier}\u200d\ufe0f]*|\p{Regional_Indicator}{2}|\s)+$/u;
  const onlyEmoji = text => text.length <= 24 && EMOJI.test(text);

  const newId = () => (crypto.randomUUID ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`);

  const locale = () => (window.I18n && I18n.get() === 'bg' ? 'bg-BG' : 'en-GB');
  const clock = date => date.toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' });
  const dayKey = date => `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`;
  function dayName(date, now = new Date()) {
    const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
    if (dayKey(date) === dayKey(now)) return t('msg.today');
    if (dayKey(date) === dayKey(yesterday)) return t('msg.yesterday');
    return date.toLocaleDateString(locale(), { weekday: 'long', day: 'numeric', month: 'long' });
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function button(className, text, onClick) {
    const b = el('button', className, text);
    b.type = 'button';
    b.addEventListener('click', () => onClick(b));
    return b;
  }
  function iconButton(className, name, label, onClick) {
    const b = button(className, undefined, onClick);
    b.innerHTML = icon(name);
    b.setAttribute('aria-label', label);
    b.title = label;
    return b;
  }
  // Two presses for what cannot be undone: the first asks, the second does.
  // Moving on without the second puts the button back as it was.
  function askTwice(b, question, onYes) {
    const before = b.innerHTML, label = b.getAttribute('aria-label');
    const reset = () => {
      delete b.dataset.armed;
      b.innerHTML = before;
      if (label) b.setAttribute('aria-label', label);
    };
    b.addEventListener('blur', reset);
    return () => {
      if (b.dataset.armed) { onYes(b); return; }
      b.dataset.armed = '1';
      b.textContent = question;
      if (label) b.setAttribute('aria-label', question);
    };
  }

  // ---------------------------------------------------------------- the badges
  function setUnread(next) {
    unread = next;
    paintBadges();
  }
  function forget(username) {
    if (!unread.by[username]) return;
    const by = { ...unread.by };
    delete by[username];
    setUnread({ unread: Object.values(by).reduce((a, n) => a + n, 0), by });
  }
  function count(node, n) {
    node.textContent = n > 99 ? '99+' : String(n);
    node.classList.toggle('hidden', !n);
  }
  function paintBadges() {
    const link = document.querySelector('.nav-link[data-view="crew"]');
    if (link) {
      let badge = $('messagesNavBadge');
      if (!badge) {
        badge = el('span', 'msg-count hidden');
        badge.id = 'messagesNavBadge';
        link.insertBefore(badge, $('holdsCounter'));
      }
      count(badge, unread.unread);
      badge.setAttribute('aria-label', t('msg.unread', { n: unread.unread }));
    }
    document.documentElement.classList.toggle('has-messages', unread.unread > 0);
    if (!$('crewMessagesBtn')) return;
    count($('crewMessagesBadge'), unread.unread);
    $('crewMessagesBtn').setAttribute('aria-label',
      unread.unread ? `${t('msg.title')}, ${t('msg.unread', { n: unread.unread })}` : t('msg.title'));
    document.querySelectorAll('.crew-bubble[data-username]').forEach(b => {
      const n = unread.by[b.dataset.username] || 0;
      let badge = b.querySelector('.msg-count');
      if (!badge && n) { badge = el('span', 'msg-count'); b.appendChild(badge); }
      if (badge) count(badge, n);
    });
  }
  async function askUnread() {
    if (!signedIn() || (Auth.getRole() || 'student') !== 'student') return;
    if (document.visibilityState !== 'visible' || document.body.classList.contains('focus-live')) return;
    const r = await Crew.ui.api('/messages/unread');
    if (r.ok && signedIn()) setUnread(r.data);
  }

  // ---------------------------------------------------------------- the panel
  function panel() {
    let box = $('messagesPanel');
    if (box) return box;
    box = el('section', 'msg-panel');
    box.id = 'messagesPanel';
    box.setAttribute('aria-labelledby', 'messagesTitle');
    $('crewStage').appendChild(box);
    return box;
  }
  // With room for both, the stage moves over and the friends stay in sight.
  // Without it the panel covers the stage, and what is under it is out of
  // reach for the keyboard and screen readers too.
  function place() {
    const stage = $('crewStage');
    const beside = !!view && stage.clientWidth >= SIDE_BY_SIDE;
    const covered = !!view && !beside;
    const moved = stage.classList.contains('has-panel') !== beside;
    stage.classList.toggle('has-panel', beside);
    stage.classList.toggle('is-covered', covered);
    stage.querySelectorAll('.crew-world, .crew-hud').forEach(part => { part.inert = covered; });
    if (moved) Crew.ui.layout();
  }

  function show(next) {
    if (!view) opener = document.activeElement;
    keepDraft();
    view = next;
    const box = panel();
    box.dataset.paper = view.kind === 'chat' ? paperOf(view.friend.username) : 'violet';
    document.documentElement.classList.add('messages-open');
    place();
    (view.kind === 'chat' ? drawChat : drawList)();
    refresh();
  }
  function close({ focusBack = true } = {}) {
    if (!view) return;
    keepDraft();
    view = null;
    clearTimeout(timer);
    $('messagesPanel').remove();
    document.documentElement.classList.remove('messages-open');
    place();
    if (!focusBack) return;
    const back = opener && opener.isConnected && opener !== document.body ? opener : $('crewMessagesBtn');
    if (back) back.focus();
  }
  const openList = () => show({ kind: 'list', chats: null });
  const openChat = person => show({ kind: 'chat', friend: person, messages: null, more: false, open: true, limit: PAGE, edits: 0 });

  // One request at a time, and the next is planned when it has come back.
  async function refresh() {
    clearTimeout(timer);
    const mine = view;
    if (!mine) return;
    if (onScreen() && signedIn()) await (mine.kind === 'chat' ? loadChat(mine) : loadList(mine));
    if (view !== mine) return;
    clearTimeout(timer);
    timer = setTimeout(refresh, mine.kind === 'chat' ? CHAT_EVERY : LIST_EVERY);
  }

  function header(title, sub) {
    const top = el('header', 'msg-top');
    if (view.kind === 'chat') top.appendChild(iconButton('msg-icon', 'back', t('msg.back'), openList));
    top.appendChild(title);
    if (sub) top.appendChild(sub);
    top.appendChild(iconButton('msg-icon', 'close', t('crew.close'), close));
    return top;
  }
  function note(heading, text, action) {
    const box = el('div', 'msg-empty');
    box.innerHTML = '<svg class="msg-note" viewBox="0 0 120 96" aria-hidden="true"><path class="a" d="M8 14 78 6l34 26-10 54-84 4z"/><path class="b" d="M78 6l34 26-30 6z"/><path class="c" d="M18 90 58 46l44 40z"/></svg>';
    box.append(el('p', 'msg-empty-title', heading), el('p', 'msg-empty-text', text));
    if (action) box.appendChild(action);
    return box;
  }

  // ---------------------------------------------------------------- the list
  async function loadList(mine) {
    const r = await Crew.ui.api('/messages');
    if (view !== mine) return;
    if (!r.ok) { if (!mine.chats) { mine.error = Crew.ui.detail(r); drawList(); } return; }
    if (r.data.needs === 'friends') { close(); Crew.load(); return; }      // Friends itself was closed meanwhile
    const next = JSON.stringify(r.data);
    if (next === mine.drawn) return;          // nothing changed: leave the screen, and the focus, alone
    mine.drawn = next;
    mine.error = null;
    mine.needs = r.data.needs;
    mine.check = r.data.check;
    mine.chats = r.data.chats || [];
    if (!mine.needs) {
      const by = Object.fromEntries(mine.chats.filter(c => c.unread).map(c => [c.username, c.unread]));
      setUnread({ unread: Object.values(by).reduce((a, n) => a + n, 0), by });
    }
    drawList();
  }

  function drawList() {
    const title = el('h2', 'msg-title', t('msg.title'));
    title.id = 'messagesTitle';
    title.tabIndex = -1;
    const body = el('div', 'msg-body');
    const hadFocus = panel().contains(document.activeElement);
    const focused = hadFocus && document.activeElement.dataset.chat;
    const old = panel().querySelector('.msg-body');
    const top = old ? old.scrollTop : 0;
    if (!signedIn()) body.appendChild(signedOut());
    else if (view.error) body.appendChild(note(t('crew.errorTitle'), view.error, button('msg-go', t('crew.checkAgain'), refresh)));
    else if (view.needs) body.appendChild(needs());
    else if (view.chats && !view.chats.length) {
      body.appendChild(note(t('msg.noFriends'), t('msg.noFriendsText'), button('msg-go', t('crew.findTitle'), () => { close(); Crew.ui.openSearch(); })));
    } else if (view.chats) {
      const list = el('ul', 'msg-chats');
      view.chats.forEach(chat => list.appendChild(row(chat)));
      body.appendChild(list);
      body.appendChild(button('msg-link', t('msg.privacy'), () => window.AccountUI && AccountUI.open('setWhoSees')));
    } else body.appendChild(el('p', 'msg-loading', t('msg.loading')));
    panel().replaceChildren(header(title), body);
    body.scrollTop = top;
    const back = focused && [...body.querySelectorAll('[data-chat]')].find(b => b.dataset.chat === focused);
    if (back) back.focus({ preventScroll: true });
    else if (hadFocus || !view.greeted) title.focus();
    view.greeted = true;
  }

  function row(chat) {
    const person = Crew.ui.person(chat);
    const item = el('li');
    const b = button('msg-chat' + (chat.unread ? ' is-unread' : ''), undefined, () => openChat(person));
    b.dataset.chat = chat.username;
    b.dataset.paper = paperOf(chat.username);
    b.innerHTML = Crew.ui.avatarHtml(person);
    const text = el('span', 'msg-chat-text');
    text.appendChild(el('strong', '', person.name));
    const last = chat.last;
    const line = !chat.open ? t('msg.closedShort') : !last ? t('msg.sayHello') : last.mine ? t('msg.you', { text: last.text }) : last.text;
    text.appendChild(el('span', 'msg-chat-last' + (last && chat.open ? '' : ' is-hint'), line));
    b.appendChild(text);
    if (last) {
      const at = new Date(last.at);
      const today = dayKey(at) === dayKey(new Date());
      b.appendChild(el('time', 'msg-chat-time', today ? clock(at) : at.toLocaleDateString(locale(), { day: 'numeric', month: 'short' })));
    }
    if (chat.unread) {
      const n = el('span', 'msg-chat-count', chat.unread > 99 ? '99+' : String(chat.unread));
      n.setAttribute('aria-label', t('msg.unread', { n: chat.unread }));
      b.appendChild(n);
    }
    item.appendChild(b);
    return item;
  }

  function signedOut() {
    return note(t('msg.signInTitle'), t('msg.signInText'), button('msg-go', t('ai.signIn'), () => { close(); Auth.openEntryGate(); }));
  }
  function needs() {
    if (view.needs === 'parent') {
      const card = el('div', 'crew-card msg-gate');
      Crew.ui.parentGate(card, { check: view.check }, {
        purpose: 'messages', title: 'msg.parentTitle', sub: 'msg.parentSub', allowed: openList,
      });
      return card;
    }
    return note(t('msg.accountTitle'), t('msg.accountText'), button('msg-go', t('msg.accountGo'), () => { close(); Nav.activate('tutor'); }));
  }

  // ---------------------------------------------------------------- a chat
  async function loadChat(mine) {
    const { edits, limit } = mine;
    const name = encodeURIComponent(mine.friend.username);
    const r = await Crew.ui.api(`/messages/with/${name}?limit=${limit}`);
    // A message sent or deleted while this was on its way is newer than it.
    if (view !== mine || edits !== mine.edits || limit !== mine.limit) return;
    if (!r.ok) {
      if (r.status === 403 || r.status === 404) { openList(); Crew.load(); return; }   // no longer friends, or not allowed any more
      mine.offline = true;
      drawStatus();
      if (!mine.messages) drawLog();
      return;
    }
    const known = mine.messages && mine.messages.length ? mine.messages[mine.messages.length - 1].at : '';
    const heard = mine.messages && r.data.messages.filter(m => !m.mine && m.at > known);
    mine.offline = false;
    mine.messages = r.data.messages;
    mine.more = r.data.more && mine.limit < MOST;
    if (mine.open !== r.data.open) { mine.open = r.data.open; drawComposer(); }
    drawLog();
    drawStatus();
    if (heard) $('messagesHeard').textContent = heard.map(m => `${mine.friend.name}: ${m.text}`).join('. ');
    if (r.data.unread && onScreen()) {
      const read = await Crew.ui.api(`/messages/with/${name}/read`, { method: 'POST' });
      if (read.ok) forget(mine.friend.username);
    }
  }

  function drawChat() {
    const p = view.friend;
    const who = button('msg-who', undefined, () => Crew.ui.openFriend(p.username));
    who.innerHTML = Crew.ui.avatarHtml(p);
    const names = el('span', 'msg-who-text');
    const title = el('strong', '', p.name);
    title.id = 'messagesTitle';
    names.append(title, el('span', p.live ? 'is-live' : '', p.live ? t('msg.studying') : '@' + p.username));
    who.appendChild(names);
    const more = iconButton('msg-icon', 'more', t('msg.more'), () => {
      const open = menu.classList.toggle('hidden');
      more.setAttribute('aria-expanded', String(!open));
    });
    more.setAttribute('aria-expanded', 'false');
    more.setAttribute('aria-controls', 'messagesMenu');
    const menu = chatMenu(p);

    const log = el('ol', 'msg-log');
    log.id = 'messagesLog';
    let atEnd = true;
    log.addEventListener('scroll', () => {
      atEnd = nearEnd(log);
      if (atEnd) $('messagesNew').classList.add('hidden');
    }, { passive: true });
    // a phone's keyboard opens: the end stays in sight
    new ResizeObserver(() => { if (atEnd) log.scrollTop = log.scrollHeight; }).observe(log);
    const fresh = iconButton('msg-new hidden', 'down', t('msg.newBelow'), () => { log.scrollTop = log.scrollHeight; });
    fresh.id = 'messagesNew';
    const middle = el('div', 'msg-middle');
    middle.append(log, fresh);

    const status = el('p', 'msg-status');
    status.id = 'messagesStatus';
    status.setAttribute('role', 'status');
    // What arrives is read out from here; the list itself redraws too often.
    const heard = el('p', 'visually-hidden');
    heard.id = 'messagesHeard';
    heard.setAttribute('aria-live', 'polite');
    const composer = el('div', 'msg-composer');
    composer.id = 'messagesComposer';

    panel().replaceChildren(header(who, more), menu, middle, status, heard, composer);
    view.shown = false;
    drawComposer();
    drawLog();
    const input = $('messagesInput');
    // A phone would cover half the chat with its keyboard before it is read.
    if (input && !matchMedia('(pointer: coarse)').matches) input.focus();
    else who.focus();
  }

  function chatMenu(p) {
    const menu = el('div', 'msg-menu hidden');
    menu.id = 'messagesMenu';
    const status = r => { view.said = Crew.ui.detail(r); drawStatus(); };
    const add = (label, question, act) => {
      const b = button('msg-link is-danger', label, () => press());
      const press = askTwice(b, question, async () => {
        b.disabled = true;
        const r = await act();
        if (!r.ok) { b.disabled = false; status(r); }
      });
      menu.appendChild(b);
    };
    add(t('msg.deleteChat'), t('msg.deleteChatSure'), async () => {
      const mine = view;
      mine.edits++;
      const r = await Crew.ui.api('/messages/with/' + encodeURIComponent(p.username), { method: 'DELETE' });
      mine.edits++;
      if (r.ok) forgetUnsent(p.username);
      if (r.ok && view === mine) openList();
      return r;
    });
    menu.appendChild(button('msg-link is-danger', t('crew.report'), b => report(p, b)));
    add(t('crew.block'), t('crew.blockSure', { name: p.name }), async () => {
      const r = await Crew.ui.api('/crew/block', { method: 'POST', body: JSON.stringify({ username: p.username }) });
      if (r.ok) { openList(); Crew.load(); }
      return r;
    });
    return menu;
  }
  // Deleting a chat takes the messages that never left with it. One that is
  // on its way right now was written after, and stays.
  function forgetUnsent(username) {
    outbox.set(username, waiting(username).filter(m => m.state === 'sending'));
    helped.delete(username);
  }
  // The report takes the last messages with it, and closes the chat: whoever is
  // reported is blocked as well, unless that is switched off on the next card.
  async function report(p, b) {
    const mine = view;
    await Crew.ui.reportPerson(p, 'messages', b);
    if (!b.disabled) { mine.said = t('crew.error'); drawStatus(); return; }
    if (view === mine) close({ focusBack: false });       // the thank-you card has the focus now
  }

  function drawStatus() {
    const line = $('messagesStatus');
    if (!line || !view) return;
    const text = view.offline ? t('msg.offline') : view.said || '';
    if (line.textContent !== text) line.textContent = text;
  }

  // The messages as the screen shows them: a line for each new day, and
  // consecutive ones by the same person joined into a group.
  function items(messages, unsent, now = new Date()) {
    const delivered = new Set(messages.map(m => m.client_id).filter(Boolean));
    const all = messages.map(m => ({ key: m.client_id || m.id, id: m.id, mine: m.mine, text: m.text, date: new Date(m.at), state: 'sent' }))
      .concat(unsent.filter(m => !delivered.has(m.client_id))
        .map(m => ({ key: m.client_id, mine: true, text: m.text, date: m.date, state: m.state, reason: m.reason, error: m.error })));
    const out = [];
    all.forEach((m, i) => {
      const before = all[i - 1], after = all[i + 1];
      const joins = (a, b) => !!a && !!b && a.mine === b.mine && dayKey(a.date) === dayKey(b.date) && b.date - a.date < TOGETHER;
      if (!before || dayKey(before.date) !== dayKey(m.date)) out.push({ key: 'day-' + dayKey(m.date), day: dayName(m.date, now) });
      out.push({ ...m, first: !joins(before, m), last: !joins(m, after) });
    });
    return out;
  }

  const nearEnd = log => log.scrollHeight - log.scrollTop - log.clientHeight < 80;

  function drawLog({ toEnd = false } = {}) {
    const log = $('messagesLog');
    if (!log || !view) return;
    const p = view.friend;
    const first = !view.shown;             // the chat as it opens: at the end, and nothing moves
    if (view.messages) view.shown = true;
    const wasNearEnd = nearEnd(log), height = log.scrollHeight, top = log.scrollTop;
    const old = new Map([...log.children].map(node => [node.dataset.key, node]));

    const wanted = [];
    const put = (key, signature, make) => {
      const had = old.get(key);
      if (had && had.dataset.signature === signature) { wanted.push(had); return; }
      const node = make();
      node.dataset.key = key;
      node.dataset.signature = signature;
      if (!first && !had && !view.growing) node.classList.add('is-new');
      wanted.push(node);
    };
    const wrap = child => { const li = el('li', 'msg-aside'); li.appendChild(child); return li; };

    const unsent = waiting(p.username);
    if (!view.messages) {
      put('loading', 'loading' + !!view.offline, () => wrap(el('p', 'msg-loading', view.offline ? '' : t('msg.loading'))));
    } else if (!view.messages.length && !unsent.length) {
      put('empty', 'empty', () => wrap(note(t('msg.emptyTitle', { name: p.name }), t('msg.emptyText'))));
    }
    if (view.more) put('more', 'more', () => wrap(button('msg-link', t('msg.older'), older)));
    items(view.messages || [], unsent).forEach(m => {
      if (m.day) put(m.key, m.day, () => el('li', 'msg-day', m.day));
      else put(m.key, [m.state, m.first, m.last, m.reason, m.error, m.id].join(), () => bubble(m));
    });
    if (helped.has(p.username)) put('help', 'help', () => wrap(helpNote()));

    // Only what changed is touched, so a selection or a focused button stays.
    let at = log.firstChild;
    wanted.forEach(node => { if (node === at) at = at.nextSibling; else log.insertBefore(node, at); });
    while (at) { const next = at.nextSibling; at.remove(); at = next; }

    if (first || toEnd || wasNearEnd) log.scrollTop = log.scrollHeight;
    else if (view.growing) log.scrollTop = top + log.scrollHeight - height;
    else if (wanted.some(node => node.classList.contains('is-new') && node.classList.contains('is-theirs') && !old.has(node.dataset.key))) {
      $('messagesNew').classList.remove('hidden');
    }
    view.growing = false;
  }

  async function older(b) {
    b.disabled = true;
    view.limit = Math.min(MOST, view.limit + PAGE);
    view.growing = true;
    await refresh();
    b.disabled = false;                    // the same button stays while there is more, or to try again
  }

  function bubble(m) {
    const li = el('li', `msg ${m.mine ? 'is-mine' : 'is-theirs'} is-${m.state}${m.first ? ' is-first' : ''}${m.last ? ' is-last' : ''}`);
    const line = el('div', 'msg-line');
    const text = el('p', 'msg-text' + (onlyEmoji(m.text) ? ' is-emoji' : ''), m.text);
    line.appendChild(text);
    if (m.state === 'sent') {
      // Beside the message on hover or focus; a tap on it on a phone.
      text.addEventListener('click', () => {
        if (String(getSelection())) return;
        const on = li.classList.contains('is-picked');
        document.querySelectorAll('.msg.is-picked').forEach(other => other.classList.remove('is-picked'));
        li.classList.toggle('is-picked', !on);
      });
      if (m.mine) {
        const b = iconButton('msg-act', 'bin', t('msg.delete'), () => press());
        const press = askTwice(b, t('msg.deleteSure'), () => remove(m, b));
        line.appendChild(b);
      } else {
        line.appendChild(iconButton('msg-act', 'flag', t('crew.report'), b => report(view.friend, b)));
      }
    }
    li.appendChild(line);
    if (m.state === 'sending') li.appendChild(el('p', 'msg-meta', t('msg.sending')));
    else if (m.state === 'sent') { if (m.last) li.appendChild(el('time', 'msg-meta', clock(m.date))); }
    else li.appendChild(undelivered(m));
    return li;
  }
  function undelivered(m) {
    const box = el('div', 'msg-why');
    box.setAttribute('role', 'alert');
    box.appendChild(el('p', '', m.state === 'held' ? t('msg.held.' + m.reason) : m.error));
    const actions = el('div', 'msg-why-actions');
    if (m.state === 'held') actions.appendChild(button('msg-link', t('msg.edit'), () => edit(m)));
    else actions.appendChild(button('msg-link', t('msg.again'), () => again(m)));
    actions.appendChild(button('msg-link', t('msg.drop'), () => { drop(view.friend.username, m.key); drawLog(); focusInput(); }));
    box.appendChild(actions);
    return box;
  }
  function helpNote() {
    const box = el('div', 'msg-help');
    box.append(el('p', 'msg-help-title', t('msg.helpTitle')), el('p', '', t('msg.helpText')),
      button('msg-link', t('msg.helpClose'), () => { helped.delete(view.friend.username); drawLog(); focusInput(); }));
    return box;
  }

  async function remove(m, b) {
    const mine = view;
    b.disabled = true;
    mine.edits++;
    const r = await Crew.ui.api('/messages/' + encodeURIComponent(m.id), { method: 'DELETE' });
    mine.edits++;
    if (view !== mine) return;
    if (!r.ok) { b.disabled = false; mine.said = Crew.ui.detail(r); drawStatus(); return; }
    mine.messages = mine.messages.filter(other => other.id !== m.id);
    drawLog();
    focusInput();
  }

  // ---------------------------------------------------------------- writing
  function focusInput() { const input = $('messagesInput'); if (input) input.focus(); }
  function keepDraft() {
    const input = $('messagesInput');
    if (!input || !view || view.kind !== 'chat') return;
    if (input.value.trim()) drafts.set(view.friend.username, input.value);
    else drafts.delete(view.friend.username);
  }
  function fit(input) {
    const log = $('messagesLog');
    const end = nearEnd(log);
    input.style.height = 'auto';
    input.style.height = Math.min(input.scrollHeight, 132) + 'px';
    if (end) log.scrollTop = log.scrollHeight;             // the box took its room from the messages
    const left = MAX - input.value.length;
    const counter = $('messagesLeft');
    counter.textContent = left <= 100 ? t('msg.left', { n: left }) : '';
    $('messagesSend').disabled = !input.value.trim();
  }

  function drawComposer() {
    const box = $('messagesComposer');
    if (!box) return;
    const p = view.friend;
    if (!view.open) { keepDraft(); box.replaceChildren(el('p', 'msg-closed', t('msg.closed', { name: p.name }))); return; }
    const form = el('form', 'msg-form');
    const input = el('textarea', 'msg-input');
    input.id = 'messagesInput';
    input.rows = 1;
    input.maxLength = MAX;
    input.placeholder = t('msg.placeholder', { name: p.name });
    input.setAttribute('aria-label', input.placeholder);
    input.setAttribute('aria-describedby', 'messagesLeft');
    input.value = drafts.get(p.username) || '';
    const submit = el('button', 'msg-send');
    submit.id = 'messagesSend';
    submit.type = 'submit';
    submit.innerHTML = icon('send');
    submit.setAttribute('aria-label', t('msg.send'));
    submit.title = t('msg.send');
    const left = el('p', 'msg-left');
    left.id = 'messagesLeft';
    form.append(input, submit);
    box.replaceChildren(form, left);
    form.addEventListener('submit', e => { e.preventDefault(); write(input); });
    input.addEventListener('input', () => fit(input));
    input.addEventListener('keydown', e => {
      // Enter sends, Shift+Enter starts a new line. On a phone Enter is the new
      // line, and while a word is still being composed it belongs to the keyboard.
      if (e.key !== 'Enter' || e.shiftKey || e.isComposing || matchMedia('(pointer: coarse)').matches) return;
      e.preventDefault();
      write(input);
    });
    fit(input);
  }

  function write(input) {
    const text = input.value.trim();
    if (!text) return;
    const username = view.friend.username;
    input.value = '';
    drafts.delete(username);
    fit(input);
    view.said = '';
    drawStatus();
    outbox.set(username, [...waiting(username), { client_id: newId(), text, date: new Date(), state: 'sending' }]);
    drawLog({ toEnd: true });
    input.focus();
    deliver(username);
  }
  function drop(username, clientId) {
    outbox.set(username, waiting(username).filter(m => m.client_id !== clientId));
  }
  function again(m) {
    const username = view.friend.username;
    const message = waiting(username).find(x => x.client_id === m.key);
    if (!message) return;
    // to the end: what was sent meanwhile was sent before it
    outbox.set(username, [...waiting(username).filter(x => x !== message), Object.assign(message, { state: 'sending', date: new Date() })]);
    drawLog({ toEnd: true });
    focusInput();
    deliver(username);
  }
  function edit(m) {
    const input = $('messagesInput');
    drop(view.friend.username, m.key);
    drawLog();
    if (!input) return;
    input.value = [m.text, input.value.trim()].filter(Boolean).join('\n').slice(0, MAX);
    fit(input);
    input.focus();
  }

  // One after the other, so they arrive in the order they were written.
  async function deliver(username) {
    if (sending.has(username)) return;
    sending.add(username);
    const next = () => waiting(username).find(m => m.state === 'sending');
    for (let m = next(); m; m = next()) {
      const r = await Crew.ui.api('/messages/with/' + encodeURIComponent(username), {
        method: 'POST', body: JSON.stringify({ client_id: m.client_id, text: m.text }),
      });
      if (!waiting(username).includes(m)) continue;          // signed out, or dropped meanwhile
      const here = view && view.kind === 'chat' && view.friend.username === username ? view : null;
      if (r.ok && r.data.status === 'sent') {
        drop(username, m.client_id);
        if (r.data.help) helped.add(username);
        if (here && here.messages && !here.messages.some(x => x.id === r.data.message.id)) here.messages.push(r.data.message);
        if (here) here.edits++;
      } else if (r.ok) Object.assign(m, { state: 'held', reason: r.data.reason });
      else Object.assign(m, { state: 'failed', error: Crew.ui.detail(r) });
      if (here) drawLog({ toEnd: true });
    }
    sending.delete(username);
  }

  // ---------------------------------------------------------------- the rest of the app
  function reset() {
    outbox.clear();
    drafts.clear();
    helped.clear();
    setUnread({ unread: 0, by: {} });
    close({ focusBack: false });
    askUnread();
  }

  // Everything was deleted, from Settings.
  function wiped() {
    [...outbox.keys(), ...helped].forEach(forgetUnsent);
    setUnread({ unread: 0, by: {} });
    if (view) openList();
  }

  function init() {
    if (!$('crewStage')) return;
    const userId = () => { const u = window.Auth && Auth.getUser(); return u ? String(u.id) : ''; };
    let who = userId();
    window.addEventListener('climby:auth-changed', () => {
      const now = userId();
      if (who === now) return;                  // a changed name or photo is still the same person
      who = now;
      reset();
    });
    window.addEventListener('climby:lang-changed', () => {
      paintBadges();
      if (!view) return;
      keepDraft();
      view.drawn = null;
      (view.kind === 'chat' ? drawChat : drawList)();
    });
    window.addEventListener('climby:view-shown', e => { if (e.detail.view === 'crew') { askUnread(); refresh(); } });
    window.addEventListener('climby:focus-live', askUnread);
    document.addEventListener('visibilitychange', () => { askUnread(); refresh(); });
    window.addEventListener('resize', place);
    // Heard on the way down, before crew.js: a card open over the chat is its
    // to close, and closing it gives the focus back to the panel.
    document.addEventListener('keydown', e => {
      if (e.key !== 'Escape' || !onScreen() || $('crewCardWrap').classList.contains('is-open')) return;
      if (!$('messagesPanel').contains(document.activeElement)) return;
      e.stopPropagation();
      if (view.kind === 'chat') openList(); else close();
    }, true);
    setInterval(askUnread, BADGES_EVERY);
    askUnread();
  }

  document.addEventListener('DOMContentLoaded', init);
  return { openList, openChat, paintBadges, wiped, items, onlyEmoji, paperOf };
})();

window.Messages = Messages;
