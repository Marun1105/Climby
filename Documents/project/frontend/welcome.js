// welcome.js — the first screen: the headline arrives word by word.
//
// Pure decoration on top of a screen that works without it: the text is in the
// HTML, and with reduced motion (or without this file) it is simply there.
const Welcome = (() => {
  const $ = id => document.getElementById(id);

  function reveal() {
    const title = $('welcomeTitle');
    if (!title) return;
    const text = title.textContent.trim();
    title.setAttribute('aria-label', text);
    title.textContent = '';
    text.split(/\s+/).forEach((word, i) => {
      const span = document.createElement('span');
      span.className = 'welcome-word';
      span.setAttribute('aria-hidden', 'true');
      span.style.setProperty('--i', i);
      span.textContent = word;
      title.appendChild(span);
      title.appendChild(document.createTextNode(' '));
    });
    // the lines under the headline follow it in
    const panel = $('welcomePanel');
    // the first time it opens in the middle of the window (stage.css)
    if (!panel.classList.contains('hidden')) {
      panel.classList.toggle('is-opening', opening);
      // revealed again within the opening (the language settling in) keeps it
      if (opening) setTimeout(() => { opening = false; }, 3000);
      bird();
    }
    panel.style.setProperty('--words', text.split(/\s+/).length);
    panel.classList.remove('is-in');
    void panel.offsetWidth;          // restart the animation when the language changes
    panel.classList.add('is-in');
  }

  // The paper bird. Fetched only when the welcome is really on screen, and left
  // as a still picture when animations are off.
  let opening = !!(window.Intro && Intro.opening);
  function bird() {
    if (!$('welcomePanel').classList.contains('hidden')) play($('welcomeBird'));
  }
  // One fold and back, then it rests. The clip opens on the folded sheet and the
  // picture shows the open bird, so it starts, and stops, where the two match.
  const OPEN_BIRD = 4;
  function play(art) {
    if (!art || art.querySelector('video') || (window.Intro && Intro.calm())) return;
    const video = document.createElement('video');
    video.muted = true;
    video.loop = true;
    video.playsInline = true;
    video.preload = 'none';
    video.src = 'media/climby-unfold.webm';
    let folded = false;
    let done = false;
    video.addEventListener('loadedmetadata', () => { video.currentTime = OPEN_BIRD; }, { once: true });
    video.addEventListener('timeupdate', () => {
      if (video.currentTime < OPEN_BIRD - 1) folded = true;
      else if (folded && video.currentTime >= OPEN_BIRD) { done = true; video.pause(); }
    });
    video.addEventListener('playing', () => art.classList.add('is-playing'), { once: true });
    art.appendChild(video);
    // plays only while it can be seen: not behind the sign-in card or the app
    new IntersectionObserver(([e]) => {
      if (done) return;
      if (e.isIntersecting) video.play().catch(() => { /* the still bird stays */ });
      else video.pause();
    }).observe(art);
  }

  function init() {
    if (!$('welcomePanel')) return;
    reveal();
    // i18n puts the plain sentence back when the language changes
    window.addEventListener('climby:lang-changed', () => setTimeout(reveal, 0));
  }

  document.addEventListener('DOMContentLoaded', init);
  return { reveal, play };
})();

window.Welcome = Welcome;
