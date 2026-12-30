// crew.js: the Friends page (called Crew in the code).
//
// One window, as in any messenger: friend requests and friends on the left,
// each with the last thing said, and the chat on the right (messages.js). While
// no chat is open, your own card is there: your points, and what friends may
// see of you.
//
// The order of the friends says nothing about points: a list of friends is not
// a league table. Points (holds in the code) are earned by studying and never
// buy answers.
//
// Signed out, the same page shows made-up friends and says so.
const Crew = (() => {
  const $ = id => document.getElementById(id);
  const t = (k, v) => (window.t ? window.t(k, v) : k);
  const BACKEND = window.CLIMBY_BACKEND;
  const WIDE = 860;           // from this width on, the chat has room beside the list

  let data = null;            // { me, friends, incoming, outgoing }, or null while a gate is up
  let mode = 'demo';          // 'demo' (signed out) | 'live' (the server's data) | 'gate'
  let built = false;
  let loadSeq = 0;
  let cameFrom = null;        // what had the focus before a card opened

  // ---------------------------------------------------------------- the server
  // One call to the server. Never throws: { ok, status, data }.
  async function api(path, options = {}) {
    const token = window.Auth && Auth.getToken();
    if (!token) return { ok: false, status: 401, data: {} };
    let res;
    try {
      res = await Net.fetch(BACKEND + path, {
        ...options,
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      });
    } catch {
      return { ok: false, status: 0, data: {} };
    }
    if (res.status === 401) { Auth.logout(); return { ok: false, status: 401, data: {} }; }
    const body = await res.json().catch(() => ({}));
    return { ok: res.ok, status: res.status, data: body };
  }

  function detail(r) {
    const d = r && r.data && r.data.detail;
    if (typeof d === 'string') return d;
    return r && r.status === 0 ? t('crew.offline') : t('crew.error');
  }

  // A photo from the server goes into a style attribute: only a real image data URL may.
  const PHOTO = /^data:image\/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+$/;
  const safePhoto = v => (typeof v === 'string' && PHOTO.test(v) ? v : null);

  // One person as the server sends them, in the shape the page draws.
  const person = p => ({
    id: p.username, name: p.name, username: p.username, grade: p.grade,
    holdsWeek: p.holds_week || 0, holdsTotal: p.holds_total || 0, streak: p.streak || 0,
    live: !!p.live, liveMin: p.live_minutes || 0, mutual: p.mutual || 0,
    // a friend who has not chosen to share their points shows none (not zero)
    sharesPoints: p.shares_points !== false,
    shareLive: !!p.share_live, sharePoints: !!p.share_points, sharePhoto: !!p.share_photo,
    photo: safePhoto(p.avatar), request: p.request || null,
    warnings: Array.isArray(p.warnings) ? p.warnings : [],
  });

  function fromApi(d) {
    const me = person(d.me);
    if (!me.photo && window.ProfilePhoto) me.photo = safePhoto(ProfilePhoto.get());
    return {
      me,
      friends: (d.friends || []).map(person),
      incoming: (d.incoming || []).map(person),
      outgoing: new Set(d.outgoing || []),
    };
  }

  function demo() {
    const friend = (name, username, grade, mutual, points, live = 0) => person({
      name, username, grade, mutual, live: live > 0, live_minutes: live,
      holds_week: points[0], holds_total: points[1], streak: points[2] });
    return {
      me: null,
      friends: [
        friend('Ana', 'ana.k', 8, 4, [31, 412, 9], 42), friend('Mila', 'milaaa', 9, 5, [27, 377, 12], 15),
        friend('Dani', 'dani.p', 7, 1, [11, 140, 1]), friend('Ivo', 'ivo_08', 8, 2, [19, 260, 3]),
        friend('Krasi', 'krasi9', 9, 2, [36, 520, 15]), friend('Niya', 'niya', 8, 3, [22, 301, 6]),
      ],
      incoming: [], outgoing: new Set(),
    };
  }

  // ---------------------------------------------------------------- small things
  function esc(s) {
    return String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  // Their photo if they show it, or else their initial. The tint comes from the
  // username, so it is the same on every device.
  const TINTS = ['pink', 'amber', 'sky', 'coral', 'leaf', 'violet'];
  function tintOf(username) {
    let h = 0;
    for (const c of String(username || '')) h = (h * 33 + c.charCodeAt(0)) >>> 0;
    return TINTS[h % TINTS.length];
  }
  function avatarHtml(p) {
    const photo = safePhoto(p.photo);
    return `<span class="crew-avatar" data-tint="${tintOf(p.username)}"${photo ? ` style='background-image:url("${photo}")'` : ''} aria-hidden="true">${
      photo ? '' : esc([...(p.name || '?').trim()][0].toUpperCase())}</span>`;
  }
  const mutualText = n => t(n === 1 ? 'crew.mutualOne' : 'crew.mutual', { n });
  const CLOSE = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg>';

  // ---------------------------------------------------------------- the page
  function build() {
    $('crewStage').innerHTML = `
      <div class="crew-people">
        <button id="crewAddBtn" class="btn-secondary crew-find" type="button"></button>
        <section id="crewRequests" class="crew-requests hidden" aria-labelledby="crewRequestsTitle"></section>
        <div id="crewList"><p class="crew-loading">${esc(t('msg.loading'))}</p></div>
      </div>
      <div class="crew-side"><section id="crewMine" class="crew-mine" aria-labelledby="crewMineName"></section></div>`;
    $('crewAddBtn').addEventListener('click', () => (mode === 'demo' ? Auth.openEntryGate() : openSearch()));
    $('crewList').addEventListener('click', e => {
      const row = e.target.closest('.crew-row');
      const p = row && data.friends.find(f => f.username === row.dataset.username);
      if (p) Messages.openChat(p);
    });
    // Measured on what holds the page, never on the page: opening a chat changes
    // the page's own width, and the two layouts would take turns for ever.
    const room = $('view-crew').parentElement;
    new ResizeObserver(() => $('view-crew').classList.toggle('is-wide', room.clientWidth >= WIDE)).observe(room);
    built = true;
  }

  // Draws html into host unless it is there already, and gives the focus back
  // to the button that had it.
  const drawn = new WeakMap();
  function put(host, html) {
    if (drawn.get(host) === html) return false;
    const key = host.contains(document.activeElement) && document.activeElement.dataset.key;
    host.innerHTML = html;
    drawn.set(host, html);
    const again = key && [...host.querySelectorAll('[data-key]')].find(b => b.dataset.key === key);
    if (again) again.focus({ preventScroll: true });
    return true;
  }

  function render(d) {
    data = d;
    if (!built) build();
    const view = $('view-crew');
    view.classList.remove('is-gated');
    const alone = mode === 'live' && !data.friends.length;
    $('crewAddBtn').className = `${alone ? 'btn-primary' : 'btn-secondary'} crew-find`;   // the one thing to do here
    $('crewAddBtn').textContent = t(mode === 'demo' ? 'crew.signInToAdd' : 'crew.addFriend');
    drawRequests();
    drawList();
    drawMine();
  }

  function drawRequests() {
    const host = $('crewRequests');
    host.classList.toggle('hidden', !data.incoming.length);
    if (!put(host, `<h2 id="crewRequestsTitle" class="crew-h2">${esc(t('crew.wantsYou'))}</h2>
      <div role="list">${data.incoming.map(p => personRow(p, warningsHtml(p) + requestButtons(p))).join('')}</div>
      <p class="crew-card-msg" role="status"></p>`)) return;
    host.querySelectorAll('[data-accept]').forEach(b => b.addEventListener('click', () => answer('accept', b.dataset.accept, b, host)));
    host.querySelectorAll('[data-decline]').forEach(b => b.addEventListener('click', () => answer('decline', b.dataset.decline, b, host)));
    host.querySelectorAll('[data-report]').forEach(b => b.addEventListener('click', () => {
      const p = data.incoming.find(x => x.username === b.dataset.report);
      if (p) reportPerson(p, 'crew-request');
    }));
  }

  // With a warning, yes and no weigh the same: neither is the bright one.
  function requestButtons(p) {
    const no = esc(t('crew.decline'));
    const warned = !!describedBy(p);
    return `<span class="crew-pair">
      <button class="crew-add${warned ? ' is-quiet' : ''}" type="button" data-key="yes-${esc(p.username)}" data-accept="${esc(p.username)}"${describedBy(p)}>${esc(t('crew.accept'))}</button>
      ${warned ? `<button class="crew-add is-quiet" type="button" data-key="no-${esc(p.username)}" data-decline="${esc(p.username)}">${no}</button>`
        : `<button class="crew-x" type="button" data-key="no-${esc(p.username)}" data-decline="${esc(p.username)}" aria-label="${no}" title="${no}">${CLOSE}</button>`}
      <button class="crew-x crew-flag" type="button" data-key="flag-${esc(p.username)}" data-report="${esc(p.username)}" aria-label="${esc(t('crew.reportAria', { name: p.name }))}" title="${esc(t('crew.report'))}">${FLAG}</button></span>`;
  }

  // Yes or no to a request. One that did not reach the server must not look done.
  async function answer(kind, username, b, card) {
    b.disabled = true;
    const r = await api('/crew/requests/' + kind, { method: 'POST', body: JSON.stringify({ username }) });
    if (!r.ok) { say(card, detail(r)); b.disabled = false; return false; }
    await load();
    if (document.activeElement === document.body) $('crewAddBtn').focus({ preventScroll: true });
    return true;
  }

  // Chats first, the newest on top; everyone else by name.
  function inOrder() {
    const at = p => (Messages.about(p.username) || {}).at || '';
    return [...data.friends].sort((a, b) => at(b).localeCompare(at(a)) || a.name.localeCompare(b.name));
  }

  function rowHtml(p) {
    const chat = Messages.about(p.username);
    const n = chat ? chat.unread : 0;
    const line = chat ? chat.line : p.live ? t('crew.liveFor', { n: p.liveMin }) : '@' + p.username;
    return `<li><button type="button" class="crew-row${p.live ? ' is-live' : ''}${n ? ' is-unread' : ''}" data-key="${esc(p.username)}" data-username="${esc(p.username)}"
        ${Messages.isOpen(p.username) ? 'aria-current="true"' : ''}>
      ${avatarHtml(p)}
      <span class="crew-row-text"><strong>${esc(p.name)}</strong><span class="crew-row-line${p.live && !chat ? ' crew-now' : ''}">${esc(line)}</span></span>
      <span class="crew-row-end">${p.live && chat ? `<span class="crew-now">${esc(t('msg.studying'))}</span>` : chat && chat.when ? `<time>${esc(chat.when)}</time>` : ''}
        ${n ? `<span class="crew-count" aria-label="${esc(t('msg.unread', { n }))}">${n > 99 ? '99+' : n}</span>` : ''}</span>
    </button></li>`;
  }

  function drawList() {
    if (!built || !data) return;
    const host = $('crewList');
    if (data.friends.length) { put(host, `<ul class="crew-rows">${inOrder().map(rowHtml).join('')}</ul>`); return; }
    put(host, `<div class="crew-none">
      <h2 class="crew-h2">${esc(t('crew.noneTitle'))}</h2>
      <p>${esc(t('crew.noneText'))}</p></div>`);
  }

  // ---------------------------------------------------------------- your own card
  function drawMine() {
    const host = $('crewMine');
    const me = data.me;
    if (!me) {
      host.classList.add('is-note');
      if (!put(host, `<h2 id="crewMineName" class="crew-h2">${esc(t('crew.previewTitle'))}</h2>
        <p>${esc(t('crew.previewText'))}</p>
        <button class="btn-primary" type="button">${esc(t('ai.signIn'))}</button>`)) return;
      host.querySelector('.btn-primary').addEventListener('click', () => Auth.openEntryGate());
      return;
    }
    host.classList.remove('is-note');
    const share = (what, on, key) => `<label class="crew-share-row"><input type="checkbox" role="switch" data-key="share-${what}" data-share="${what}"${on ? ' checked' : ''}><span>${esc(t(key))}</span></label>`;
    if (!put(host, `
      <div class="crew-mine-card">
        <div class="crew-id">${avatarHtml(me)}
          <div><h2 id="crewMineName" class="crew-name">${esc(me.name)}</h2>
          <p class="crew-handle"><span>@${esc(me.username)}</span>
            <button class="crew-link" type="button" data-key="copy" data-act="copy">${esc(t('crew.copyName'))}</button></p></div></div>
        ${statsHtml(me, window.Prefs && Prefs.get('streak') === 'off')}
        <div class="crew-sharing">
          <h3 class="crew-h3">${esc(t('crew.sharingTitle'))}</h3>
          ${share('live', me.shareLive, 'crew.shareLive')}${share('points', me.sharePoints, 'crew.sharePoints')}${share('photo', me.sharePhoto, 'crew.sharePhoto')}
          <p class="crew-sharing-note">${esc(t('crew.sharingNote'))}</p>
        </div>
        <div class="crew-mine-actions">
          <button class="btn-secondary" type="button" data-key="edit" data-act="edit">${esc(t('crew.editProfile'))}</button>
          <button class="btn-secondary" type="button" data-key="photo" data-act="photo">${esc(t('crew.changePhoto'))}</button>
        </div>
        <p class="crew-card-msg" role="status"></p>
      </div>`)) return;
    const on = (act, fn) => host.querySelector(`[data-act="${act}"]`).addEventListener('click', fn);
    on('copy', async () => {
      try { await navigator.clipboard.writeText(me.username); say(host, t('crew.copied', { name: '@' + me.username })); } catch { say(host, t('crew.error')); }
    });
    on('edit', () => window.AccountUI && AccountUI.open('accountRows'));
    on('photo', () => { const input = $('profilePhotoInput'); if (input) input.click(); });
    host.querySelectorAll('[data-share]').forEach(box => box.addEventListener('change', async () => {
      const r = await api('/crew/sharing', { method: 'POST', body: JSON.stringify({ [box.dataset.share]: box.checked }) });
      if (!r.ok) { box.checked = !box.checked; say(host, detail(r)); return; }
      const key = { live: 'shareLive', points: 'sharePoints', photo: 'sharePhoto' }[box.dataset.share];
      data.me[key] = box.checked;
      drawn.delete(host);               // the card on screen has moved on from what was drawn
      if (key === 'sharePhoto') {
        // On: the photo from Settings goes up now. Off: the server has
        // already deleted its copy.
        photoShared = box.checked;
        if (box.checked) await uploadPhoto();
      }
      say(host, t('crew.sharingSaved'));
    }));
  }

  const statsHtml = (p, noStreak) => `<dl class="crew-stats">${
    [['crew.statWeek', p.holdsWeek], ['crew.statTotal', p.holdsTotal], ...(noStreak ? [] : [['crew.statStreak', p.streak]])]
      .map(([k, n]) => `<div><dd>${n}</dd><dt>${esc(t(k))}</dt></div>`).join('')}</dl>`;

  // ---------------------------------------------------------------- the card
  // It hangs from the page itself: the points can be asked about from anywhere.
  function buildCard() {
    document.body.insertAdjacentHTML('beforeend', `<div id="crewCardWrap" class="crew-card-wrap" aria-hidden="true">
      <div id="crewCard" class="crew-card" role="dialog" aria-modal="true" aria-labelledby="crewCardTitle"></div></div>`);
    $('crewCardWrap').addEventListener('click', e => { if (e.target === $('crewCardWrap')) closeCard(); });
    // On the document, not the card: a list that redraws under the pointer
    // takes the focus with it, and Escape must still close the card.
    document.addEventListener('keydown', e => {
      if (document.querySelector('.report-panel:not(.hidden)')) return;   // on top of the card, and closes first
      if (e.key === 'Escape' && $('crewCardWrap').classList.contains('is-open')) { e.stopImmediatePropagation(); closeCard(); }
    }, true);
  }

  function openCard(html, focusSel) {
    // From one card to the next, the way back is still to where the first began.
    if (!$('crewCardWrap').classList.contains('is-open')) cameFrom = document.activeElement;
    const card = $('crewCard');
    card.innerHTML = `<button class="crew-card-close" type="button" aria-label="${esc(t('crew.close'))}">${CLOSE}</button>` + html;
    card.querySelector('.crew-card-close').addEventListener('click', closeCard);
    const wrap = $('crewCardWrap');
    wrap.classList.add('is-open');
    wrap.setAttribute('aria-hidden', 'false');
    setTimeout(() => (card.querySelector(focusSel || '.crew-card-close') || card).focus(), 60);
    return card;
  }

  function closeCard() {
    const wrap = $('crewCardWrap');
    if (!wrap.classList.contains('is-open')) return;
    wrap.classList.remove('is-open');
    wrap.setAttribute('aria-hidden', 'true');
    // The opener can be gone by now (a blocked or reported friend leaves the
    // list, a disabled button hands focus to the page); then focus goes to
    // the Add button rather than nowhere.
    const back = cameFrom && cameFrom !== document.body && cameFrom.isConnected ? cameFrom : visible() && $('crewAddBtn');
    if (back && back.focus) back.focus();
  }

  function openPerson(p) {
    const card = openCard(`
      <div class="crew-id">${avatarHtml(p)}
        <div><h2 id="crewCardTitle" class="crew-name">${esc(p.name)}</h2><p class="crew-handle">@${esc(p.username)}</p></div></div>
      <p class="crew-card-sub">${p.grade ? `<span>${esc(t('crew.grade', { g: p.grade }))}</span>` : ''}${p.mutual ? `<span>${esc(mutualText(p.mutual))}</span>` : ''}</p>
      ${p.live ? `<p class="crew-now">${esc(t('crew.liveFor', { n: p.liveMin }))}</p>` : ''}
      ${p.sharesPoints ? statsHtml(p) : `<p class="crew-private">${esc(t('crew.pointsPrivate', { name: p.name }))}</p>`}
      ${mode === 'live' ? `<div class="crew-actions"><button class="btn-secondary" type="button" data-act="cheer">${esc(t('crew.cheer'))}</button></div>
      <div class="crew-more">
        <button class="crew-link is-danger" type="button" data-act="report">${esc(t('crew.report'))}</button>
        <button class="crew-link" type="button" data-act="unfriend">${esc(t('crew.unfriend'))}</button>
        <button class="crew-link is-danger" type="button" data-act="block">${esc(t('crew.block'))}</button>
      </div>` : ''}
      <p class="crew-card-msg" role="status"></p>`);
    if (mode !== 'live') return;
    const cheer = card.querySelector('[data-act="cheer"]');
    cheer.addEventListener('click', async () => {
      cheer.disabled = true;
      const r = await api('/crew/cheer', { method: 'POST', body: JSON.stringify({ username: p.username }) });
      if (!r.ok) {
        say(card, r.status === 409 ? t('crew.cheeredAlready', { name: p.name }) : detail(r));
        cheer.textContent = t(r.status === 409 ? 'crew.cheeredShort' : 'crew.cheer');
        cheer.disabled = r.status === 409;
        return;
      }
      cheer.textContent = t('crew.cheered', { name: p.name });
    });
    // Two presses for the lasting ones: the first asks, the second does.
    card.querySelectorAll('[data-act="unfriend"], [data-act="block"]').forEach(btn => {
      btn.addEventListener('click', async () => {
        if (!btn.dataset.armed) {
          btn.dataset.armed = '1';
          btn.textContent = t(btn.dataset.act === 'block' ? 'crew.blockSure' : 'crew.unfriendSure', { name: p.name });
          return;
        }
        btn.disabled = true;
        const r = await api('/crew/' + btn.dataset.act, { method: 'POST', body: JSON.stringify({ username: p.username }) });
        if (!r.ok) { say(card, detail(r)); btn.disabled = false; return; }
        Messages.closeWith(p.username);
        closeCard();
        load();
      });
    });
    const reportBtn = card.querySelector('[data-act="report"]');
    reportBtn.addEventListener('click', () => reportPerson(p, 'crew-card'));
  }

  function personRow(p, action, after = '') {
    const sub = p.mutual ? mutualText(p.mutual) : p.grade ? t('crew.grade', { g: p.grade }) : '';
    return `<div class="crew-result${after ? ' has-warn' : ''}" role="listitem">${avatarHtml(p)}
      <div class="crew-result-text"><strong>${esc(p.name)}</strong><span>@${esc(p.username)}</span>${sub ? `<span>${esc(sub)}</span>` : ''}</div>
      ${action}${after}</div>`;
  }

  // Warnings on a request (Design 1): what the person asked should know before
  // saying yes. They never block. Each one says what it means in a line, and
  // Accept is described by the whole box, so a screen reader hears it too.
  const WARN = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3.5 2.5 20h19z"/><path d="M12 10v4.5M12 17.4v.1"/></svg>';
  const warnId = p => `crew-warn-${p.username.replace(/[^a-z0-9_-]/gi, '-')}`;
  function warnLine(w) {
    switch (w.kind) {
      case 'no_mutual': return [t('crew.warnNoMutual'), t('crew.warnNoMutualWhy')];
      case 'new_account': {
        const n = Number(w.days) || 0;
        return [n === 0 ? t('crew.warnNewToday') : n === 1 ? t('crew.warnNewOne') : t('crew.warnNew', { n }), t('crew.warnNewWhy')];
      }
      case 'grade_gap': return [t('crew.warnGrade'), t('crew.warnGradeWhy', { g: Number(w.grade), mine: Number(w.mine) })];
      case 'age_gap': return [t('crew.warnGrade'), t('crew.warnAgeWhy')];
      case 'reported': return [t('crew.warnReported'), t('crew.warnReportedWhy')];
      default: return null;
    }
  }
  function warningsHtml(p) {
    const lines = (p.warnings || []).map(warnLine).filter(Boolean);
    if (!lines.length) return '';
    return `<div class="crew-warn" id="${warnId(p)}" role="group" aria-label="${esc(t('crew.warnAria'))}">
      <ul>${lines.map(([label, why]) => `<li><span class="crew-warn-chip">${WARN}${esc(label)}</span><span class="crew-warn-why">${esc(why)}</span></li>`).join('')}</ul>
      <p class="crew-warn-only">${esc(t('crew.warnOnly'))}</p></div>`;
  }
  const describedBy = p => (p.warnings && p.warnings.some(warnLine) ? ` aria-describedby="${warnId(p)}"` : '');

  // ---------------------------------------------------------------- finding friends
  function openSearch() {
    const card = openCard(`
      <h2 id="crewCardTitle" class="crew-name">${esc(t('crew.findTitle'))}</h2>
      <p class="crew-card-sub">${esc(t('crew.findSub'))}</p>
      <div class="crew-search-field">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.2-4.2"/></svg>
        <input class="crew-input" type="search" autocomplete="off" spellcheck="false" maxlength="40" placeholder="${esc(t('crew.findPlaceholder'))}" aria-label="${esc(t('crew.findPlaceholder'))}">
      </div>
      <div class="crew-results" role="list"></div>
      <p class="crew-card-msg" role="status"></p>`, '.crew-input');
    const input = card.querySelector('.crew-input');
    const list = card.querySelector('.crew-results');
    const sent = new Set(data.outgoing);
    const nowFriends = new Set();
    let results = null;           // what the server found for the text typed, or null
    let seq = 0;
    let timer = 0;
    const typed = () => input.value.trim().toLowerCase().replace(/^@/, '');

    const addBtn = p => {
      if (nowFriends.has(p.username)) return `<button class="crew-add is-sent" type="button" disabled>${esc(t('crew.nowFriends'))}</button>`;
      if (p.request === 'incoming') return `<button class="crew-add" type="button" data-accept="${esc(p.username)}"${describedBy(p)}>${esc(t('crew.accept'))}</button>`;
      const isSent = sent.has(p.username) || p.request === 'sent';
      return `<button class="crew-add${isSent ? ' is-sent' : ''}" type="button" data-add="${esc(p.username)}"${isSent ? ' disabled' : ''}>${esc(t(isSent ? 'crew.sent' : 'crew.add'))}</button>`;
    };

    const draw = () => {
      const q = typed();
      const hint = !q ? 'crew.findHint' : q.length < 3 ? 'crew.findMore' : results === null ? 'crew.searching' : !results.length ? 'crew.noOne' : '';
      list.innerHTML = hint ? `<p class="crew-hint">${esc(t(hint))}</p>`
        : results.map(p => personRow(p, addBtn(p), p.request === 'incoming' && !nowFriends.has(p.username) ? warningsHtml(p) : '')).join('');
      list.querySelectorAll('[data-add]').forEach(b => b.addEventListener('click', () => add(b)));
      list.querySelectorAll('[data-accept]').forEach(b => b.addEventListener('click', async () => {
        if (await answer('accept', b.dataset.accept, b, card)) { nowFriends.add(b.dataset.accept); draw(); }
      }));
    };

    async function add(b) {
      const name = b.dataset.add;
      b.disabled = true;
      const r = await api('/crew/requests', { method: 'POST', body: JSON.stringify({ username: name }) });
      if (!r.ok) { say(card, detail(r)); b.disabled = false; return; }
      if (r.data.status === 'friends') { nowFriends.add(name); load(); } else { sent.add(name); data.outgoing.add(name); }
      draw();
    }

    input.addEventListener('input', () => {
      results = null;
      draw();
      clearTimeout(timer);
      const mine = ++seq;
      const q = typed();
      if (q.length < 3) return;
      timer = setTimeout(async () => {
        const r = await api('/crew/search?q=' + encodeURIComponent(q));
        if (mine !== seq) return;            // a newer search is on its way
        results = r.ok && Array.isArray(r.data) ? r.data.map(person) : [];
        draw();
        say(card, r.ok ? '' : detail(r));
      }, 260);
    });
    draw();
  }

  // ---------------------------------------------------------------- reporting
  // First a tap on what it is about, then a few words if they want, whether to
  // block as well, and Send. Nothing is filed and nobody is blocked before that.
  const FLAG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 21V4"/><path d="M5 4.5h12l-2.5 4 2.5 4H5"/></svg>';
  const REASONS = [
    ['mean', 'crew.reasonMean', '<path d="M4 5.5h16v11H11l-4.5 3.5v-3.5H4z"/><path d="m10 9 4 4M14 9l-4 4"/>'],
    ['threats', 'crew.reasonThreats', '<path d="M12 4 2.8 19.5h18.4z"/><path d="M12 10v4.5M12 17.2v.1"/>'],
    ['sexual', 'crew.reasonSexual', '<circle cx="12" cy="12" r="8.5"/><path d="m6 6 12 12"/>'],
    ['personal', 'crew.reasonPersonal', '<rect x="3.5" y="5.5" width="17" height="13" rx="2.5"/><circle cx="9" cy="11" r="1.9"/><path d="M6 15.5c.6-1.5 1.7-2 3-2s2.4.5 3 2M14.5 10h3M14.5 13.5h3"/>'],
    ['pretending', 'crew.reasonPretending', '<circle cx="12" cy="8.5" r="3.8"/><path stroke-dasharray="2.6 2.6" d="M4.5 20c1.2-3.8 4-5.5 7.5-5.5s6.3 1.7 7.5 5.5"/>'],
    ['other', 'crew.reasonOther', '<path stroke-width="2.6" d="M6 12h.01M12 12h.01M18 12h.01"/>'],
  ];
  const line = d => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;

  // One unsent report per person: closing the card by accident, or a send that
  // fails, loses nothing. `reporting` is the one on the card now.
  const unsent = new Map();
  let reporting = null;
  const reportOpen = r => reporting === r && !!$('crewReport') && $('crewCardWrap').classList.contains('is-open');

  function reportPerson(p, screen) {
    if (mode !== 'live') return;
    const r = unsent.get(p.username) || { p, step: 1, reason: '', note: '', block: true, error: '', sending: false };
    r.screen = screen;
    unsent.set(p.username, r);
    reporting = r;
    openCard('<div id="crewReport" class="crew-report"></div>', '#crewCardTitle');
    drawReport(r);
  }

  function drawReport(r) {
    const host = $('crewReport');
    const name = { name: r.p.name };
    const safe = `<p class="crew-report-safe">${esc(t('crew.reportSafe'))}</p>`;
    const go = (step, focus) => { r.step = step; r.error = ''; drawReport(r); host.querySelector(focus).focus(); };
    if (r.step === 1) {
      host.innerHTML = `<h2 id="crewCardTitle" class="crew-name" tabindex="-1">${esc(t('crew.reportAria', name))}</h2>
        <p class="crew-card-sub">${esc(t('crew.reportAbout'))}</p>
        <ul class="report-kinds">${REASONS.map(([v, k, d]) => `<li><button type="button" class="report-kind" data-reason="${v}">${line(d)}<span>${esc(t(k))}</span>${line('<path d="m9.5 6 6 6-6 6"/>')}</button></li>`).join('')}</ul>`;
      host.querySelectorAll('[data-reason]').forEach(b => b.addEventListener('click', () => { r.reason = b.dataset.reason; go(2, '#crewReportNote'); }));
      return;
    }
    if (r.step === 3) {
      host.innerHTML = `<div class="crew-report-mark" aria-hidden="true">✓</div>
        <h2 id="crewCardTitle" class="crew-name" tabindex="-1">${esc(t('crew.reportThanks'))}</h2>
        <p class="crew-card-sub">${esc(t('crew.reportSub', name))}</p>${safe}
        <div class="crew-actions"><button class="btn-primary" type="button" data-act="done">${esc(t('crew.reportDone'))}</button></div>`;
      host.querySelector('[data-act="done"]').addEventListener('click', closeCard);
      host.querySelector('#crewCardTitle').focus();
      return;
    }
    host.innerHTML = `<form novalidate autocomplete="off">
      <div class="crew-report-head"><button class="report-icon" type="button" data-act="back" aria-label="${esc(t('help.back'))}">${line('<path d="m14.5 6-6 6 6 6"/>')}</button>
        <h2 id="crewCardTitle" class="crew-name" tabindex="-1">${esc(t(REASONS.find(([v]) => v === r.reason)[1]))}</h2></div>
      <fieldset class="report-fields"${r.sending ? ' disabled' : ''}>
        <label class="report-label" for="crewReportNote">${esc(t('crew.reportWhat'))}</label>
        <textarea id="crewReportNote" rows="4" maxlength="1000" placeholder="${esc(t('crew.reportPlaceholder'))}"></textarea>
        <label class="crew-share-row crew-report-block"><input type="checkbox" role="switch" data-report-block${r.block ? ' checked' : ''}><span>${esc(t('crew.reportBlock', name))}</span></label>
      </fieldset>
      <p class="report-with">${esc(t('crew.reportWith', name))}</p>
      <p class="settings-note is-error${r.error ? '' : ' hidden'}" role="alert">${esc(r.error)}</p>
      <button class="btn-primary" type="submit"${r.sending ? ' disabled' : ''}>${esc(t(r.sending ? 'help.reportSending' : 'crew.reportSend'))}</button>
      ${safe}</form>`;
    const note = $('crewReportNote');
    const back = host.querySelector('[data-act="back"]');
    note.value = r.note;
    note.addEventListener('input', () => { r.note = note.value; });
    host.querySelector('[data-report-block]').addEventListener('change', e => { r.block = e.target.checked; });
    back.disabled = r.sending;
    back.addEventListener('click', () => go(1, `[data-reason="${r.reason}"]`));
    host.querySelector('form').addEventListener('submit', e => { e.preventDefault(); sendReport(r); });
  }

  async function sendReport(r) {
    if (r.sending) return;
    r.sending = true;
    r.error = '';
    drawReport(r);
    const version = window.Support ? await Support.version() : 'web';
    const res = await api('/crew/report', {
      method: 'POST',
      body: JSON.stringify({ username: r.p.username, screen: r.screen, app_version: version, block: r.block, reason: r.reason, note: r.note.trim() || null }),
    });
    r.sending = false;
    if (unsent.get(r.p.username) !== r) return;      // somebody else is signed in now
    if (!res.ok) {
      r.error = detail(res);
      if (reportOpen(r)) { drawReport(r); $('crewReport').querySelector('[type="submit"]').focus(); }
      else if (window.Toast) Toast.show(t('crew.reportNotSent'));
      return;
    }
    unsent.delete(r.p.username);
    r.step = 3;
    if (r.block) Messages.closeWith(r.p.username);     // whichever way the form was opened
    if (reportOpen(r)) drawReport(r);
    load();
  }

  // Unsent words belong to whoever wrote them.
  let reporter = '';
  function forgetReports() {
    const u = window.Auth && Auth.getUser && Auth.getUser();
    const id = u ? String(u.id) : '';
    if (id === reporter) return;
    reporter = id;
    unsent.clear();
    if (reporting && reportOpen(reporting)) closeCard();
    reporting = null;
  }

  function say(card, text) {
    const el = card.querySelector('.crew-card-msg');
    if (el) el.textContent = text || '';
  }

  // From the counter at the top of every page: how points are earned.
  function openPoints(total) {
    openCard(`
      <h2 id="crewCardTitle" class="crew-name">${esc(t('crew.walletTitle', { n: total }))}</h2>
      <p class="crew-card-sub">${esc(t('crew.walletSub'))}</p>
      <ul class="crew-earn">
        ${[['crew.earnSolved', 25], ['crew.earnOnTime', 20], ['crew.earnStreak', 15], ['crew.earnBreak', 10], ['crew.earnFocus', 5]].map(([k, n]) =>
          `<li><span>${esc(t(k))}</span><b>+${n}</b></li>`).join('')}
      </ul>`);
  }

  // ---------------------------------------------------------------- showing
  function demoShown() {
    loadSeq++;                // an answer still on its way is for somebody else
    mode = 'demo';
    render(demo());
  }

  // The real page. Called on showing it and after anything that changes it (a
  // new friend, a block).
  async function load() {
    if (!window.Auth || !Auth.isLoggedIn()) { demoShown(); return; }
    const mine = ++loadSeq;
    if (!built) build();
    const r = await api('/crew');
    if (mine !== loadSeq || $('view-crew').classList.contains('hidden')) return;
    if (!r.ok) {
      if (!data || mode !== 'live') gate('error', r);
      return;
    }
    if (r.data.needs) { gate(r.data.needs, r); return; }
    const opened = mode;
    mode = 'live';
    closeGate();
    photoShared = !!(r.data.me && r.data.me.share_photo);
    render(fromApi(r.data));
    HoldsFx.sync();
    if (opened !== 'live') Messages.follow();
  }

  // ---------------------------------------------------------------- the gates
  // Before Friends opens: set up (username, month and year of birth), wait for
  // a parent, or this is not a student account.
  const parentPolls = new WeakMap();      // card → its timer; Friends and Messages can both wait
  const FRIENDS_CHECK = { purpose: 'friends', title: 'crew.parentTitle', sub: 'crew.parentEmailSub', allowed: () => load() };
  // The Friends gate is drawn when its data arrives, which can be while
  // Settings (or another dialog) is open over it: focusing then pulled the
  // keyboard out of the dialog. Only the screen the student is on takes focus.
  function gateFocus(el) {
    if (!el || !el.isConnected) return;
    if (document.querySelector('.settings-overlay:not(.hidden), #ageGate:not(.hidden), #onboarding:not(.hidden)')) return;
    const view = el.closest('.view');
    if (view && view.classList.contains('hidden')) return;
    el.focus();
  }

  function closeGate() {
    const g = $('crewGate');
    if (g) g.remove();
  }

  function gate(kind, r) {
    mode = 'gate';
    data = null;
    closeCard();
    Messages.close({ focusBack: false });
    closeGate();
    $('view-crew').classList.add('is-gated');
    const box = document.createElement('div');
    box.id = 'crewGate';
    box.className = 'crew-gate';
    const card = document.createElement('section');
    card.className = 'crew-card crew-gate-card';
    card.setAttribute('aria-labelledby', 'crewGateTitle');
    box.appendChild(card);
    $('crewStage').appendChild(box);

    if (kind === 'setup') {
      const u = (window.Auth && Auth.getUser()) || {};
      const year = new Date().getFullYear();
      const years = [];
      for (let y = year - 6; y >= year - 20; y--) years.push(y);
      const months = Array.from({ length: 12 }, (_, i) => new Date(2000, i, 1).toLocaleString(window.I18n && I18n.get() === 'bg' ? 'bg-BG' : 'en-GB', { month: 'long' }));
      // The account already holds the month and year (PRI-03); Friends uses it.
      const known = !!(u.birth_year && u.birth_month);
      const suggestion = (r.data.username || u.username || (u.display_name || '').toLowerCase().normalize('NFKD').replace(/[^a-z0-9]/g, '')).slice(0, 20);
      card.innerHTML = `
        <h2 id="crewGateTitle" class="crew-name">${esc(t('crew.setupTitle'))}</h2>
        <p class="crew-card-sub">${esc(t(known ? 'crew.setupSubName' : 'crew.setupSub'))}</p>
        <form class="crew-setup" novalidate>
          <label class="crew-field"><span>${esc(t('crew.setupUsername'))}</span>
            <span class="crew-at"><b>@</b><input name="username" maxlength="20" autocomplete="off" autocapitalize="none" spellcheck="false" value="${esc(suggestion)}"${r.data.username ? ' readonly' : ''} required></span>
            <small>${esc(t(r.data.username ? 'crew.setupUsernameKept' : 'crew.setupUsernameHint'))}</small></label>
          ${known ? '' : `<div class="crew-field"><span>${esc(t('crew.setupBirth'))}</span>
            <span class="crew-row-pick">
              <select name="month" aria-label="${esc(t('crew.setupMonth'))}"><option value="">${esc(t('crew.setupMonth'))}</option>${months.map((m, i) => `<option value="${i + 1}">${esc(m)}</option>`).join('')}</select>
              <select name="year" aria-label="${esc(t('crew.setupYear'))}"><option value="">${esc(t('crew.setupYear'))}</option>${years.map(y => `<option value="${y}">${y}</option>`).join('')}</select>
            </span>
            <small>${esc(t('crew.setupBirthHint'))}</small></div>`}
          <button class="btn-primary crew-go" type="submit">${esc(t('crew.setupGo'))}</button>
          <p class="crew-card-msg" role="alert"></p>
        </form>`;
      const form = card.querySelector('form');
      form.addEventListener('submit', async e => {
        e.preventDefault();
        const username = form.username.value.trim().replace(/^@/, '').toLowerCase();
        const month = known ? 0 : Number(form.month.value), yearV = known ? 0 : Number(form.year.value);
        // an account that has a username keeps it (it may be how they sign in)
        if (!r.data.username && (!/^[a-z0-9][a-z0-9._]{1,18}[a-z0-9]$/.test(username) || username.includes('..'))) { say(card, t('crew.setupBadName')); return; }
        if (!known && (!month || !yearV)) { say(card, t('crew.setupNeedBirth')); return; }
        const go = form.querySelector('.crew-go');
        go.disabled = true;
        const body = known ? { username } : { username, birth_month: month, birth_year: yearV };
        const res = await api('/crew/profile', { method: 'POST', body: JSON.stringify(body) });
        go.disabled = false;
        if (!res.ok) { say(card, detail(res)); return; }
        if (window.Auth && Auth.updateUser) Auth.updateUser({ ...(Auth.getUser() || {}), username });
        closeGate();
        load();
      });
      setTimeout(() => gateFocus(r.data.username ? (form.month || form.querySelector('.crew-go')) : form.username), 80);
    } else if (kind === 'parent') {
      parentGate(card, r.data);
    } else if (kind === 'role') {
      card.innerHTML = `
        <h2 id="crewGateTitle" class="crew-name">${esc(t('crew.roleTitle'))}</h2>
        <p class="crew-card-sub">${esc(t('crew.roleSub'))}</p>`;
    } else {
      card.innerHTML = `
        <h2 id="crewGateTitle" class="crew-name">${esc(t('crew.errorTitle'))}</h2>
        <p class="crew-card-sub">${esc(detail(r))}</p>
        <div class="crew-actions"><button class="btn-primary" type="button" data-act="again">${esc(t('crew.checkAgain'))}</button></div>`;
      card.querySelector('[data-act="again"]').addEventListener('click', () => load());
      if (window.Support) Support.offer(card, r.status);
    }
  }

  // Under 14, Friends waits for a parent (decision 1). The child types a
  // parent's email; the parent gets a link; this card shows the code they type
  // there. The card checks every few seconds and opens Friends on its own the
  // moment the parent says yes. A linked parent with Climby can still allow it
  // from Family, so that way stays one tap away.
  function parentGate(card, info, ask = FRIENDS_CHECK) {
    clearInterval(parentPolls.get(card));
    const path = '/parent-check?purpose=' + ask.purpose;
    const check = info.check || { status: 'none' };
    // a linked parent can allow Friends from their own account, but not messages
    const family = ask !== FRIENDS_CHECK ? '' : `<button class="crew-link" type="button" data-act="family">${esc(t(info.has_parent ? 'crew.parentInApp' : 'crew.parentHasClimby'))}</button>`;
    if (check.status === 'pending') {
      const digits = String(check.code || '').split('').map(d => `<span>${esc(d)}</span>`).join('');
      card.innerHTML = `
        <h2 id="crewGateTitle" class="crew-name">${esc(t('crew.parentCodeTitle'))}</h2>
        <p class="crew-card-sub">${esc(t('crew.parentCodeSub', { email: check.email || '' }))}</p>
        <p class="crew-code" role="img" aria-label="${esc(t('crew.parentCodeAria', { code: String(check.code || '').split('').join(' ') }))}">${digits}</p>
        <p class="crew-wait" role="status"><span class="crew-wait-dot" aria-hidden="true"></span>${esc(t('crew.parentWaiting'))}</p>
        <div class="crew-more">
          <button class="crew-link" type="button" data-act="other">${esc(t('crew.parentOther'))}</button>
          ${family}
        </div>`;
      card.querySelector('[data-act="other"]').addEventListener('click', async e => {
        e.currentTarget.disabled = true;
        await api(path, { method: 'DELETE' });
        parentGate(card, { ...info, check: { status: 'none' } }, ask);
      });
      const poll = setInterval(async () => {
        if (!card.isConnected) { clearInterval(poll); return; }
        if (document.visibilityState !== 'visible') return;
        const r = await api(path);
        if (!r.ok || !card.isConnected || parentPolls.get(card) !== poll) return;
        if (r.data.status === 'allowed') { clearInterval(poll); ask.allowed(); }
        else if (r.data.status === 'none') parentGate(card, { ...info, check: r.data }, ask);
      }, 5000);
      parentPolls.set(card, poll);
      setTimeout(() => gateFocus(card.querySelector('[data-act="other"]')), 80);
    } else {
      card.innerHTML = `
        <h2 id="crewGateTitle" class="crew-name">${esc(t(ask.title))}</h2>
        <p class="crew-card-sub">${esc(t(ask.sub))}</p>
        <form class="crew-setup" novalidate>
          <label class="crew-field"><span>${esc(t('crew.parentEmailLabel'))}</span>
            <input class="crew-input" name="email" type="email" inputmode="email" autocomplete="off" autocapitalize="none" spellcheck="false" maxlength="254" required value="${esc((info.check && info.check.known_email) || '')}">
            <small>${esc(t(info.check && info.check.known_email ? 'crew.parentEmailKnown' : 'crew.parentEmailHint'))}</small></label>
          <button class="btn-primary crew-go" type="submit">${esc(t('crew.parentSend'))}</button>
          <p class="crew-card-msg" role="alert"></p>
        </form>
        <div class="crew-more">${family}</div>`;
      const form = card.querySelector('form');
      form.addEventListener('submit', async e => {
        e.preventDefault();
        const email = form.email.value.trim();
        if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
          form.email.setAttribute('aria-invalid', 'true');
          say(card, t('crew.parentBadEmail'));
          form.email.focus();
          return;
        }
        form.email.removeAttribute('aria-invalid');
        const go = form.querySelector('.crew-go');
        go.disabled = true;
        const lang = (window.I18n && I18n.get()) || 'en';
        const res = await api(path, { method: 'POST', body: JSON.stringify({ email, lang }) });
        go.disabled = false;
        if (!res.ok) { say(card, detail(res)); form.email.focus(); return; }
        if (res.data.status === 'allowed') { ask.allowed(); return; }
        parentGate(card, { ...info, check: res.data }, ask);
      });
      setTimeout(() => gateFocus(form.email), 80);
    }
    const viaFamily = card.querySelector('[data-act="family"]');
    if (viaFamily) viaFamily.addEventListener('click', () => window.AccountUI && AccountUI.open('setFamily'));
  }

  // ---------------------------------------------------------------- the rest of the app
  // The photo from Settings is the one friends see — but only once the
  // student has switched on "Show my photo to friends" (PRI-02). Until then it
  // never leaves the device. null: not known yet for this account.
  let photoShared = null;
  async function photoIsShared() {
    if (photoShared === null) {
      const r = await api('/crew');
      photoShared = !!(r.ok && r.data && r.data.me && r.data.me.share_photo);
    }
    return photoShared;
  }
  async function uploadPhoto() {
    if (!window.Auth || !Auth.isLoggedIn() || !window.ProfilePhoto) return;
    const photo = safePhoto(ProfilePhoto.get());
    if (!photo) { await api('/crew/avatar', { method: 'DELETE' }); return; }
    if (await photoIsShared()) await api('/crew/avatar', { method: 'POST', body: JSON.stringify({ data: photo }) });
  }

  // A focus session running: friends see it glow. A heartbeat every minute;
  // the server forgets it three minutes after the last one.
  let liveTimer = 0;
  function focusLive() {
    const running = !!(window.Focus && Focus.isRunning && Focus.isRunning());
    if (!window.Auth || !Auth.isLoggedIn()) {
      // signed out mid-session: stop the heartbeat instead of leaving it running
      if (liveTimer) { clearInterval(liveTimer); liveTimer = 0; }
      return;
    }
    if (running && !liveTimer) {
      api('/crew/live', { method: 'POST', body: JSON.stringify({ on: true }) });
      liveTimer = setInterval(() => {
        if (window.Focus && Focus.isRunning()) api('/crew/live', { method: 'POST', body: JSON.stringify({ on: true }) });
        else focusLive();
      }, 60000);
    } else if (!running && liveTimer) {
      clearInterval(liveTimer);
      liveTimer = 0;
      api('/crew/live', { method: 'POST', body: JSON.stringify({ on: false }) });
    }
  }

  const visible = () => built && !$('view-crew').classList.contains('hidden');

  function shown() {
    if (window.Auth && Auth.isLoggedIn()) load();
    else { closeGate(); demoShown(); }
  }

  function init() {
    if (!$('crewStage')) return;
    buildCard();
    window.addEventListener('climby:view-shown', e => {
      if (e.detail.view === 'crew') shown();
      else closeCard();
    });
    window.addEventListener('climby:account-left', () => { loadSeq++; closeCard(); demoShown(); });
    window.addEventListener('climby:lang-changed', () => { if (visible()) shown(); });
    forgetReports();
    window.addEventListener('climby:auth-changed', () => { forgetReports(); photoShared = null; if (visible()) shown(); });
    window.addEventListener('climby:photo-changed', () => {
      uploadPhoto().then(() => { if (visible()) shown(); });
    });
    document.addEventListener('visibilitychange', () => { if (visible() && mode === 'live' && document.visibilityState === 'visible') load(); });
    window.addEventListener('climby:focus-live', focusLive);
    window.addEventListener('climby:break-taken', () => {
      if (window.Auth && Auth.isLoggedIn()) {
        api('/crew/break', { method: 'POST' }).then(() => window.dispatchEvent(new CustomEvent('climby:holds-maybe')));
      }
    });
    if (!$('view-crew').classList.contains('hidden')) shown();
  }

  function openFriend(username) {
    const p = data && data.friends.find(f => f.username === username);
    if (p) openPerson(p);
  }

  // The list of chats came in: the same friends, with who is studying now. Any
  // others mean that someone was added or left meanwhile.
  function heard(chats) {
    if (mode !== 'live' || !data) return;
    const now = new Map(chats.map(c => [c.username, c]));
    if (now.size !== data.friends.length || data.friends.some(f => !now.has(f.username))) { load(); return; }
    data.friends.forEach(f => { f.live = !!now.get(f.username).live; });
    drawList();
  }

  document.addEventListener('DOMContentLoaded', init);
  // What messages.js draws its panel with.
  const ui = { api, detail, avatarHtml, parentGate, reportPerson, openFriend, drawList, heard, isLive: () => mode === 'live' };
  return { load, openPoints, ui };
})();

window.Crew = Crew;
