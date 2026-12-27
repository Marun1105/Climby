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

// ---- a sleeping server, and one that is awake and says no

function serve(answers) {
  const asked = [];
  const w = load('net.js', {
    CLIMBY_BACKEND: 'http://test',
    setTimeout: (fn, ms) => setTimeout(fn, ms > 5000 ? ms : 0),   // no waiting between tries
    clearTimeout,
    fetch: async url => {
      asked.push(String(url));
      const [status, type, body] = String(url).endsWith('/ask') ? answers.shift() : [200, 'application/json', {}];
      return { ok: status < 400, status, headers: new Map([['content-type', type]]), json: async () => body };
    },
  });
  return { Net: w.get('Net'), asked: () => asked.filter(u => u.endsWith('/ask')).length };
}

test("Render's own 503 means the server sleeps: wait and send again", async () => {
  const s = serve([[503, 'text/html', null], [200, 'application/json', { answer: 'ok' }]]);
  const res = await s.Net.fetch('http://test/ask', { method: 'POST' });
  assert.equal(res.status, 200);
  assert.equal(s.asked(), 2);
});

test("Climby's own 502 is an answer: it is shown, not asked and paid for twice", async () => {
  const s = serve([[502, 'application/json', { detail: "ClimbAI couldn't answer this time." }]]);
  const res = await s.Net.fetch('http://test/ask', { method: 'POST' });
  assert.equal(res.status, 502);
  assert.equal(s.asked(), 1);
});

test('Stop works while the server is being woken', async () => {
  const stop = new AbortController();
  const w = load('net.js', {
    CLIMBY_BACKEND: 'http://test',
    fetch: async () => ({ ok: false, status: 503, headers: new Map([['content-type', 'text/html']]) }),
  });
  const asked = w.get('Net').fetch('http://test/ask', { method: 'POST', signal: stop.signal });
  const from = Date.now();
  setTimeout(() => stop.abort(), 30);
  await assert.rejects(asked, { name: 'AbortError' });
  assert.ok(Date.now() - from < 1000);
});
