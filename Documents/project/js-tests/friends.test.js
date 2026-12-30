// friends.test.js: the face beside a friend's name (crew.js) and the points
// counter in the frame around every page (holds-fx.js).
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { load } = require('./load');

const t = (k, v) => (v ? `${k} ${JSON.stringify(v)}` : k);

const { avatarHtml } = load('crew.js', { t }).Crew.ui;
const tint = username => avatarHtml({ username, name: 'A' }).match(/data-tint="(\w+)"/)[1];

test('a friend without a photo is an initial in the same tint every time', () => {
  assert.match(avatarHtml({ username: 'niki_07', name: ' ники' }), />Н<\/span>$/);
  assert.equal(tint('niki_07'), tint('niki_07'));
  assert.ok(new Set(['niki_07', 'alex.k', 'mira', 'eli.v', 'viktor', 'sofia.p', 'dari', 'kid'].map(tint)).size >= 3);
});

test('a name or a photo from the server cannot bring its own HTML', () => {
  assert.match(avatarHtml({ username: 'x', name: '<b>' }), />&lt;<\/span>$/);
  const html = avatarHtml({ username: 'x', name: 'A', photo: 'javascript:alert(1)' });
  assert.doesNotMatch(html, /javascript|style=/);
});

// What the two counters show for this account, once the server has answered.
async function counters({ total = 0, role = 'student', loggedIn = true }) {
  const win = load('holds-fx.js', {
    t, CLIMBY_BACKEND: '',
    Auth: { isLoggedIn: () => loggedIn, getRole: () => role, getUser: () => ({ id: 'u1' }), getToken: () => 'x' },
    Net: { fetch: async () => ({ ok: true, json: async () => ({ total }) }) },
  });
  const one = '<button class="points hidden" type="button"><b>0</b></button>';
  win.document.body.innerHTML = one + one;
  win.document.dispatchEvent(new win.Event('DOMContentLoaded'));
  await new Promise(resolve => setTimeout(resolve, 20));
  const out = [...win.document.querySelectorAll('.points')].map(el => (el.classList.contains('hidden') ? 'hidden' : el.textContent));
  win.close();
  return out;
}

test('a student sees their points everywhere, from the very first zero', async () => {
  assert.deepEqual(await counters({ total: 0 }), ['0', '0']);
  assert.deepEqual(await counters({ total: 1240 }), ['1,240', '1,240']);
});

test('no points for a guest, a parent or a teacher', async () => {
  for (const who of [{ loggedIn: false }, { role: 'parent' }, { role: 'teacher' }]) {
    assert.deepEqual(await counters({ total: 50, ...who }), ['hidden', 'hidden']);
  }
});

// Friends as signed in, with one friend, and the report form open on them.
async function reporting({ answer = async () => ({ ok: true, json: async () => ({ id: 'r1' }) }) } = {}) {
  const page = require('node:fs').readFileSync(require('node:path').join(__dirname, '..', 'frontend', 'index.html'), 'utf8');
  const sends = [];
  const toasts = [];
  const closed = [];
  let user = { id: 'u1' };
  const friend = { name: 'Alex', username: 'alex.k' };
  const win = load('crew.js', {
    t, CLIMBY_BACKEND: '',
    Auth: { isLoggedIn: () => true, getUser: () => user, getToken: () => 'x' },
    Nav: { currentView: () => 'crew' }, Toast: { show: s => toasts.push(s) },
    ResizeObserver: class { observe() {} disconnect() {} },
    HoldsFx: { sync() {} }, Messages: { follow() {}, about: () => null, isOpen: () => false, openChat() {}, close() {}, closeWith: u => closed.push(u) },
    Net: { fetch: async (url, o) => {
      if (url !== '/crew/report') return { ok: true, json: async () => ({ me: friend, friends: [friend], incoming: [], outgoing: [] }) };
      sends.push(JSON.parse(o.body));
      return answer();
    } },
  });
  win.document.body.innerHTML = page.match(/<main id="view-crew"[\s\S]*?<\/main>/)[0].replace('view hidden', 'view');
  win.document.dispatchEvent(new win.Event('DOMContentLoaded'));
  const Crew = win.get('Crew');
  const $ = s => win.document.querySelector(s);
  const tick = () => new Promise(resolve => setTimeout(resolve, 20));
  await Crew.load();
  await tick();
  const start = () => Crew.ui.reportPerson(friend, 'messages');
  start();
  return { $, sends, toasts, closed, tick, start, open: () => $('#crewCardWrap').classList.contains('is-open'),
    write: text => { $('#crewReportNote').value = text; $('#crewReportNote').dispatchEvent(new win.Event('input')); },
    send: async () => { $('#crewReport form').dispatchEvent(new win.Event('submit', { cancelable: true })); await tick(); },
    signIn: id => { user = { id }; win.dispatchEvent(new win.Event('climby:auth-changed')); } };
}

test('reporting a person files nothing before Send, and then all of it at once', async () => {
  const p = await reporting();
  p.$('[data-reason="threats"]').click();
  p.write('he will wait for me');
  p.$('.crew-card-close').click();
  assert.deepEqual([p.sends.length, p.closed.length], [0, 0]);
  p.start();
  assert.equal(p.$('#crewReportNote').value, 'he will wait for me', 'closed by accident: the words are still there');
  p.$('[data-report-block]').click();
  await p.send();
  const { username, reason, note, block, screen } = p.sends[0];
  assert.deepEqual([username, reason, note, block, screen], ['alex.k', 'threats', 'he will wait for me', false, 'messages']);
  assert.deepEqual(p.closed, [], 'not blocked: the chat stays');
  assert.match(p.$('#crewCardTitle').textContent, /reportThanks/);
  p.start();
  assert.ok(p.$('[data-reason]') && !p.$('#crewReportNote'), 'the next report starts empty');
  p.$('[data-reason="mean"]').click();
  await p.send();
  assert.deepEqual([p.sends[1].block, p.closed], [true, ['alex.k']], 'blocked: the chat closes');
});

test('a reason is enough, and a report that fails keeps the words', async () => {
  const p = await reporting({ answer: async () => ({ ok: false, status: 500, json: async () => ({}) }) });
  p.$('[data-reason="mean"]').click();
  await p.send();
  assert.equal(p.sends[0].note, null);
  p.write('kept');
  await p.send();
  assert.equal(p.$('#crewReportNote').value, 'kept');
  assert.equal(p.$('[role="alert"]').textContent, 'crew.error');
  assert.ok(!p.$('[type="submit"]').disabled);
  const late = p.send(); p.$('.crew-card-close').click(); await late;
  assert.deepEqual([p.toasts, p.closed], [['crew.reportNotSent'], []]);
});

test('what one student wrote about someone is gone for the next one', async () => {
  const p = await reporting();
  p.$('[data-reason="mean"]').click();
  p.write('private');
  p.signIn('u2');
  assert.ok(!p.open());
  p.start();
  assert.ok(p.$('[data-reason]') && !p.$('#crewReportNote'));
});
