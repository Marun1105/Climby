// answer.js — what stands beside the words of a ClimbAI answer. Shared by the
// chat (chat.js) and the photo screen (tutor.js), so both show the same thing.
const Answer = (() => {
  const t = (key, vars) => (window.t ? window.t(key, vars) : key);

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }

  // The children's helpline, under an answer to a student who is in trouble.
  // The server says when (the `help` flag). It is the card the friends' chat
  // shows (messages.js), so it looks and reads the same in both places. It is
  // not kept with the chat: whoever opens the app next should not find it.
  function help(target) {
    if (!target || target.querySelector('.msg-help')) return;
    const box = el('div', 'msg-help');
    const hide = el('button', 'msg-link', t('msg.helpClose'));
    hide.type = 'button';
    hide.addEventListener('click', () => box.remove());
    box.append(el('p', 'msg-help-title', t('msg.helpTitle')), el('p', '', t('msg.helpText')), hide);
    target.appendChild(box);
  }

  return { help };
})();

window.Answer = Answer;
