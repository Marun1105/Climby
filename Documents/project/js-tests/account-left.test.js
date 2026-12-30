// What one student leaves behind when they sign out (auth.js, net.js).
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { load, FRONTEND } = require('./load');

const user = id => ({ id, display_name: id });
function app(id) {
  const win = load([], { CLIMBY_BACKEND: 'http://server', t: k => k });
  if (id) {
    win.localStorage.setItem('climby-token', 'token-' + id);
    win.localStorage.setItem('climby-user', JSON.stringify(user(id)));
  }
  win.document.addEventListener = () => {};      // no page here to start on, only the functions
  win.eval(fs.readFileSync(path.join(FRONTEND, 'auth.js'), 'utf8'));
  win.eval(fs.readFileSync(path.join(FRONTEND, 'net.js'), 'utf8') + ';window.Net = Net;');
  win.left = [];
  win.addEventListener('climby:account-left', () => win.left.push(win.Auth.getToken()));
  return win;
}

test('logging out says so while the session still works', () => {
  const win = app('a');
  try { win.Auth.logout(true); } catch { /* the sign-in screen is not in this page */ }
  assert.deepEqual(win.left, ['token-a']);
  assert.equal(win.Auth.getToken(), null);
});

test('a session that runs out keeps things for the same student, not for another', () => {
  const win = app('a');
  win.Auth.logout(false);
  win.Auth.replaceSession('token-a2', user('a'), true);
  assert.equal(win.left.length, 0);
  win.Auth.logout(false);
  win.Auth.replaceSession('token-b', user('b'), true);
  assert.equal(win.left.length, 1);
});

test('a guest who signs in keeps what they were doing', () => {
  const win = app(null);
  win.Auth.replaceSession('token-a', user('a'), true);
  assert.equal(win.left.length, 0);
});

test('an answer that comes after the account changed is dropped', async () => {
  const win = app('a');
  let answer;
  win.fetch = () => new Promise(r => { answer = () => r({ ok: true, status: 200, headers: { get: () => null }, json: async () => 'a’s photos' }); });
  const signed = { headers: { Authorization: 'Bearer token-a' } };
  const late = win.Net.fetch('http://server/x', signed);
  win.Auth.replaceSession('token-b', user('b'), true);
  answer();
  await assert.rejects(late);
  const own = win.Net.fetch('http://server/x', signed);
  win.Auth.replaceSession('token-b2', user('b'), true);      // a newer token, the same person
  answer();
  assert.equal(await (await own).json(), 'a’s photos');
});
