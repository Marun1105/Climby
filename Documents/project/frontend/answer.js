// answer.js — a ClimbAI answer, from the question sent to the last word on the
// screen. The chat (chat.js) and the photo screen (tutor.js) both use it, so an
// answer is written, stopped and signed the same way in both.
//
// The words appear while ClimbAI writes them (server: answer_stream.py). What
// is drawn on the way is a preview: the finished answer arrives whole at the
// end and is drawn once more, from the server's own copy.
const Answer = (() => {
  const t = (key, vars) => (window.t ? window.t(key, vars) : key);

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }

  // Half an answer as it can be shown: a formula waits until its closing $ is
  // there (KaTeX would leave the raw LaTeX standing), bold is closed for the
  // moment, and a last line of nothing but marks waits for its words — "-"
  // under a sentence would turn that sentence into a heading.
  function settled(text) {
    let out = text.replace(/\n[ \t]*(?:[-=*+#>|]+|\d+[.)]?)[ \t]*$/, '');
    if (out.split('$$').length % 2 === 0) out = out.slice(0, out.lastIndexOf('$$'));
    const start = out.lastIndexOf('\n') + 1;
    let line = out.slice(start);
    const open = line
      .replace(/\$\$.*?\$\$/g, m => ' '.repeat(m.length))
      .replace(/\$(?!\s)(?:\\.|[^$\\])+?(?<!\s)\$(?!\d)/g, m => ' '.repeat(m.length))
      .search(/\$(?!\s)/);
    if (open >= 0) line = line.slice(0, open);
    if (line.split('**').length % 2 === 0) {
      line = line.trimEnd();
      line = line.endsWith('**') ? line.slice(0, -2) : line.replace(/\*$/, '') + '**';
    }
    return out.slice(0, start) + line;
  }

  // Sends a question and shows the answer inside `target` as it is written.
  //
  //   show(text, el, took)  draws the words into el; took: seconds of thinking
  //   options               signal, timeout, loadingKey: as for Net.fetch
  //
  // Returns { res, data, took, cut }. `data` is what /ask returns. `cut` is set
  // when it ended early with something already written: { why } — a sentence, or
  // nothing when it was the student who stopped it. With nothing written yet it
  // throws, like any request that failed — unless the helpline was called for:
  // that is never lost, so it comes back as data.help beside the reason.
  async function ask(body, target, show, options) {
    const token = window.Auth ? Auth.getToken() : null;
    const res = await Net.fetch(window.CLIMBY_BACKEND + '/ask', {
      ...options,
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      body: JSON.stringify({ ...body, lang: I18n.get(), stream: true }),
    });
    if (!Net.isLive(res)) {
      return { res, data: await res.json().catch(() => ({})), took: AIActivity.seconds(target) };
    }

    const waiting = ['chat-thinking', 'thinking', 'reading'].filter(c => target.classList.contains(c));
    let live = null;        // where the words go; what the wait looked like stays beside it, hidden
    let written = '';
    let took = 0;
    let help = false;
    let done = null;
    let why = '';
    let timer = 0;
    let cost = 0;

    const paint = () => {
      timer = 0;
      const text = settled(written);
      if (!text.trim()) return;
      const from = performance.now();
      if (!live) {
        took = AIActivity.seconds(target);
        live = el('div', 'ai-live');
        target.classList.remove(...waiting);
        target.classList.add('is-writing');
        // room for the buttons that come at the end, so the lines stay put
        target.classList.toggle('will-speak', !!(window.Speak && Speak.can()));
        target.setAttribute('aria-busy', 'true');     // read out once, when it is whole
        const cancel = target.querySelector(':scope > .wait-cancel');
        if (cancel) cancel.textContent = t('answer.stop');
        target.insertBefore(live, cancel);
      }
      show(text, live, took);
      cost = performance.now() - from;
    };
    const unpaint = () => {
      clearTimeout(timer);
      timer = 0;
      if (live) live.remove();
      live = null;
      target.classList.remove('is-writing', 'will-speak');
      target.removeAttribute('aria-busy');
    };

    const on = {
      status: e => AIActivity.say(target, e.stage),
      // at once, not when the reply is finished — and no joke beside it
      help: () => {
        help = true;
        target.querySelectorAll('.thinking-quip').forEach(q => q.remove());
        target.append(helpCard(body.surface === 'chat'));
      },
      text: e => {
        written += e.text;
        // a long answer full of formulas takes longer to draw: never more than
        // a fifth of the time goes into it
        if (!timer) timer = setTimeout(paint, Math.max(80, cost * 4));
      },
      reset: () => {
        written = '';
        unpaint();
        target.classList.add(...waiting);
      },
      done: e => { done = e; },
      error: e => { why = e.detail; },
    };
    let broke = null;
    try {
      await Net.readEvents(res, e => on[e.type] && on[e.type](e));
    } catch (err) {
      broke = err;
    } finally {
      unpaint();
    }
    if (done) return { res, data: done, took: took || AIActivity.seconds(target) };
    const answer = settled(written).trim();
    const stopped = !!(options.signal && options.signal.aborted);
    if (answer) {
      return { res, data: { answer, help }, took: took || AIActivity.seconds(target),
               cut: { why: stopped ? '' : why || t('scanner.errOffline') } };
    }
    if (why || help) {
      return { res, data: { detail: why || t(stopped ? 'answer.cut' : 'scanner.errOffline'), help }, took };
    }
    throw broke || new TypeError('the answer never came');
  }

  // What stands around the words, put there once they are whole. `extra` marks
  // what is not part of them: Copy and Speak pass over it.
  //   cut: { why }   it ended early        sources: [{ title, url }]
  //   help           the student is in trouble
  //   quiet          an old answer put back: not read aloud again
  function finish(target, { cut, sources, help }, { quiet = false, unsaved = false } = {}) {
    if (cut) target.append(el('p', 'answer-extra ai-cut', cut.why || t('answer.cut')));
    if (sources && sources.length) target.append(sourceList(sources));
    if (help) target.append(helpCard(unsaved));
    // Never read out unasked when it is about being in trouble: whoever it is
    // about may be in the room.
    if (window.Speak) Speak.attach(target, { silent: quiet || !!cut || !!help });
    if (window.Copy) Copy.attach(target);
  }

  // The web pages an answer rests on. A page chose its own title: it is text here.
  function sourceList(sources) {
    const box = el('div', 'answer-extra ai-sources');
    const list = el('ul', 'ai-sources-list');
    for (const s of sources) {
      if (!/^https?:\/\//i.test(s.url)) continue;
      const link = el('a', '', s.title);
      link.href = s.url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      const item = el('li');
      item.append(link, el('span', '', new URL(s.url).hostname.replace(/^www\./, '')));
      list.append(item);
    }
    box.append(el('p', '', t('answer.sources')), list);
    return box;
  }

  // The children's helpline, under an answer to a student who is in trouble.
  // The server says when. It is the card the friends' chat shows (messages.js),
  // so it looks and reads the same in both places. unsaved: say that this is
  // not kept (chat.js).
  function helpCard(unsaved) {
    const box = el('div', 'answer-extra msg-help');
    const hide = el('button', 'msg-link', t('msg.helpClose'));
    hide.type = 'button';
    hide.addEventListener('click', () => box.remove());
    box.append(el('p', 'msg-help-title', t('msg.helpTitle')), el('p', '', t('msg.helpText')));
    if (unsaved) box.append(el('p', '', t('answer.unsaved')));
    box.append(hide);
    return box;
  }

  return { ask, finish, helpCard, settled };
})();

window.Answer = Answer;
