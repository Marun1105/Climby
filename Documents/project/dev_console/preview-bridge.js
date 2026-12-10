(() => {
  const origin = '__CONSOLE_ORIGIN__';
  const allowed = {
    theme: ['auto', 'midnight', 'galaxy', 'ocean', 'northern', 'forest', 'sunset',
      'ember', 'neon', 'slate', 'contrast', 'daylight', 'lavender', 'sky',
      'mint', 'sakura', 'peach', 'paper'],
    language: ['en', 'bg'],
    text: ['small', 'normal', 'large'],
    reading: ['normal', 'easy'],
    tutor: ['hints', 'full'],
    streak: ['on', 'off'],
  };
  const defaults = { theme: 'auto', language: 'en', text: 'normal', reading: 'normal', tutor: 'hints', streak: 'on' };
  const reply = (type, extra = {}) => parent.postMessage({ type, ...extra }, origin);

  function values() {
    return {
      theme: Theme.getChoice(),
      language: I18n.get(),
      text: Prefs.get('text'),
      reading: Prefs.get('reading'),
      tutor: Prefs.get('tutor'),
      streak: Prefs.get('streak'),
    };
  }

  function setPreference(key, value) {
    if (key === 'theme') Theme.setTheme(value);
    else if (key === 'language') I18n.setLang(value);
    else Prefs.set(key, value);
    const storageKey = key === 'theme' ? 'climby-theme' :
      key === 'language' ? 'climby-lang' : 'climby-pref-' + key;
    if (localStorage.getItem(storageKey) !== value) throw new Error('Browser storage is unavailable');
  }

  document.addEventListener('click', event => {
    const link = event.target.closest('a[href]');
    if (link && new URL(link.href, location.href).origin !== location.origin) {
      event.preventDefault();
      reply('preview-notice', { message: 'External links are unavailable in the offline preview.' });
    }
  }, true);

  window.addEventListener('message', event => {
    if (event.origin !== origin || event.source !== parent || !event.data) return;
    const { type, key, value, token, user } = event.data;
    try {
      if (type === 'set-preference' && allowed[key]?.includes(value)) {
        setPreference(key, value);
        reply('preference-saved', { key, value });
      } else if (type === 'reset-preferences') {
        Object.entries(defaults).forEach(([name, choice]) => setPreference(name, choice));
        reply('preferences-reset', { values: values() });
      } else if (type === 'sign-in' && typeof token === 'string' && user?.id) {
        Auth.replaceSession(token, user, false);
        location.reload();
      }
    } catch (error) {
      reply('preview-error', { message: error.message || 'The preview could not apply that change.' });
    }
  });

  function account() {
    const user = Auth.getUser();
    return Auth.isLoggedIn() && user ? { name: user.display_name } : null;
  }
  function ready() { reply('preview-ready', { values: values(), user: account() }); }
  ['climby:theme-changed', 'climby:lang-changed', 'climby:pref-changed'].forEach(event =>
    window.addEventListener(event, () => reply('preview-preferences', { values: values() }))
  );
  window.addEventListener('climby:auth-changed', () => reply('preview-account', { user: account() }));
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', ready);
  else ready();
})();
