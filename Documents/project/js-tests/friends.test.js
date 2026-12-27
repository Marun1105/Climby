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
