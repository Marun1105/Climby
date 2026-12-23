// The chat between friends (messages.js): how messages are grouped and shown.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { load } = require('./load');

const win = load('messages.js', { t: (k, v) => (v ? `${k} ${JSON.stringify(v)}` : k) });
const { onlyEmoji, paperOf } = win.Messages;
// copied out of the sandbox, whose arrays are not the arrays deepEqual knows
const items = (...args) => JSON.parse(JSON.stringify(win.Messages.items(...args)));
const NOW = new Date(2026, 11, 23, 18, 0);
const at = (day, hour, minute, second = 0) => new Date(2026, 11, day, hour, minute, second).toISOString();
const said = (id, mine, when, extra = {}) => ({ id, mine, text: id, at: when, ...extra });

test('each day gets one line, and today and yesterday are named', () => {
  const out = items([said('a', true, at(20, 9, 0)), said('b', true, at(22, 9, 0)), said('c', true, at(23, 9, 0)), said('d', false, at(23, 9, 1))], [], NOW);
  const days = out.filter(m => m.day).map(m => m.day);
  assert.equal(days.length, 3);
  assert.match(days[0], /20/);
  assert.equal(days[1], 'msg.yesterday');
  assert.equal(days[2], 'msg.today');
});

test('one person writing within five minutes is one group', () => {
  const out = items([
    said('a', true, at(23, 9, 0)), said('b', true, at(23, 9, 4)),
    said('c', true, at(23, 9, 9, 1)),        // five minutes and a second later
    said('d', false, at(23, 9, 9, 30)),      // somebody else
  ], [], NOW).filter(m => !m.day);
  assert.deepEqual(out.map(m => [m.first, m.last]), [[true, false], [false, true], [true, true], [true, true]]);
});

test('midnight ends a group', () => {
  const out = items([said('a', true, at(22, 23, 59)), said('b', true, at(23, 0, 1))], [], NOW).filter(m => !m.day);
  assert.deepEqual(out.map(m => [m.first, m.last]), [[true, true], [true, true]]);
});

test('a message is shown once when its delivery is heard of twice', () => {
  const unsent = [
    { client_id: 'one', text: 'one', date: new Date(2026, 11, 23, 9, 0), state: 'sending' },
    { client_id: 'two', text: 'two', date: new Date(2026, 11, 23, 9, 1), state: 'held', reason: 'personal' },
  ];
  const out = items([said('x', true, at(23, 9, 0), { client_id: 'one' })], unsent, NOW).filter(m => !m.day);
  assert.deepEqual(out.map(m => [m.key, m.state]), [['one', 'sent'], ['two', 'held']]);
});

test('only emoji are shown large', () => {
  for (const text of ['\u{1F44D}', '\u{1F602}\u{1F602}', '\u{1F44D}\u{1F3FD} \u2764\uFE0F', '\u{1F1E7}\u{1F1EC}']) assert.ok(onlyEmoji(text), text);
  for (const text of ['ok \u{1F44D}', '8', '12', 'да', '\u{1F602}'.repeat(13)]) assert.ok(!onlyEmoji(text), text);
});

test('a friend keeps the same colour of paper', () => {
  assert.equal(paperOf('niki_07'), paperOf('niki_07'));
  const used = new Set(['niki_07', 'alex.k', 'mira', 'eli.v', 'viktor', 'sofia.p', 'dari', 'kid'].map(paperOf));
  assert.ok(used.size >= 4, [...used].join());
});
