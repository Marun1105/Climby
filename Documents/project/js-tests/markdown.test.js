// The AI's Markdown as safe HTML, maths kept intact (markdown.js, SEC-02).
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { load } = require('./load');

const win = load(['vendor/marked.min.js', 'vendor/purify.min.js', 'markdown.js']);
const md = text => win.Md.toHtml(text);
const parse = html => { const t = win.document.createElement('template'); t.innerHTML = html; return t.content; };
const attributes = frag => [...frag.querySelectorAll('*')].flatMap(el => [...el.attributes].map(a => a.name));

test('a formula cannot close an attribute and add a handler (SEC-02)', () => {
  const frag = parse(md('<img src="$x"onerror="alert(1)$"> and $a<b$'));
  assert.ok(!attributes(frag).some(n => n.startsWith('on')), 'no on* attribute survives');
  const img = frag.querySelector('img');
  if (img) assert.ok(!img.getAttribute('src') || !img.getAttribute('src').includes('$'));
});

test('raw HTML from the answer is sanitised', () => {
  const frag = parse(md('Hi <script>alert(1)</script><a href="javascript:alert(1)">x</a>'));
  assert.equal(frag.querySelector('script'), null);
  const a = frag.querySelector('a');
  assert.ok(!a || !/^javascript:/i.test(a.getAttribute('href') || ''));
});

test('Markdown never eats the maths', () => {
  const text = parse(md('Set $\\{1,2\\}$ and $$x = 1 \\\\ y = 2$$ and $50\\%$ of $a*b*c$')).textContent;
  assert.ok(text.includes('$\\{1,2\\}$'), 'braces kept');
  assert.ok(text.includes('x = 1 \\\\ y = 2'), 'the double backslash line break kept');
  assert.ok(text.includes('$50\\%$'), 'the percent sign kept');
  assert.ok(text.includes('$a*b*c$'), 'stars stay stars, not italics');
});

test('money is not taken for a formula', () => {
  const html = md('It costs $5, or **$10** with delivery.');
  assert.match(html, /<strong>\$10<\/strong>/);
});

test('the placeholder cannot be spelt out in advance', () => {
  // Each render uses a fresh random tag; text that looks like an old one is just text.
  const html = md('climbymath0000000000000000x0end');
  assert.match(html, /climbymath0000000000000000x0end/);
});
