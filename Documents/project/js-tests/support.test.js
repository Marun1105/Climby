// support.test.js: the report window (support.js). Whose words are in the box,
// and what happens to them when a send is slow or fails.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { load, FRONTEND } = require('./load');

const PAGE = fs.readFileSync(path.join(FRONTEND, 'index.html'), 'utf8');
const settle = () => new Promise(resolve => setTimeout(resolve, 5));

// The real page's markup and the real script. Each send waits in `sends` until
// the test answers it.
function open(user = { id: 1 }) {
  const sends = [], toasts = [];
  let me = user;
  const win = load([], {
    t: k => k, CLIMBY_BACKEND: '',
    Auth: { isLoggedIn: () => !!me, getUser: () => me, getToken: () => 'x' },
    Net: { fetch: (url, opts) => new Promise((resolve, reject) => sends.push({ body: JSON.parse(opts.body), resolve, reject })) },
    Toast: { show: m => toasts.push(m) },
    AccountUI: { open() {} },
  });
  win.document.body.innerHTML = new win.DOMParser().parseFromString(PAGE, 'text/html').body.innerHTML;
  win.eval(fs.readFileSync(path.join(FRONTEND, 'support.js'), 'utf8'));
  win.document.dispatchEvent(new win.Event('DOMContentLoaded'));
  const $ = id => win.document.getElementById(id);
  const signal = (next, detail) => { me = next; win.dispatchEvent(new win.CustomEvent('climby:auth-changed', { detail })); };
  return {
    win, $, sends, toasts,
    shown: id => !$(id).classList.contains('hidden'),
    start: () => $('reportOpen').click(),
    pick: (name, value) => { win.document.querySelector(`[name="${name}"][value="${value}"]`).checked = true; },
    picked: name => { const r = win.document.querySelector(`[name="${name}"]:checked`); return r ? r.value : ''; },
    write: text => { $('reportNote').value = text; win.document.querySelector('[name="kind"][value="broken"]').checked = true; },
    send: async () => { $('reportForm').dispatchEvent(new win.Event('submit', { cancelable: true })); await settle(); },
    ok: async s => { s.resolve({ ok: true, status: 201, json: async () => ({ id: 1 }) }); await settle(); },
    fail: async (s, err) => { s.reject(err); await settle(); },
    signIn: u => signal(u, { loggedIn: true, user: u }),
    signOut: () => signal(null, { loggedIn: false, showGate: true }),
    expire: () => signal(null, { loggedIn: false, showGate: false }),
    press: (key, on = win.document.body) => on.dispatchEvent(new win.KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })),
  };
}

test('unsent words are gone once somebody signs out, and for the next one', () => {
  const p = open();
  p.start(); p.write('about someone'); p.$('reportClose').click();
  p.start();
  assert.equal(p.$('reportNote').value, 'about someone', 'the same person finds them again');
  p.signOut();
  assert.equal(p.$('reportNote').value, '');
  assert.ok(!p.shown('reportPanel'));
});

test('a session that runs out does not interrupt, but a guest never sees the words', () => {
  const p = open();
  p.start(); p.write('mine'); p.expire();
  assert.ok(p.shown('reportPanel'));
  assert.equal(p.$('reportNote').value, 'mine');
  p.$('reportClose').click(); p.start();
  assert.equal(p.$('reportNote').value, '');
  const q = open();
  q.start(); q.write('mine'); q.$('reportClose').click(); q.expire();
  assert.equal(q.$('reportNote').value, '', 'closed: they go at once');
});

test('a slow send that finishes does not touch the next report', async () => {
  const p = open();
  p.start(); p.write('first'); await p.send();
  assert.ok(p.$('reportFields').disabled, 'words added now would not be in it');
  p.$('reportClose').click(); p.start();
  assert.equal(p.$('reportNote').value, '');
  p.write('second');
  await p.ok(p.sends[0]);
  assert.equal(p.$('reportNote').value, 'second');
  assert.ok(p.shown('reportForm') && !p.shown('reportDone'));
  await p.send();
  assert.deepEqual(p.sends.map(s => s.body.note), ['first', 'second']);
  await p.ok(p.sends[1]);
  assert.ok(p.shown('reportDone'));
  assert.equal(p.$('reportNote').value, '');
  assert.ok(!p.$('reportSend').disabled && !p.$('reportFields').disabled);
});

test('a send that fails in the background says so and keeps every word', async () => {
  const p = open();
  p.start(); p.write('first'); await p.send(); p.$('reportClose').click();
  await p.fail(p.sends[0], new TypeError('Failed to fetch'));
  assert.deepEqual(p.toasts, ['help.reportNotSent']);
  p.start();
  assert.equal(p.$('reportNote').value, 'first');
  // and when the next one is already being written, or on its way
  await p.send(); p.$('reportClose').click(); p.start(); p.write('second'); await p.send();
  await p.fail(p.sends[1], new TypeError('Failed to fetch'));
  await p.ok(p.sends[2]);
  assert.match(p.$('reportNote').value, /^first/);
});

