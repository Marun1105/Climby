// lazy.js — the heavy tools arrive when they are needed, not with the page (UI-03).
//
// OpenCV (2.4 MB, then a 7 MB WebAssembly build to compile) straightens a
// photographed page; face-api (260 KB, plus its models) is the focus camera.
// Most visits never open either, and on school wifi or a cheap phone the
// welcome screen used to wait for both. Now:
//   - the camera, a pasted picture or the focus camera asks for its tool;
//   - after sign-in, a student's phone fetches OpenCV while it is idle,
//     unless the person asked their browser to save data.
// Same exact files, same integrity hashes, same CSP entries as before.
const Lazy = (() => {
  const LIBS = {
    opencv: {
      src: 'https://cdn.jsdelivr.net/npm/@techstark/opencv-js@4.10.0-release.1/dist/opencv.js',
      integrity: 'sha384-XsTfGA62I8LzqS3D7IcgiSOCrJuECWLcg4s1M0AnrkDCcJ8lXX+j+qdg+o6t7KZa',
    },
    faceapi: {
      src: 'https://cdn.jsdelivr.net/npm/@vladmandic/face-api@1.7.15/dist/face-api.js',
      integrity: 'sha384-M5nePoB6/w/a9JhtegEibSLGiJy/+QMZZMfvcxjWVCQW/HPwrQ7i21V/Px/8AyVA',
    },
  };
  const pending = {};

  function load(name) {
    if (pending[name]) return pending[name];
    const lib = LIBS[name];
    pending[name] = new Promise((resolve, reject) => {
      const s = document.createElement('script');
      s.src = lib.src;
      s.integrity = lib.integrity;
      s.crossOrigin = 'anonymous';
      s.async = true;
      s.dataset.lazy = name;
      s.onload = () => resolve();
      // A blocked CDN or a dropped connection: forget the attempt so the next
      // camera or the next focus session tries again.
      s.onerror = () => { delete pending[name]; s.remove(); reject(new Error(name + ' did not load')); };
      document.head.appendChild(s);
    });
    return pending[name];
  }

  function savingData() {
    const c = navigator.connection;
    return !!(c && (c.saveData || /2g/.test(c.effectiveType || '')));
  }

  // Only for a signed-in student: parents and teachers do not scan pages.
  function warm(user) {
    if (!user || (user.role && user.role !== 'student') || savingData()) return;
    const idle = window.requestIdleCallback || (fn => setTimeout(fn, 3000));
    idle(() => load('opencv').catch(() => { /* the camera will ask again */ }), { timeout: 10000 });
  }

  function storedUser() {
    try {
      return JSON.parse(localStorage.getItem('climby-user') || sessionStorage.getItem('climby-user') || 'null');
    } catch { return null; }
  }

  window.addEventListener('climby:auth-changed', e => {
    if (e.detail && e.detail.loggedIn) warm(e.detail.user);
  });
  window.addEventListener('load', () => warm(storedUser()));

  return { load };
})();

window.Lazy = Lazy;
