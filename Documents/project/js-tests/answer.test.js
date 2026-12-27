// An answer shown while it is written (answer.js, net.js readEvents).
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { load } = require('./load');

const enc = new TextEncoder();
const line = e => `data: ${JSON.stringify(e)}\n\n`;
const wait = ms => new Promise(r => setTimeout(r, ms));

// A page whose server answers /ask with these pieces, cut wherever the test
// likes. A piece can be a function: it is waited for before the next one.
function page(pieces, { end = 'close' } = {}) {
  const sent = [];
  const win = load(['net.js', 'answer.js'], {
    CLIMBY_BACKEND: 'http://test', TextDecoder, t: k => k,
    I18n: { get: () => 'en' },
    AIActivity: { seconds: () => 4, say: (el, stage) => sent.push(stage) },
    fetch: async (url, { signal, body }) => {
      sent.push(JSON.parse(body));
      const stream = new ReadableStream({
        async start(c) {
          signal.addEventListener('abort', () => { try { c.error(new DOMException('x', 'AbortError')); } catch { /* over */ } });
          for (const p of pieces) {
            if (signal.aborted) return;
            if (typeof p === 'function') await p(); else c.enqueue(enc.encode(p));
          }
          if (end === 'close') c.close();
          if (end === 'break') c.error(new TypeError('network'));
        },
      });
      return { ok: true, status: 200, body: stream, headers: new Map([['content-type', 'text/event-stream; charset=utf-8']]) };
    },
  });
  const target = win.document.createElement('div');
  target.className = 'chat-thinking';
  target.innerHTML = '<div class="ai-activity"></div>';
  win.document.body.append(target);
  const seen = [];
  const show = (text, el) => { el.textContent = text; seen.push(text); };
  return { win, target, seen, sent, show, ask: signal => win.Answer.ask({ question: 'q' }, target, show, { signal }) };
}

test('the words appear, and what comes back is the server\'s finished answer', async () => {
  const all = line({ type: 'status', stage: 'check' }) + line({ type: 'text', text: 'Намери ' })
    + line({ type: 'text', text: 'общ знаменател.' });
  const bytes = enc.encode(all);
  const p = page([]);
  // cut inside a Cyrillic letter and inside an event
  const pieces = [bytes.slice(0, 51), bytes.slice(51, 90), bytes.slice(90)];
  p.win.fetch = async () => ({
    ok: true, status: 200, headers: new Map([['content-type', 'text/event-stream']]),
    body: new ReadableStream({ async start(c) {
      for (const b of pieces) c.enqueue(b);
      await wait(120);
      assert.equal(p.target.querySelector('.ai-live').textContent, 'Намери общ знаменател.');
      assert.equal(p.target.className, 'is-writing');
      assert.equal(p.target.getAttribute('aria-busy'), 'true');
      c.enqueue(enc.encode(line({ type: 'done', answer: 'Готово.', sources: [] })));
      c.close();
    } }),
  });
  const out = await p.ask();
  assert.equal(out.data.answer, 'Готово.');
  assert.equal(out.cut, undefined);
  assert.equal(out.took, 4);
  assert.deepEqual(p.sent, ['check']);
  assert.equal(p.target.querySelector('.ai-live'), null, 'the caller draws the final version');
  assert.equal(p.target.hasAttribute('aria-busy'), false);
});

test('words that were not the answer are taken back, and the wait returns', async () => {
  const p = page([line({ type: 'text', text: 'Let me look that up.' }), () => wait(120), line({ type: 'reset' }),
    () => wait(20), () => { assert.equal(p.target.className, 'chat-thinking'); assert.equal(p.target.querySelector('.ai-live'), null); },
    line({ type: 'done', answer: 'A.' })]);
  assert.equal((await p.ask()).data.answer, 'A.');
  assert.ok(p.target.querySelector('.ai-activity'));
});

test('Stop keeps what is written', async () => {
  const stop = new AbortController();
  const p = page([line({ type: 'text', text: 'First, multiply by $x' }), () => wait(120), () => stop.abort(), () => wait(20)], { end: 'hang' });
  const out = await p.ask(stop.signal);
  assert.equal(out.data.answer, 'First, multiply by', 'without half a formula');
  assert.equal(out.cut.why, '');
});

test('Stop before the first word is as if nothing was asked', async () => {
  const stop = new AbortController();
  const p = page([line({ type: 'status', stage: 'think' }), () => stop.abort(), () => wait(20)], { end: 'hang' });
  await assert.rejects(p.ask(stop.signal), { name: 'AbortError' });
});

