// markdown.js — the AI's Markdown as safe HTML, with the maths left alone.
//
// marked reads backslashes and stars as Markdown before KaTeX ever sees the
// formula: "\{1,2\}" lost its braces, "\\" (the line break in a system of
// equations) became "\", "50\%" hid the rest of the formula, and two formulas
// with a star in each turned italic. So every $…$ and $$…$$ is lifted out
// first, the rest goes through marked and DOMPurify, and the formulas are put
// back — as text — for KaTeX to render.
//
// They are put back into TEXT NODES only, never into the HTML string (SEC-02).
// The old version swapped a fixed placeholder back into the sanitised string
// with an escape that left quotes alone, so an answer could park a formula
// inside an attribute and close it: <img src="$x"onerror="…$"> came out of
// DOMPurify clean and left it with an onerror. A text node cannot grow an
// attribute, whatever it holds. The placeholder also carries a fresh random
// part per render, so an answer cannot spell it out in advance.
const Md = (() => {
  function nonce() {
    const bytes = new Uint8Array(8);
    crypto.getRandomValues(bytes);
    return Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
  }

  function toHtml(text) {
    if (!(window.marked && window.DOMPurify)) return null;
    const kept = [];
    const tag = 'climbymath' + nonce();
    const hold = m => { kept.push(m); return `${tag}x${kept.length - 1}end`; };
    const lifted = String(text)
      .replace(/\$\$[\s\S]+?\$\$/g, hold)
      // inline: starts and ends on a non-space, stays on one line, and the
      // closing $ is not followed by a digit (pandoc's rule) — so "costs $5,
      // or $10" and "$5, or **$10**" are prices, not one formula
      .replace(/\$(?!\s)(?:\\.|[^$\\\n])+?(?<!\s)\$(?!\d)/g, hold);
    const box = document.createElement('template');
    box.innerHTML = DOMPurify.sanitize(marked.parse(lifted));
    const placeholder = new RegExp(`${tag}x(\\d+)end`, 'g');
    const walker = document.createTreeWalker(box.content, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (node.nodeValue.includes(tag)) {
        node.nodeValue = node.nodeValue.replace(placeholder, (m, i) => (kept[+i] !== undefined ? kept[+i] : m));
      }
    }
    // A formula has no business inside an attribute: such an attribute is
    // dropped rather than left pointing an <img> at a made-up address.
    for (const el of box.content.querySelectorAll('*')) {
      for (const attr of [...el.attributes]) {
        if (attr.value.includes(tag)) el.removeAttribute(attr.name);
      }
    }
    return box.innerHTML;
  }

  return { toHtml };
})();

window.Md = Md;
