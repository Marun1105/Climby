// What the client sends as conversation history (net.js).
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { load } = require('./load');

const win = load('net.js', { CLIMBY_BACKEND: 'http://test' });
const { trimHistory } = win.get('Net');

test('at most the last 12 turns, each at most 4000 characters (server.py AskRequest)', () => {
  const turns = Array.from({ length: 20 }, (_, i) => ({ role: i % 2 ? 'assistant' : 'user', text: 'x'.repeat(5000) + i }));
  const out = trimHistory(turns);
  assert.equal(out.length, 12);
  assert.ok(out.every(t => t.text.length === 4000));
  assert.equal(out[0].role, turns[8].role, 'the oldest turns go, the newest stay');
});

test('empty turns and extra fields are dropped', () => {
  const out = trimHistory([{ role: 'user', text: '' }, { role: 'assistant', text: 'ok', html: '<b>ok</b>' }, null && {}]
    .filter(Boolean));
  assert.deepEqual(JSON.parse(JSON.stringify(out)), [{ role: 'assistant', text: 'ok' }]);
  assert.deepEqual(JSON.parse(JSON.stringify(trimHistory(undefined))), []);
});