test('a connection that breaks keeps what is written and says so', async () => {
  const p = page([line({ type: 'help' }), line({ type: 'text', text: 'Call 116 111.' }), () => wait(20)], { end: 'break' });
  const out = await p.ask();
  assert.equal(out.data.answer, 'Call 116 111.');
  assert.equal(out.data.help, true, 'the helpline must not be lost with the connection');
  assert.equal(out.cut.why, 'scanner.errOffline');
});

test('the helpline is there before the reply is, without the joke of the waiting line', async () => {
  const p = page([line({ type: 'help' }), () => wait(20), () => {
    assert.ok(p.target.querySelector('.msg-help'));
    assert.equal(p.target.querySelector('.thinking-quip'), null);
  }, line({ type: 'done', answer: 'A.', help: true })]);
  p.target.insertAdjacentHTML('beforeend', '<span class="thinking-quip">The pencil is warming up.</span>');
  assert.equal((await p.ask()).data.help, true);
});

test('the helpline outlives a connection that breaks before the first word', async () => {
  const broken = await page([line({ type: 'help' }), () => wait(20)], { end: 'break' }).ask();
  assert.equal(broken.data.help, true);
  assert.equal(broken.data.detail, 'scanner.errOffline');
  const refused = await page([line({ type: 'help' }), line({ type: 'error', detail: 'Call 116 111.' })]).ask();
  assert.deepEqual([refused.data.help, refused.data.detail], [true, 'Call 116 111.']);
  const stop = new AbortController();
  const stopped = await page([line({ type: 'help' }), () => wait(20), () => stop.abort(), () => wait(20)], { end: 'hang' }).ask(stop.signal);
  assert.equal(stopped.data.help, true);
});

test('an answer about being in trouble is never read out by itself', () => {
  const { win, target } = page([]);
  const said = [];
  win.Speak = { attach: (el, o) => said.push(o.silent) };
  win.Answer.finish(target, { help: true });
  win.Answer.finish(target, {});
  assert.deepEqual(said, [true, false]);
});

test('a failure with nothing written is an ordinary error', async () => {
  const p = page([line({ type: 'text', text: 'x' }), line({ type: 'reset' }), line({ type: 'error', detail: 'Try again.' })]);
  const out = await p.ask();
  assert.equal(out.data.detail, 'Try again.');
  assert.equal(out.data.answer, undefined);
});

test('silence ends the wait', async () => {
  const p = page([line({ type: 'status', stage: 'think' })], { end: 'hang' });
  const res = await p.win.get('Net').fetch('http://test/ask', { method: 'POST', body: '{}' });
  await assert.rejects(p.win.get('Net').readEvents(res, () => {}, 50), { name: 'AbortError' });
});

test('half an answer never shows raw LaTeX, loose stars or a false heading', () => {
  const { settled } = page([]).win.Answer;
  const cases = [
    ['So $x = 2$ and $\\frac{1}{', 'So $x = 2$ and '],
    ['Then:\n$$\n\\frac{1}{2}', 'Then:\n'],
    ['Then:\n$$x$$ and', 'Then:\n$$x$$ and'],
    ['**Step 1', '**Step 1**'],
    ['**Step 1 ', '**Step 1**'],
    ['**Step 1*', '**Step 1**'],
    ['Do this. **', 'Do this. '],
    ['**Step 1** then **do', '**Step 1** then **do**'],
    ['A sentence.\n-', 'A sentence.'],
    ['A sentence.\n2', 'A sentence.'],
    ['A sentence.\n2. ', 'A sentence.'],
    ['A sentence.\n- one', 'A sentence.\n- one'],
    ['It costs 5$ today', 'It costs 5$ today'],
    ['Plain words', 'Plain words'],
  ];
  for (const [half, shown] of cases) assert.equal(settled(half), shown, half);
});

test('sources are links in a new tab, with the title as plain text', () => {
  const { win, target } = page([]);
  win.Answer.finish(target, { sources: [
    { title: '<img src=x onerror=alert(1)>', url: 'https://www.example.org/a' }, { title: 'bad', url: 'javascript:alert(1)' }] });
  const links = target.querySelectorAll('.ai-sources a');
  assert.equal(links.length, 1);
  assert.equal(target.querySelector('img'), null);
  assert.equal(links[0].target, '_blank');
  assert.equal(links[0].rel, 'noopener noreferrer');
  assert.equal(target.querySelector('.ai-sources li span').textContent, 'example.org');
});
