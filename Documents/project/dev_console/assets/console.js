(() => {
  let key = location.hash.slice(1);
  try {
    if (key) sessionStorage.setItem('climby-console-key', key);
    else key = sessionStorage.getItem('climby-console-key') || '';
  } catch {
    // The full terminal link still works when browser storage is disabled.
  }
  history.replaceState(null, '', location.pathname);
  const $ = id => document.getElementById(id);
  const frame = $('app-preview');
  const state = $('preview-state');
  const toast = $('toast');
  let previewOrigin = '';
  let ready = false;
  let users = [];
  let selectedUser = '';
  let inspectorRequest = 0;
  let toastTimer;
  let previewTimer;

  function notify(message) {
    toast.textContent = message;
    toast.classList.add('visible');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove('visible'), 4500);
  }

  async function api(path, options = {}) {
    const response = await fetch('/api/' + path, {
      ...options,
      headers: { 'X-Console-Key': key },
    });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || `Request failed (${response.status})`);
    }
    return response.json();
  }

  function setReady(value) {
    ready = value;
    clearTimeout(previewTimer);
    document.querySelectorAll('[data-pref], #reset-settings').forEach(el => { el.disabled = !value; });
    document.querySelectorAll('.user-action').forEach(el => { el.disabled = !value; });
    state.textContent = value ? 'Preview connected' : 'Connecting to preview…';
    $('preview-live').textContent = value ? '● LIVE' : '● STARTING';
    if (!value) {
      previewTimer = setTimeout(() => {
        state.textContent = 'Preview unavailable. Try reloading it.';
        $('preview-live').textContent = '● OFFLINE';
      }, 20000);
    }
  }

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function duration(seconds) {
    if (seconds < 60) return `${seconds}s`;
    const minutes = Math.floor(seconds / 60);
    const time = minutes < 60 ? `${minutes}m` : `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
    return seconds % 60 ? `${time} ${seconds % 60}s` : time;
  }

  function countLabel(count, singular, plural) {
    return `${count} ${count === 1 ? singular : plural}`;
  }

  async function openPreview(user, button) {
    button.disabled = true;
    try {
      const session = await api('preview-session/' + encodeURIComponent(user.id), { method: 'POST' });
      frame.contentWindow.postMessage({ type: 'sign-in', ...session }, previewOrigin);
      setReady(false);
      const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      $('preview').scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' });
    } catch (error) {
      notify(error.message);
      button.disabled = false;
    }
  }

  function renderUsers() {
    const body = $('users-body');
    const search = $('user-search').value.trim().toLowerCase();
    const roleFilter = $('role-filter').value;
    const matching = users.filter(user =>
      (roleFilter === 'all' || user.role === roleFilter) &&
      [user.name, user.email, user.role].some(value => value.toLowerCase().includes(search))
    );
    body.replaceChildren();
    if (!matching.length) {
      const cell = body.insertRow().insertCell();
      cell.colSpan = 3;
      cell.textContent = users.length ? 'No accounts match your filters.' : 'No demo users found.';
      return;
    }
    matching.forEach(user => {
      const row = body.insertRow();
      row.dataset.userId = user.id;
      if (user.id === selectedUser) row.classList.add('selected-row');
      const wrap = element('div', 'account-cell');
      const avatar = element('span', 'avatar ' + user.role, user.name.charAt(0).toUpperCase());
      const details = element('span');
      details.append(element('strong', '', user.name), element('small', '', user.email));
      wrap.append(avatar, details);
      row.insertCell().append(wrap);
      row.insertCell().append(element('span', 'role', user.role));
      const actions = element('div', 'row-actions');
      const inspect = element('button', 'inspect-action', 'Inspect');
      inspect.type = 'button';
      inspect.setAttribute('aria-label', `Inspect ${user.name}`);
      inspect.setAttribute('aria-pressed', String(user.id === selectedUser));
      inspect.addEventListener('click', () => inspectUser(user.id));
      const open = element('button', 'user-action', 'Preview ↗');
      open.type = 'button';
      open.setAttribute('aria-label', `Open preview as ${user.name}`);
      open.disabled = !ready;
      open.addEventListener('click', () => openPreview(user, open));
      actions.append(inspect, open);
      row.insertCell().append(actions);
    });
  }

  async function inspectUser(id) {
    selectedUser = id;
    const request = ++inspectorRequest;
    document.querySelectorAll('#users-body tr[data-user-id]').forEach(row => {
      const selected = row.dataset.userId === id;
      row.classList.toggle('selected-row', selected);
      row.querySelector('.inspect-action').setAttribute('aria-pressed', String(selected));
    });
    const container = $('inspector-content');
    container.className = 'inspector-empty';
    container.textContent = 'Loading account details…';
    try {
      const user = await api('users/' + encodeURIComponent(id));
      if (request !== inspectorRequest) return;
      container.className = 'inspector-content';
      const profile = element('div', 'inspector-profile');
      const avatar = element('span', 'avatar inspector-avatar ' + user.role, user.name.charAt(0).toUpperCase());
      const identity = element('div', 'inspector-identity');
      identity.append(element('strong', '', user.name), element('small', '', user.email));
      profile.append(avatar, identity, element('span', 'inspector-role', user.role));
      const facts = element('div', 'inspector-facts');
      const factsData = [
        ['Tasks', `${user.tasks}`, `${user.completed_tasks} completed`],
        ['Focus time', duration(user.focus_seconds), countLabel(user.focus_sessions, 'session', 'sessions')],
        ['Family links', `${user.family_links}`, 'connected accounts'],
        ['Classes', `${user.classes_owned + user.classes_joined}`, `${user.classes_owned} owned · ${user.classes_joined} joined`],
      ];
      factsData.forEach(([label, value, note]) => {
        const fact = element('div', 'inspector-fact');
        fact.append(element('span', '', label), element('strong', '', value), element('small', '', note));
        facts.append(fact);
      });
      const created = new Date(user.created_at);
      const date = Number.isNaN(created.getTime()) ? 'Unknown' : created.toLocaleDateString();
      const meta = element('div', 'inspector-meta',
        `Created ${date}  ·  Email ${user.email_verified ? 'verified' : 'not verified'}  ·  Synthetic account`);
      container.replaceChildren(profile, facts, meta);
    } catch (error) {
      if (request !== inspectorRequest) return;
      container.textContent = 'Could not load account: ' + error.message;
      notify(error.message);
    }
  }

  function renderMetrics(metrics) {
    $('user-count').textContent = metrics.users;
    $('task-count').textContent = metrics.tasks;
    $('task-detail').textContent = `${metrics.completed_tasks} completed`;
    $('focus-time').textContent = duration(metrics.focus_seconds);
    $('focus-detail').textContent = countLabel(metrics.focus_sessions, 'focus session', 'focus sessions');
    $('class-count').textContent = metrics.classes;
    $('class-detail').textContent = countLabel(metrics.family_links, 'family link', 'family links');
    $('data-caption').textContent = `Live demo database · Updated ${new Date().toLocaleTimeString()}`;
  }

  async function refreshData() {
    $('refresh-data').disabled = true;
    try {
      const [nextUsers, metrics] = await Promise.all([api('users'), api('metrics')]);
      users = nextUsers;
      renderUsers();
      renderMetrics(metrics);
      if (selectedUser) await inspectUser(selectedUser);
    } catch (error) {
      $('data-caption').textContent = 'Could not refresh demo data.';
      notify(error.message);
    } finally {
      $('refresh-data').disabled = false;
    }
  }

  function syncPreferences(values) {
    Object.entries(values).forEach(([name, value]) => {
      const select = document.querySelector(`[data-pref="${name}"]`);
      if (select && Array.from(select.options).some(option => option.value === value)) select.value = value;
    });
  }

  window.addEventListener('message', event => {
    if (event.origin !== previewOrigin || event.source !== frame.contentWindow || !event.data) return;
    const { type, values, message, user } = event.data;
    if (type === 'preview-ready') {
      syncPreferences(values);
      $('preview-account').textContent = user ? `Previewing ${user.name}` : 'Select an account to sign in';
      setReady(true);
    } else if (type === 'preview-preferences') {
      syncPreferences(values);
    } else if (type === 'preview-account') {
      $('preview-account').textContent = user ? `Previewing ${user.name}` : 'Select an account to sign in';
    } else if (type === 'preferences-reset') {
      syncPreferences(values);
      notify('Shown preferences reset in the preview.');
    } else if (type === 'preference-saved') {
      notify('Preview preference saved on this browser.');
    } else if (type === 'preview-error' || type === 'preview-notice') {
      notify(message);
    }
  });

  document.querySelectorAll('[data-pref]').forEach(select => {
    select.addEventListener('change', () => {
      frame.contentWindow.postMessage({ type: 'set-preference', key: select.dataset.pref, value: select.value }, previewOrigin);
    });
  });
  $('reset-settings').addEventListener('click', () => {
    frame.contentWindow.postMessage({ type: 'reset-preferences' }, previewOrigin);
  });
  $('refresh-preview').addEventListener('click', () => {
    if (!previewOrigin) return;
    setReady(false);
    frame.src = previewOrigin + '/';
  });
  $('refresh-data').addEventListener('click', refreshData);
  $('user-search').addEventListener('input', renderUsers);
  $('role-filter').addEventListener('change', renderUsers);
  document.querySelectorAll('[data-viewport]').forEach(button => {
    if (button.tagName !== 'BUTTON') return;
    button.addEventListener('click', () => {
      document.querySelector('.preview-stage').dataset.viewport = button.dataset.viewport;
      document.querySelectorAll('button[data-viewport]').forEach(item =>
        item.setAttribute('aria-pressed', String(item === button)));
    });
  });
  const updateWidth = () => { $('viewport-width').textContent = `${Math.round(frame.getBoundingClientRect().width)} px`; };
  if (window.ResizeObserver) new ResizeObserver(updateWidth).observe(frame);
  else window.addEventListener('resize', updateWidth);

  async function start() {
    try {
      if (!key) throw new Error('Open the complete console link printed in your terminal.');
      const [status, nextUsers, metrics] = await Promise.all([api('status'), api('users'), api('metrics')]);
      previewOrigin = status.preview_origin;
      users = nextUsers;
      renderUsers();
      renderMetrics(metrics);
      setReady(false);
      frame.src = previewOrigin + '/';
    } catch (error) {
      state.textContent = 'Console unavailable';
      $('preview-live').textContent = '● OFFLINE';
      $('data-caption').textContent = 'Demo data unavailable.';
      $('users-body').replaceChildren();
      const cell = $('users-body').insertRow().insertCell();
      cell.colSpan = 3;
      cell.textContent = error.message;
      notify(error.message);
    }
  }
  start();
})();
