// home.js — the cards beside the main column on Home, and the questions to try
// on the ClimbAI page.
//
// Everything here is drawn from what mirror.js already fetched (/activity and
// /tasks); this file asks the server for nothing. A new account has no week to
// draw, so it gets three first steps instead of an empty chart.
const Home = (() => {
  const $ = id => document.getElementById(id);
  let events = null;     // null: not known (yet)
  let tasks = null;

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }
  const lang = () => (window.I18n && I18n.get() === 'bg' ? 'bg-BG' : 'en-GB');
  const keyOf = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  function shift(from, days) { const d = new Date(from); d.setHours(12, 0, 0, 0); d.setDate(d.getDate() + days); return d; }

  // The last seven calendar days, oldest first, in the person's own time zone.
  function weekOf(list, now = new Date()) {
    const days = [];
    for (let back = 6; back >= 0; back--) {
      const date = shift(now, -back);
      days.push({ key: keyOf(date), date, seconds: 0, tasks: 0, solved: 0 });
    }
    const byKey = new Map(days.map(d => [d.key, d]));
    for (const e of list || []) {
      const day = byKey.get(keyOf(new Date(e.at)));
      if (!day) continue;
      if (e.kind === 'session') day.seconds += e.seconds || 0;
      else if (e.kind === 'task') day.tasks++;
      else if (e.kind === 'solved') day.solved++;
    }
    return days.map(d => ({ ...d, minutes: Math.round(d.seconds / 60) }));
  }

  // Open tasks due from today to six days on, and how many are late.
  function dueOf(list, now = new Date()) {
    const days = [];
    for (let i = 0; i < 7; i++) { const date = shift(now, i); days.push({ key: keyOf(date), date, count: 0 }); }
    const byKey = new Map(days.map(d => [d.key, d]));
    let overdue = 0;
    for (const x of list || []) {
      if (x.done || !x.deadline) continue;
      if (byKey.has(x.deadline)) byKey.get(x.deadline).count++;
      else if (x.deadline < days[0].key) overdue++;
    }
    return { days, overdue };
  }

  function amounts(minutes, done) {
    return [t('week.min', { n: minutes }), done === 1 ? t('week.taskOne') : t('week.tasks', { n: done })].map(x => x.replace(/ /g, '\u00a0')).join(', ');
  }

  // Bars are focus minutes, one scale. Finished tasks are a number under the
  // day, not a second set of bars. Pointing at a day reads it out above.
  function drawWeek() {
    const box = $('homeWeek');
    const days = weekOf(events);
    const most = Math.max(...days.map(d => d.minutes), 1);
    const say = $('homeWeekSay');
    const total = t('week.total', { what: amounts(days.reduce((a, d) => a + d.minutes, 0), days.reduce((a, d) => a + d.tasks, 0)) });
    say.textContent = total;
    const list = $('homeWeekBars');
    list.textContent = '';
    days.forEach((d, i) => {
      const name = d.date.toLocaleDateString(lang(), { weekday: 'long' });
      const line = `${name}: ${amounts(d.minutes, d.tasks)}`;
      const li = el('li', 'week-day' + (i === 6 ? ' is-today' : ''));
      const track = el('span', 'week-track');
      const bar = el('span', 'week-bar' + (d.minutes ? '' : ' is-empty'));
      if (d.minutes) bar.style.height = Math.max(6, Math.round(d.minutes / most * 100)) + '%';
      track.append(bar);
      const tick = el('span', 'week-tasks', d.tasks ? '✓' + d.tasks : '');
      const label = el('span', 'week-name', d.date.toLocaleDateString(lang(), { weekday: 'short' }));
      [track, tick, label].forEach(n => n.setAttribute('aria-hidden', 'true'));
      li.append(track, tick, label, el('span', 'visually-hidden', line));
      li.addEventListener('pointerenter', () => { say.textContent = line; });
      li.addEventListener('pointerleave', () => { say.textContent = total; });
      list.append(li);
    });
    box.classList.remove('hidden');
  }

  function drawDays() {
    const { days, overdue } = dueOf(tasks);
    const list = $('homeDaysList');
    list.textContent = '';
    days.forEach((d, i) => {
      const li = el('li');
      // only a day with something due is something to press
      const cell = el(d.count ? 'button' : 'span', 'day-cell' + (i === 0 ? ' is-today' : '') + (d.count ? ' has-due' : ''));
      const full = d.date.toLocaleDateString(lang(), { weekday: 'long', day: 'numeric', month: 'long' });
      if (d.count) {
        cell.type = 'button';
        cell.setAttribute('aria-label', `${full}: ${d.count === 1 ? t('days.one') : t('days.many', { n: d.count })}`);
        cell.addEventListener('click', () => { if (window.Checklist) Checklist.showDay(d.key); });
      }
      cell.append(
        el('span', 'day-name', d.date.toLocaleDateString(lang(), { weekday: 'short' })),
        el('strong', 'day-num', String(d.date.getDate())),
        el('span', 'day-due', d.count ? String(d.count) : ''),
      );
      li.append(cell);
      list.append(li);
    });
    const n = days.reduce((a, d) => a + d.count, 0);
    $('homeDaysSay').textContent = n ? t('days.press') : t('days.none');
    const late = $('homeOverdue');
    late.textContent = overdue === 1 ? t('days.lateOne') : t('days.late', { n: overdue });
    late.classList.toggle('hidden', !overdue);
    $('homeDays').classList.remove('hidden');
  }

  // Three small goals a day, the same for everyone and easy to reach. A goal
  // not met is simply not ticked: nothing is lost and nobody is told off.
  const GOALS = [
    { id: 'task', view: 'checklist', target: 1, of: d => d.tasks },
    { id: 'focus', view: 'focus', target: 15, of: d => d.minutes },
    { id: 'solve', view: 'tutor', target: 1, of: d => d.solved, ai: true },
  ];
  function goalsOf(list, now = new Date()) {
    const today = weekOf(list, now)[6];
    return GOALS.map(g => ({ id: g.id, view: g.view, ai: !!g.ai, target: g.target, have: Math.min(g.of(today), g.target), done: g.of(today) >= g.target }));
  }
  function drawGoals() {
    // under 14 and waiting for a parent: no goal that needs ClimbAI
    const goals = goalsOf(events).filter(g => !(g.ai && document.documentElement.classList.contains('ai-waiting')));
    const done = goals.filter(g => g.done).length;
    $('homeGoalsCount').textContent = done === goals.length ? t('goals.all') : t('goals.count', { n: done, of: goals.length });
    const list = $('homeGoalsList');
    list.textContent = '';
    for (const g of goals) {
      const li = el('li');
      const btn = el('button', 'goal' + (g.done ? ' is-done' : ''));
      btn.type = 'button';
      const ring = el('span', 'goal-ring', g.done ? '✓' : '');
      ring.style.setProperty('--part', g.have / g.target);
      ring.setAttribute('aria-hidden', 'true');
      btn.append(ring, el('span', 'goal-name', t('goals.' + g.id)), el('span', 'goal-have', `${g.have}/${g.target}`));
      btn.addEventListener('click', () => { if (window.Nav) Nav.activate(g.view); });
      li.append(btn);
      list.append(li);
    }
    $('homeGoals').classList.remove('hidden');
  }

  const STEPS = [['steps.task', 'checklist'], ['steps.photo', 'tutor'], ['steps.focus', 'focus']];
  function drawSteps() {
    const list = $('homeStepsList');
    list.textContent = '';
    STEPS.forEach(([key, view], i) => {
      const done = i === 0 && tasks.length > 0;
      const li = el('li');
      const btn = el('button', 'step' + (done ? ' is-done' : ''));
      btn.type = 'button';
      const num = el('span', 'step-num', done ? '✓' : String(i + 1));
      num.setAttribute('aria-hidden', 'true');
      const words = el('span', '', t(key));
      if (done) words.append(el('span', 'visually-hidden', ` (${t('steps.done')})`));
      btn.append(num, words);
      btn.addEventListener('click', () => { if (window.Nav) Nav.activate(view); });
      li.append(btn);
      list.append(li);
    });
    $('homeSteps').classList.remove('hidden');
  }

  function draw() {
    if (!$('homeWeek')) return;
    ['homeGoals', 'homeWeek', 'homeDays', 'homeSteps', 'homeAsk'].forEach(id => $(id).classList.add('hidden'));
    if (!window.Auth || !Auth.isLoggedIn()) return;
    if (events && events.length) { drawGoals(); drawWeek(); }
    if (events && !events.length && tasks) drawSteps();
    if (tasks && (tasks.length || (events && events.length))) drawDays();
    if (tasks && !tasks.some(x => !x.done)) $('homeAsk').classList.remove('hidden');
  }

  function update(next) {
    if ('events' in next) events = next.events;
    if ('tasks' in next) tasks = next.tasks;
    draw();
  }

  function bird() {
    if (document.documentElement.classList.contains('is-guest') && $('entryGate').classList.contains('hidden')
        && window.Welcome) { Welcome.play($('homeBird')); Welcome.play($('tutorBird')); }
  }

  function init() {
    const cards = document.querySelector('#tutorMore .ask-cards');
    if (cards && $('homeAsk')) $('homeAsk').append(cards.cloneNode(true));
    document.querySelectorAll('[data-ask]').forEach(btn => btn.addEventListener('click', () => {
      if (window.Chat) Chat.ask(t(btn.dataset.ask));
    }));
    // another account's numbers must not be on screen for a moment
    window.addEventListener('climby:auth-changed', () => { update({ events: null, tasks: null }); setTimeout(bird, 0); });
    window.addEventListener('climby:entry-gate-closed', bird);
    setTimeout(bird, 0);
  }

  document.addEventListener('DOMContentLoaded', init);
  return { update, weekOf, dueOf, goalsOf };
})();

window.Home = Home;