test('a send that fails after someone else signed in shows them nothing', async () => {
  const p = open();
  p.start(); p.write('secret'); await p.send(); p.$('reportClose').click();
  p.signOut(); p.signIn({ id: 2 }); p.start();
  await p.fail(p.sends[0], new TypeError('Failed to fetch'));
  assert.equal(p.$('reportNote').value, '');
  assert.deepEqual(p.toasts, []);
  assert.ok(!p.$('reportSend').disabled);
});

test('the browser’s own error text is never shown, ours is', async () => {
  const p = open();
  p.start(); p.write('x'); await p.send();
  await p.fail(p.sends[0], new TypeError('Failed to fetch'));
  assert.equal(p.$('reportError').textContent, 'help.reportFailed');
  assert.equal(p.$('reportNote').value, 'x');
  await p.send();
  await p.fail(p.sends[1], new p.win.DOMException('signal is aborted without reason', 'AbortError'));
  assert.equal(p.$('reportError').textContent, 'help.reportFailed');
  await p.send();
  await p.fail(p.sends[2], new p.win.Error('No internet connection.'));
  assert.equal(p.$('reportError').textContent, 'No internet connection.');
  await p.send();
  p.sends[3].resolve({ ok: false, status: 429, json: async () => ({ detail: 'Too many reports.' }) });
  await settle();
  assert.equal(p.$('reportError').textContent, 'Too many reports.');
});

test('Escape closes the window, not what is behind it, wherever the focus is', () => {
  const p = open();
  let behind = 0;
  p.win.document.addEventListener('keydown', e => { if (e.key === 'Escape') behind++; });
  p.start(); p.press('Escape');
  assert.ok(!p.shown('reportPanel'));
  assert.equal(behind, 0);
  p.press('Escape');
  assert.equal(behind, 1, 'closed, it leaves the key alone');
  p.start(); p.press('Tab');
  assert.equal(p.win.document.activeElement.id, 'reportClose', 'Tab comes back inside');
});

test('the kind and what happened are asked for before anything is sent', async () => {
  const p = open();
  p.start(); await p.send();
  assert.equal(p.sends.length, 0);
  assert.ok(p.shown('reportKindError') && p.shown('reportNoteError'));
  assert.equal(p.win.document.activeElement.name, 'kind');
  p.pick('kind', 'slow'); await p.send();
  assert.equal(p.sends.length, 0);
  assert.ok(!p.shown('reportKindError') && p.shown('reportNoteError'));
  assert.equal(p.win.document.activeElement.id, 'reportNote');
  p.$('reportClose').click(); p.start();
  assert.ok(!p.shown('reportNoteError'), 'opening it again does not start with an error');
});

test('every answer is sent, and an unanswered one is left out', async () => {
  const p = open();
  p.start(); p.write('stops'); p.pick('kind', 'wrong_answer'); p.pick('often', 'always');
  p.$('reportWhere').value = 'focus'; p.$('reportExpected').value = 'goes on';
  await p.send();
  const { kind, screen, note, expected, frequency } = p.sends[0].body;
  assert.deepEqual([kind, screen, note, expected, frequency], ['wrong_answer', 'focus', 'stops', 'goes on', 'always']);
  await p.ok(p.sends[0]);
  p.$('reportDoneBtn').click(); p.start();
  assert.deepEqual([p.picked('kind'), p.picked('often'), p.$('reportExpected').value, p.$('reportWhere').value], ['', '', '', 'other']);
  p.write('again'); await p.send();
  assert.ok(!('expected' in p.sends[1].body) && !('frequency' in p.sends[1].body));
});

test('the whole form belongs to its writer, not only the first box', () => {
  const p = open();
  p.start(); p.pick('kind', 'account'); p.pick('often', 'once'); p.$('reportExpected').value = 'private';
  p.signOut(); p.signIn({ id: 2 }); p.start();
  assert.deepEqual([p.picked('kind'), p.picked('often'), p.$('reportExpected').value], ['', '', '']);
});

test('a report that failed comes back whole, next to one being written', async () => {
  const p = open();
  p.start(); p.write('first'); p.pick('often', 'always'); p.$('reportExpected').value = 'one'; p.$('reportWhere').value = 'crew';
  await p.send(); p.$('reportClose').click(); p.start();
  assert.equal(p.picked('often'), '', 'a new report starts empty');
  await p.fail(p.sends[0], new TypeError('Failed to fetch'));
  assert.deepEqual([p.$('reportNote').value, p.$('reportExpected').value, p.picked('often'), p.$('reportWhere').value], ['first', 'one', 'always', 'crew']);
  await p.send(); p.$('reportClose').click(); p.start();
  p.write('second'); p.pick('kind', 'slow'); p.$('reportExpected').value = 'two'; p.$('reportWhere').value = 'focus';
  await p.fail(p.sends[1], new TypeError('Failed to fetch'));
  assert.deepEqual([p.$('reportNote').value, p.$('reportExpected').value, p.picked('kind'), p.$('reportWhere').value], ['first\n\nsecond', 'one\n\ntwo', 'slow', 'focus']);
});

test('Settings opens the same form', () => {
  const p = open();
  let told = 0;
  p.win.addEventListener('climby:report-opened', () => told++);
  p.$('helpReportBtn').click();
  assert.ok(told, 'offers at the bottom of the screen step aside');
  assert.ok(p.shown('reportPanel') && p.shown('reportForm'));
  assert.equal(p.sends.length, 0);
});
