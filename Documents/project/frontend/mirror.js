// mirror.js — the first screen knows what you did.
//
// The home screen would look the same on day 1 and day 100. This is the
// greeting, and one line under it that changes every day — what you
// did yesterday (or today so far), what is due today, and how many days in a
// row you have shown up. People finish what already looks started; that is the
// whole trick, and it costs one request.
//
// It says nothing to a brand-new account. The cards are the invitation; a
// second empty state on top of them would only be noise. And it never counts
// what you *didn't* do — no "overdue", no "you missed yesterday". Effort only.
const Mirror = (() => {
  const $ = id => document.getElementById(id);
  const BACKEND = window.CLIMBY_BACKEND;

  // A calendar day, in the person's own time zone. ISO strings from the server
  // are UTC; "yesterday" has to mean the day the child remembers, not the one
  // in London.
  function dayKey(d) {
    return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
  }
  function dayOf(iso) { return dayKey(new Date(iso)); }
  function daysAgo(n) { const d = new Date(); d.setDate(d.getDate() - n); return dayKey(d); }
  // Task deadlines arrive as plain YYYY-MM-DD, with no time zone at all.
  function localDate(d) {
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  }

  async function get(path) {
    const res = await Net.fetch(BACKEND + path, {
      headers: { Authorization: `Bearer ${Auth.getToken()}` },
    });
    if (!res.ok) throw new Error(path + ' ' + res.status);
    return res.json();
  }

  // Consecutive days with any activity, ending today or yesterday. One missed
  // day is forgiven per streak: a streak that dies on the first missed day is a
  // streak that makes people quit on the second, because the thing they were
  // protecting is already gone.
  // A planned day off (Settings → rest days): missing it never breaks a run,
  // and it uses up no forgiveness. Studying on it still counts.
  function isRest(back) {
    if (!window.Prefs || Prefs.get('rest') !== 'weekend') return false;
    const d = new Date(); d.setDate(d.getDate() - back);
    return d.getDay() === 0 || d.getDay() === 6;
  }

  function streakOf(activeDays) {
    let n = 0;
    let back = activeDays.has(daysAgo(0)) ? 0 : 1;
    while (back < 120 && !activeDays.has(daysAgo(back)) && isRest(back)) back++;
    let grace = 1;
    for (;;) {
      if (activeDays.has(daysAgo(back))) { n++; back++; continue; }
      if (isRest(back) && back < 120) { back++; continue; }
      if (grace && n > 0) { grace = 0; back++; continue; }
      break;
    }
    return n;
  }

  // The one streak (GAP-07). Home and Focus mode used to count separately, and
  // could disagree: Focus counted focus sessions only and forgave no missed
  // day. Both now ask this, over every kind of effort /activity returns.
  // restToday: today is a planned day off with nothing done yet, so the run is
  // resting, not at risk; the screens say so instead of going quiet.
  function streakFromEvents(events) {
    const active = new Set((events || []).map(e => dayOf(e.at)));
    const streak = streakOf(active);
    return { streak, restToday: streak > 0 && isRest(0) && !active.has(daysAgo(0)) };
  }

  // The longest run of days in what the server sent (one missed day forgiven,
  // as above). Counted over calendar days, oldest to newest.
  function bestRun(activeDays) {
    let best = 0, run = 0, grace = 1;
    for (let back = 120; back >= 0; back--) {
      if (activeDays.has(daysAgo(back))) { run++; best = Math.max(best, run); }
      else if (isRest(back)) { /* a day off: the run stands */ }
      else if (run > 0 && grace) { grace = 0; }
      else { run = 0; grace = 1; }
    }
    return best;
  }

  function plural(n, one, many) { return n === 1 ? t(one) : t(many, { n }); }

  function summarise(day, events) {
    const on = events.filter(e => dayOf(e.at) === day);
    const q = on.filter(e => e.kind === 'question').length;
    const secs = on.filter(e => e.kind === 'session').reduce((a, e) => a + (e.seconds || 0), 0);
    const done = on.filter(e => e.kind === 'task').length;
    const solved = on.filter(e => e.kind === 'solved').length;
    const parts = [];
    if (solved) parts.push(plural(solved, 'mirror.solvedOne', 'mirror.solvedMany'));
    if (q) parts.push(plural(q, 'mirror.qOne', 'mirror.qMany'));
    if (secs >= 60) parts.push(t('mirror.min', { n: Math.round(secs / 60) }));
    if (done) parts.push(plural(done, 'mirror.doneOne', 'mirror.doneMany'));
    return parts;
  }

  let seq = 0;

  // The last few questions, on the ClimbAI page: a way back into each.
  const RECENT_MAX = 3;
  let recentSeq = 0;

  // Each panel answers with how many rows it drew: 0 for none, null when it
  // does not know (no answer from the server, or overtaken by a newer draw).
  async function renderRecent() {
    const box = $('recentAsked');
    const list = $('recentAskedList');
    if (!box || !list) return null;
    if (!window.Auth || !Auth.isLoggedIn()) { box.classList.add('hidden'); return 0; }
    const my = ++recentSeq;
    let scans;
    try { scans = await get('/scans'); } catch { return null; }
    if (my !== recentSeq) return null;
    scans = (scans || []).slice(0, RECENT_MAX);
    list.textContent = '';
    for (const scan of scans) {
      const li = document.createElement('li');
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'recent-card';
      const q = document.createElement('span');
      q.className = 'recent-asked-q';
      q.textContent = scan.question.length > 110 ? scan.question.slice(0, 107) + '…' : scan.question;
      const when = document.createElement('span');
      when.className = 'recent-asked-when';
      when.textContent = window.History && History.relativeAgo ? History.relativeAgo(scan.created_at) : '';
      btn.append(q, when);
      // the same as "continue" in Done: the chat opens with this question in it
      btn.addEventListener('click', () => {
        if (window.Chat) Chat.startFrom([{ role: 'user', text: scan.question }, { role: 'assistant', text: scan.answer }]);
      });
      li.appendChild(btn);
      list.appendChild(li);
    }
    box.classList.toggle('hidden', scans.length === 0);
    return scans.length;
  }

  // What is next on the Route: the few open tasks that are most urgent, the
  // same order the Route itself uses. Tapping one goes there.
  const NEXT_MAX = 4;
  let nextSeq = 0;

  function urgency(task) {
    const d = window.Checklist && Checklist.daysUntil ? Checklist.daysUntil(task.deadline) : null;
    return d === null ? Infinity : d;
  }

  async function renderNext() {
    const box = $('routeNext');
    const list = $('routeNextList');
    if (!box || !list) return null;
    if (!window.Auth || !Auth.isLoggedIn()) { box.classList.add('hidden'); return 0; }
    const my = ++nextSeq;
    let tasks;
    try { tasks = await get('/tasks'); } catch { return null; }
    if (my !== nextSeq) return null;
    if (window.Home) Home.update({ tasks: tasks || [] });
    const open = (tasks || []).filter(x => !x.done).sort((a, b) => urgency(a) - urgency(b)).slice(0, NEXT_MAX);
    list.textContent = '';
    for (const task of open) {
      const li = document.createElement('li');
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'route-next-item';
      btn.addEventListener('click', () => { if (window.Nav) Nav.activate('checklist'); });
      const text = document.createElement('span');
      text.className = 'recent-asked-q';
      text.textContent = task.text;
      const meta = document.createElement('span');
      meta.className = 'route-next-meta';
      if (task.subject) {
        const pill = document.createElement('span');
        pill.className = 'pill';
        pill.textContent = task.subject;
        meta.appendChild(pill);
      }
      if (window.Checklist && Checklist.deadlineLabel) {
        const dl = Checklist.deadlineLabel(task.deadline);
        const when = document.createElement('span');
        when.className = 'deadline' + (dl.overdue ? ' overdue' : '') + (dl.soon ? ' soon' : '');
        when.textContent = dl.text;
        meta.appendChild(when);
      }
      btn.append(text, meta);
      li.appendChild(btn);
      list.appendChild(li);
    }
    box.classList.toggle('hidden', open.length === 0);
    return open.length;
  }

  // The greeting: by first name when there is one, plain for a guest.
  function renderHello() {
    const h1 = $('homeHello');
    if (!h1) return;
    const user = (window.Auth && Auth.isLoggedIn() && Auth.getUser()) || {};
    const name = (user.display_name || '').trim().split(/\s+/)[0];
    h1.textContent = name ? t('home.hello', { name }) : t('home.helloGuest');
  }

  async function render() {
    const el = $('mirror');
    if (!el) return;
    // Events arrive from every screen — a task ticked on the Route, a chat
    // message. Fetching for a line that is inside a hidden view is a wasted
    // request; the view-shown handler redraws it the moment it matters. The
    // recent list is on the same screen and waits the same way.
    if (window.Nav && Nav.currentView && Nav.currentView() !== 'home') return;
    renderHello();
    renderNext();
    if (!window.Auth || !Auth.isLoggedIn()) { el.classList.add('hidden'); return; }
    const my = ++seq;
    let data;
    try {
      // /activity is every moment of effort in the last 120 days, uncapped —
      // the list endpoints stop at the last 30 or 50 items, which would cap a
      // daily user's streak at about two weeks. "today" goes along because the
      // server can't know which calendar day it is where the child sits.
      data = await get('/activity?today=' + localDate(new Date()));
    } catch {
      return; // the cards below still work; this line is a nicety, not a screen
    }
    if (my !== seq) return;

    const events = data.events || [];
    if (window.Home) Home.update({ events });
    const today = summarise(daysAgo(0), events);
    const yesterday = summarise(daysAgo(1), events);
    const dueToday = data.due_today || 0;

    const active = new Set(events.map(e => dayOf(e.at)));
    const { streak, restToday } = streakFromEvents(events);

    const sentences = [];
    if (today.length) sentences.push(t('mirror.today', { parts: today.join(', ') }));
    else if (yesterday.length) sentences.push(t('mirror.yesterday', { parts: yesterday.join(', ') }));
    if (dueToday) sentences.push(plural(dueToday, 'mirror.dueOne', 'mirror.dueMany'));

    // The streak can be switched off (Settings), and a broken one is never a
    // zero: what is shown then is everything already done — the days studied
    // and the best run — which missing a day does not take away.
    const showStreak = !window.Prefs || Prefs.get('streak') !== 'off';
    const best = bestRun(active);
    const total = active.size;
    const tail = !showStreak ? null
      : restToday && streak >= 2 ? t('mirror.restDay', { n: streak })
      : streak >= 2 ? t('mirror.streak', { n: streak })
      : total >= 3 ? t('mirror.daysSoFar', { n: total, best })
      : null;
    el.textContent = sentences.join(' ');
    el.classList.toggle('hidden', !sentences.length);

    // the streak closes the week card
    const run = $('homeStreak');
    if (!run) return;
    run.textContent = '';
    run.classList.toggle('hidden', !tail);
    if (tail && streak < 2) {
      const span = document.createElement('span');
      span.className = 'mirror-streak';
      span.append(tail);
      run.append(span);
    } else if (tail) {
      const flame = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      flame.setAttribute('class', 'streak-flame');
      flame.setAttribute('viewBox', '0 0 24 24');
      flame.setAttribute('fill', 'currentColor');
      flame.setAttribute('aria-hidden', 'true');
      const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      path.setAttribute('d', 'M13.5 2.5c.4 2.6-.7 4.2-2 5.6-1.4 1.5-2.9 2.9-2.9 5.4a5.4 5.4 0 0 0 10.8 0c0-1.6-.6-2.9-1.5-4.2-.3 1-.9 1.6-1.7 1.9.6-2.9-.6-6.6-2.7-8.7z');
      flame.append(path);
      const span = document.createElement('span');
      span.className = 'mirror-streak';
      span.append(flame, tail);
      run.append(span);
    }
  }

  function init() {
    const all = document.querySelector('#recentAsked .recent-asked-all');
    if (all) all.addEventListener('click', () => { if (window.Nav) Nav.activate('history'); });
    window.addEventListener('climby:view-shown', e => { if (e.detail.view === 'home') render(); if (e.detail.view === 'tutor') renderRecent(); });
    window.addEventListener('climby:account-left', () => {
      nextSeq++;
      ['routeNext', 'recentAsked', 'mirror'].forEach(id => $(id) && $(id).classList.add('hidden'));
      ['routeNextList', 'recentAskedList', 'mirror'].forEach(id => $(id) && $(id).replaceChildren());
    });
    window.addEventListener('climby:auth-changed', render);
    window.addEventListener('climby:lang-changed', render);
    // Something just happened on another screen — a task ticked, a session
    // saved, a question asked. The line should already be true when you return.
    window.addEventListener('climby:activity', () => { render(); if (window.Nav && Nav.currentView() === 'tutor') renderRecent(); });
    window.addEventListener('climby:tasks-changed', render);
    window.addEventListener('climby:pref-changed', e => { if (e.detail.key === 'streak' || e.detail.key === 'rest') render(); });
    render();
  }

  document.addEventListener('DOMContentLoaded', init);
  return { render, streakOf, streakFromEvents };
})();

window.Mirror = Mirror;
