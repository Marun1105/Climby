// intro.js — the opening: the paper logo unfolds into a bird, then the app.
//
// Loaded straight after its own markup at the top of <body>, before anything
// else is drawn, so the app never flashes first. Once per window: a reload in
// the same session goes straight in. A click or a key skips it, and with
// animations off (system or Settings) it never starts. The app boots behind it
// the whole time, so it never makes anyone wait for loading.
const Intro = (() => {
  const SEEN = 'climby-intro-seen';
  const LENGTH = 2900;
  const root = document.documentElement;
  const el = document.getElementById('intro');
  let timer = null;

  function get(store, key) { try { return window[store].getItem(key); } catch { return null; } }

  function calm() {
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return true;
    try {
      const saved = JSON.parse(get('localStorage', 'climby-look') || '{}');
      return saved.motion === 'off' || saved.motion === 'calm';
    } catch { return false; }
  }

  // Someone new, or signed out, lands on the entry screen, which has its own
  // bird: there the same clip opens in the middle and then glides into place
  // (welcome.js). The overlay is for going straight into the app.
  function goesToApp() {
    return !!(get('localStorage', 'climby-token') || get('sessionStorage', 'climby-token')
      || get('localStorage', 'climby-guest-skip') === '1');
  }

  function end() {
    clearTimeout(timer);
    window.removeEventListener('keydown', end, true);
    if (!el || !el.isConnected) return;
    root.classList.add('intro-leaving');
    setTimeout(() => {
      el.remove();
      root.classList.remove('intro-on', 'intro-leaving');
    }, 520);
  }

  const seen = get('sessionStorage', SEEN) === '1';
  const play = !seen && !calm();
  try { sessionStorage.setItem(SEEN, '1'); } catch { /* plays again next time; harmless */ }

  if (el && play && goesToApp()) {
    root.classList.add('intro-on');
    const video = el.querySelector('video');
    video.src = 'media/climby-unfold.webm';
    video.playbackRate = 1.6;
    video.play().catch(() => { /* the still logo stays */ });
    el.addEventListener('pointerdown', end);
    window.addEventListener('keydown', end, true);
    timer = setTimeout(end, LENGTH);
  } else if (el) {
    el.remove();
  }

  return { opening: play && !goesToApp(), calm };
})();

window.Intro = Intro;
