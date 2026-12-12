// The one streak (GAP-07): Home and Focus mode both count with Mirror.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { load } = require('./load');

// A moment at noon, n days before today, as the server's ISO string.
function daysAgo(n, win) {
  const d = new win.Date();
  d.setHours(12, 0, 0, 0);
  d.setDate(d.getDate() - n);
  return d.toISOString();
}

function mirror(prefs = {}) {
  const win = load('mirror.js', {
    Prefs: { get: k => (k in prefs ? prefs[k] : { rest: 'none', streak: 'on' }[k]) },
  });
  const on = days => win.Mirror.streakFromEvents(days.map(n => ({ at: daysAgo(n, win), kind: 'session' })));
  return { win, on };
}

test('days in a row, ending today or yesterday', () => {
  const { on } = mirror();
  assert.equal(on([0, 1, 2]).streak, 3);
  assert.equal(on([1, 2, 3]).streak, 3, 'today may still be empty');
  assert.equal(on([2, 3]).streak, 0, 'two empty days end it');
  assert.equal(on([]).streak, 0);
});

test('one missed day is forgiven per run, the second is not', () => {
  const { on } = mirror();
  assert.equal(on([0, 2, 3]).streak, 3);
  assert.equal(on([0, 2, 4]).streak, 2);
});

test('several things on one day are one day', () => {
  const { on } = mirror();
  assert.equal(on([0, 0, 0, 1]).streak, 2);
});

test('every kind of effort counts, not only focus sessions', () => {
  const { win } = mirror();
  const events = [
    { at: daysAgo(0, win), kind: 'question' },
    { at: daysAgo(1, win), kind: 'task' },
    { at: daysAgo(2, win), kind: 'session' },
  ];
  assert.equal(win.Mirror.streakFromEvents(events).streak, 3);
});

test('a planned rest day never breaks a run and says so', () => {
  // Find out what today is, then pick the case that exercises a weekend.
  const { win, on } = mirror({ rest: 'weekend' });
  const today = new win.Date().getDay();
  const weekend = today === 0 || today === 6;
  const r = on([1, 2, 3, 4, 5, 6, 7, 8, 9, 10].filter(n => {
    const d = new win.Date(); d.setDate(d.getDate() - n);
    return d.getDay() !== 0 && d.getDay() !== 6;     // weekdays only
  }));
  assert.ok(r.streak >= 5, 'weekdays only, weekends off: the run stands');
  assert.equal(r.restToday, weekend, 'on a rest day with nothing done yet, the run is resting');
});

test('Focus mode asks Mirror instead of counting on its own', () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const focus = fs.readFileSync(path.join(__dirname, '..', 'frontend', 'focus.js'), 'utf8');
  assert.match(focus, /Mirror\.streakFromEvents\(events\)/);
  assert.doesNotMatch(focus, /function computeStreak/);
});
