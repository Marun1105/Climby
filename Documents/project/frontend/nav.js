// nav.js — превключва между секциите (Учител / Чеклист / ...) и управлява страничното меню на мобилни
const Nav = (() => {
  function currentView() {
    const shown = [...document.querySelectorAll('.view')].find(v => !v.classList.contains('hidden'));
    return shown ? shown.id.replace(/^view-/, '') : 'home';
  }

  // Назад. Досега бутонът "назад" — на мишката, Alt+←, жестът на телефона —
  // не правеше нищо: приложението нямаше история, всички екрани живееха на един
  // адрес. Всеки екран оставя следа, така че назад връща на предишния екран, а
  // не изхвърля човека от приложението. Стрелката се пише в адреса (#route),
  // което прави и презареждането честно: връщаш се там, където си бил.
  function activate(view, record = 'push') {
    if (record !== 'none') {
      const at = history.state && history.state.view;
      const depth = (history.state && history.state.depth) || 0;
      if (record === 'replace' || at === view) history.replaceState({ view, depth }, '', '#' + view);
      else { history.pushState({ view, depth: depth + 1 }, '', '#' + view); setFurthest(depth + 1); }
    }
    document.querySelectorAll('.view').forEach(el => {
      el.classList.toggle('hidden', el.id !== `view-${view}`);
    });
    document.querySelectorAll('.nav-link').forEach(el => {
      el.classList.toggle('active', el.dataset.view === view);
    });
    arrows(view);
    announce(view, record === 'push');
    window.dispatchEvent(new CustomEvent('climby:view-shown', { detail: { view } }));
  }

  // A screen change used to be silent for a screen reader: the page stayed the
  // same document with the same title (A11Y-08). Now the sidebar says which
  // screen is current, the tab title names it, and when the person chose the
  // screen, focus lands on its heading, so the reader starts there.
  function title(view) {
    const name = window.t ? t('nav.' + view) : '';
    return name && name !== 'nav.' + view ? `${name} · Climby` : 'Climby';
  }

  function heading(view) {
    const main = document.getElementById('view-' + view);
    if (!main) return null;
    const h1 = main.querySelector('h1');
    const target = h1 || main;
    if (!target.hasAttribute('tabindex')) target.setAttribute('tabindex', '-1');
    return target;
  }

  function announce(view, moveFocus) {
    document.querySelectorAll('.nav-link').forEach(el => {
      if (el.dataset.view === view) el.setAttribute('aria-current', 'page');
      else el.removeAttribute('aria-current');
    });
    document.title = title(view);
    // after the sidebar has closed and handed its focus back, not before
    if (moveFocus) requestAnimationFrame(() => {
      const target = heading(view);
      if (target) target.focus({ preventScroll: true });
    });
  }

  function skipToContent() {
    const target = heading(currentView());
    if (target) { target.focus(); target.scrollIntoView({ block: 'start' }); }
  }

  // The Back button. With a screen of ours behind this one it is the same as the
  // browser's own back; opened straight on this screen, it goes home instead of
  // leaving the app.
  function back() {
    if (history.state && history.state.depth > 0) history.back();
    else activate(home(), 'replace');
  }

  function forward() {
    if (depthNow() < furthest()) history.forward();
  }

  // The browser never says whether there is a screen ahead, so the deepest one
  // reached is kept for this tab. Opening a new screen drops whatever was ahead.
  const FURTHEST_KEY = 'climby-nav-furthest';
  let furthestHere = 0;
  function depthNow() { return (history.state && history.state.depth) || 0; }
  function furthest() {
    try { return Number(sessionStorage.getItem(FURTHEST_KEY)) || 0; } catch { return furthestHere; }
  }
  function setFurthest(depth) {
    furthestHere = depth;
    try { sessionStorage.setItem(FURTHEST_KEY, String(depth)); } catch { /* this page only */ }
  }

  // Beside the menu both arrows stay in place and go dim when they lead nowhere.
  // aria-disabled, not disabled: a pressed arrow must not lose keyboard focus.
  // The phone bar is short of room, so there Back hides on the home screen.
  function arrows(view) {
    const away = view !== home();
    const canBack = away || depthNow() > 0;
    const canForward = depthNow() < furthest();
    document.querySelectorAll('.mobile-bar [data-nav-back]').forEach(b => b.classList.toggle('hidden', !away));
    document.querySelectorAll('.shell-controls [data-nav-back]').forEach(b => b.setAttribute('aria-disabled', String(!canBack)));
    document.querySelectorAll('[data-nav-forward]').forEach(b => b.setAttribute('aria-disabled', String(!canForward)));
  }

  // Hiding the menu on a wide window; remembered on this device. On a phone the
  // menu is a drawer and has its own button.
  const HIDDEN_KEY = 'climby-menu-hidden';
  function hideMenu(hidden) {
    document.documentElement.classList.toggle('menu-hidden', hidden);
    try { localStorage.setItem(HIDDEN_KEY, hidden ? '1' : '0'); } catch { /* not remembered */ }
    labelMenuButton();
  }
  function labelMenuButton() {
    const btn = document.getElementById('menuHide');
    if (!btn) return;
    const hidden = document.documentElement.classList.contains('menu-hidden');
    const label = t(hidden ? 'menu.show' : 'menu.hide');
    btn.setAttribute('aria-expanded', hidden ? 'false' : 'true');
    btn.setAttribute('aria-label', label);
    btn.title = label;
  }

  function openSidebar() {
    document.getElementById('sidebar').classList.add('open');
    document.getElementById('sidebarOverlay').classList.remove('hidden');
    const toggle = document.getElementById('menuToggle');
    if (toggle) toggle.setAttribute('aria-expanded', 'true');
    const first = document.querySelector('#sidebar .nav-link.active, #sidebar .nav-link');
    if (first) first.focus({ preventScroll: true });
  }

  function closeSidebar() {
    const sidebar = document.getElementById('sidebar');
    const wasOpen = sidebar.classList.contains('open');
    sidebar.classList.remove('open');
    document.getElementById('sidebarOverlay').classList.add('hidden');
    const toggle = document.getElementById('menuToggle');
    if (toggle) {
      toggle.setAttribute('aria-expanded', 'false');
      // focus would otherwise be left on a control that has just been hidden
      if (wasOpen && sidebar.contains(document.activeElement)) toggle.focus({ preventScroll: true });
    }
  }

  // Родителят няма нужда от "Клас", учителят — от "Родител". Скриваме каквото
  // не важи за ролята, вместо да го показваме и да отказваме достъп после.
  // Гост (без вход) вижда всичко: иначе менюто се променя при влизане и обърква.
  // A group marked with roles is only for them: the parent's week, the teacher's
  // classes, and Home for students and guests ("guest" is nobody signed in).
  function role() {
    return window.Auth && Auth.isLoggedIn() ? Auth.getRole() : null;
  }

  // Where each role starts (UI-16). Parents and teachers used to land on the
  // student's photo screen.
  const HOMES = { parent: 'week', teacher: 'myclasses' };
  function home() {
    return HOMES[role()] || 'home';
  }

  function applyRole(e) {
    const r = role() || 'guest';
    document.querySelectorAll('.nav-group[data-role]').forEach(group => {
      const hide = !group.dataset.role.split(' ').includes(r);
      group.classList.toggle('hidden', hide);
      // ако скриваме групата, в която сме, се връщаме на началния изглед
      if (hide && group.querySelector('.nav-link.active')) activate(home(), 'replace');
    });
    arrows(currentView());
    // A parent or teacher who signed in from the ClimbAI page starts at their own home.
    if (e && e.detail && e.detail.loggedIn && currentView() === 'tutor' && HOMES[r]) {
      activate(home(), 'replace');
    }
  }

  // Кой екран е валиден за адрес — иначе #каквото-и-да-е отваря празно.
  // A screen whose menu item is hidden for this role is not one either: a
  // student typing #week saw an empty parent page.
  function knownView(name) {
    if (!name || !document.getElementById('view-' + name)) return false;
    const link = document.querySelector(`.nav-link[data-view="${CSS.escape(name)}"]`);
    const group = link && link.closest('.nav-group');
    return !(group && group.classList.contains('hidden'));
  }

  function initHistory() {
    const fromUrl = (location.hash || '').replace(/^#/, '');
    const start = knownView(fromUrl) ? fromUrl : home();
    if (!history.state) setFurthest(0);   // a fresh visit has nothing ahead
    history.replaceState({ view: start, depth: (history.state && history.state.depth) || 0 }, '', '#' + start);
    activate(start, 'none');

    window.addEventListener('popstate', e => {
      // Отвореното странично меню е "над" екрана: назад първо затваря него.
      const sidebar = document.getElementById('sidebar');
      if (sidebar && sidebar.classList.contains('open')) {
        closeSidebar();
        history.pushState({ view: currentView(), depth: depthNow() + 1 }, '', '#' + currentView());
        setFurthest(depthNow());
        arrows(currentView());
        return;
      }
      if (!e.state) setFurthest(0);         // an address typed by hand
      const view = (e.state && e.state.view) || home();
      activate(knownView(view) ? view : home(), 'none');
    });
  }

  function init() {
    applyRole();
    initHistory();
    announce(currentView(), false);
    window.addEventListener('climby:auth-changed', applyRole);
    window.addEventListener('climby:lang-changed', () => { document.title = title(currentView()); labelMenuButton(); });
    const skip = document.getElementById('skipToContent');
    if (skip) skip.addEventListener('click', skipToContent);

    document.querySelectorAll('.nav-link').forEach(btn => {
      btn.addEventListener('click', () => {
        activate(btn.dataset.view);
        closeSidebar();
      });
    });

    // "Към чеклиста" / "Снимай задача" от празните екрани — водят където пише.
    document.querySelectorAll('[data-goto-view]').forEach(btn => {
      btn.addEventListener('click', () => {
        activate(btn.dataset.gotoView);
        closeSidebar();
      });
    });

    // The corner button: everywhere but ClimbAI itself, and not while the
    // focus camera is running — it would sit on the face overlay.
    const fab = document.getElementById('aiFab');
    if (fab) {
      // The circle opens the chat (chat.js). It is on every screen, ClimbAI's own
      // included, and steps aside only while the focus camera runs.
      const place = () => fab.classList.toggle('hidden', document.body.classList.contains('focus-live'));
      window.addEventListener('climby:focus-live', place);
      place();
      // On a phone it tucks away while the page scrolls down, and comes back
      // as soon as it scrolls up or reaches the end (UI-14). Never while the
      // chat is open: then it is the button that closes it.
      const narrow = window.matchMedia('(max-width: 860px)');
      let lastY = window.scrollY;
      let ticking = false;
      const onScroll = () => {
        ticking = false;
        const y = window.scrollY;
        const atEnd = window.innerHeight + y >= document.documentElement.scrollHeight - 4;
        const down = y > lastY + 4;
        const up = y < lastY - 4;
        if (!narrow.matches || fab.classList.contains('is-open') || atEnd || y < 40) fab.classList.remove('fab-tucked');
        else if (down) fab.classList.add('fab-tucked');
        else if (up) fab.classList.remove('fab-tucked');
        if (down || up) lastY = y;
      };
      window.addEventListener('scroll', () => { if (!ticking) { ticking = true; requestAnimationFrame(onScroll); } }, { passive: true });
    }

    document.querySelectorAll('[data-nav-back]').forEach(btn => btn.addEventListener('click', () => { if (btn.getAttribute('aria-disabled') !== 'true') back(); }));
    document.querySelectorAll('[data-nav-forward]').forEach(btn => btn.addEventListener('click', forward));
    let menuHidden = false;
    try { menuHidden = localStorage.getItem(HIDDEN_KEY) === '1'; } catch { /* shown */ }
    if (menuHidden) document.documentElement.classList.add('menu-hidden');
    labelMenuButton();
    const menuHide = document.getElementById('menuHide');
    if (menuHide) menuHide.addEventListener('click', () => hideMenu(!document.documentElement.classList.contains('menu-hidden')));

    const menuToggle = document.getElementById('menuToggle');
    if (menuToggle) menuToggle.addEventListener('click', openSidebar);

    const overlay = document.getElementById('sidebarOverlay');
    if (overlay) overlay.addEventListener('click', closeSidebar);

    document.addEventListener('keydown', e => {
      if (e.key !== 'Escape') return;
      const sidebar = document.getElementById('sidebar');
      if (sidebar && sidebar.classList.contains('open')) closeSidebar();
    });

    // Връзките в менюто го затварят, но бутоните долу при акаунта не го правеха.
    // "Настройки", "Влез" и "Изход" всички водят някъде другаде, а страничното
    // меню оставаше отворено — върху настройките, или върху приложението,
    // след като си излязъл.
    document.querySelectorAll('.account-menu-item').forEach(btn => {
      btn.addEventListener('click', closeSidebar);
    });
  }

  document.addEventListener('DOMContentLoaded', init);

  return { activate, back, forward, home, openSidebar, closeSidebar, currentView };
})();

window.Nav = Nav;
