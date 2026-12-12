// What the app reports when it breaks (errors.js, GAP-03).
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { load } = require('./load');

function fresh(url) {
  const sent = [];
  const win = load('errors.js', {
    CLIMBY_BACKEND: 'http://test',
    fetch: async (url, opts) => { sent.push({ url, opts, body: JSON.parse(opts.body) }); return {}; },
  }, url);
  return { win, sent };
}

test('only the file name of a script, never its address or query', () => {
  const { win } = fresh();
  assert.equal(win.ClientErrors.fileOf('https://x.example/frontend/chat.js?v=3#a'), 'chat.js');
  assert.equal(win.ClientErrors.fileOf('app://climby/frontend/nav.js'), 'nav.js');
  assert.equal(win.ClientErrors.fileOf(''), '');
});

test('a report carries no account and no page address', async () => {
  const { win, sent } = fresh('http://localhost/index.html?c=SECRET123#week');
  await win.ClientErrors.report('error', 'TypeError: x is undefined', 'https://h/frontend/family.js?v=1', 12, 3);
  assert.equal(sent.length, 1);
  const { url, opts, body } = sent[0];
  assert.equal(url, 'http://test/client-errors');
  assert.equal(opts.credentials, 'omit');
  assert.equal(opts.headers.Authorization, undefined);
  assert.deepEqual(Object.keys(body).sort(), ['app_version', 'column', 'file', 'kind', 'line', 'message', 'platform', 'view']);
  assert.equal(body.file, 'family.js');
  assert.equal(body.view, 'week');
  assert.ok(!JSON.stringify(body).includes('SECRET123'));
});

test('the same error once, and at most five per page', async () => {
  const { win, sent } = fresh();
  for (let i = 0; i < 3; i++) await win.ClientErrors.report('error', 'same', 'a.js', 1, 1);
  assert.equal(sent.length, 1);
  for (let i = 0; i < 10; i++) await win.ClientErrors.report('error', 'e' + i, 'a.js', 1, 1);
  assert.equal(sent.length, 5);
});

test('a long message is cut to 300 characters', async () => {
  const { win, sent } = fresh();
  await win.ClientErrors.report('error', 'x'.repeat(1000), 'a.js', 1, 1);
  assert.equal(sent[0].body.message.length, 300);
});
