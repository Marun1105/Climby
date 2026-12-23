// Home's cards: which day a moment belongs to, what is due, today's goals.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { load } = require('./load');

const win = load('home.js');
const now = new win.Date(2026, 2, 2, 9, 0);            // a Monday, just after a month's end
const at = (d, h = 12) => new win.Date(2026, d < 10 ? 2 : 1, d, h).toISOString();

test('the week is the last seven local days, today last', () => {
  const week = win.Home.weekOf([
    { at: at(2, 0), kind: 'session', seconds: 600 },
    { at: at(2, 8), kind: 'session', seconds: 900 },
    { at: at(28), kind: 'task' },
    { at: at(23), kind: 'task' },                      // eight days back: not this week
  ], now);
  assert.equal(week.map(d => d.key).join(), '2026-02-24,2026-02-25,2026-02-26,2026-02-27,2026-02-28,2026-03-01,2026-03-02');
  assert.equal(week[6].minutes, 25);
  assert.equal(week[4].tasks, 1);
  assert.equal(week.reduce((a, d) => a + d.tasks, 0), 1);
});

test('due days count open tasks only, and late ones apart', () => {
  const { days, overdue } = win.Home.dueOf([
    { deadline: '2026-03-02' }, { deadline: '2026-03-08' }, { deadline: '2026-03-08' },
    { deadline: '2026-03-09' }, { deadline: '2026-03-01' }, { deadline: '2026-03-03', done: true }, { deadline: null },
  ], now);
  assert.equal(days.map(d => d.count).join(), '1,0,0,0,0,0,2');
  assert.equal(overdue, 1);
});

test('goals look at today alone and stop at the target', () => {
  const goals = win.Home.goalsOf([
    { at: at(2), kind: 'session', seconds: 3000 }, { at: at(1), kind: 'task' },
  ], now);
  assert.equal(goals.map(g => `${g.id}:${g.have}/${g.target}:${g.done}`).join(' '), 'task:0/1:false focus:15/15:true solve:0/1:false');
});
