// profile.js — who you are, in Settings › Account.
//
// The card shows the name, the email and one line (grade · town). "Edit" opens
// the fields in place under it: name, grade and school (students), country and
// town, phone. The first-sign-in questions (onboarding.js) ask the same things
// once; this is where they are changed later. The email is the sign-in and is
// not changed here.
//
// Towns are stored in English ("Plovdiv"), so the line under the name is put
// back into the app's language before it is shown.
const Profile = (() => {
  const $ = id => document.getElementById(id);
  const BACKEND = window.CLIMBY_BACKEND;
  let place = null;      // the country and town menus while the editor is open

  function user() { return (window.Auth && Auth.getUser()) || null; }
  function isStudent() { const u = user(); return !u || !u.role || u.role === 'student'; }

  function placeText(u) {
    if (!u.city) return '';
    return typeof Onboarding !== 'undefined' && Onboarding.placeLabel ? Onboarding.placeLabel(u.country, u.city) : u.city;
  }

  // Settings › Account: one line saying what is known
  function summary() {
    const el = $('settingsProfileSummary');
    if (!el) return;
    const u = user();
    if (!u) { el.textContent = ''; return; }
    const bits = [];
    if (u.grade) bits.push(t('quiz.gradeShort', { g: u.grade }));
    const town = placeText(u);
    if (town) bits.push(town);
    el.textContent = bits.length ? bits.join(' · ') : t('settings.profileEmpty');
  }

  function buildGrades() {
    const sel = $('profileEditGrade');
    sel.innerHTML = '';
    sel.appendChild(new Option('—', ''));
    for (let g = 1; g <= 12; g++) sel.appendChild(new Option(t('quiz.gradeShort', { g }), String(g)));
  }

  function say(text) {
    const el = $('profileEditMsg');
    el.textContent = text || '';
    el.classList.toggle('hidden', !text);
  }

  function isOpen() { return !$('profileEdit').classList.contains('hidden'); }

  function open() {
    const u = user();
    if (!u) return;
    buildGrades();
    $('profileEditName').value = u.display_name || '';
    $('profileEditGrade').value = u.grade ? String(u.grade) : '';
    $('profileEditSchool').value = u.school || '';
    $('profileEditPhone').value = u.phone || '';
    document.querySelectorAll('#profileEdit [data-profile-student]').forEach(n => n.classList.toggle('hidden', !isStudent()));
    const box = $('profileEditPlace');
    box.innerHTML = '';
    place = typeof Onboarding !== 'undefined' && Onboarding.placeFields ? Onboarding.placeFields({ country: u.country, city: u.city }) : null;
    if (place) box.appendChild(place.el);
    say('');
    $('profileEdit').classList.remove('hidden');
    $('settingsProfileBtn').setAttribute('aria-expanded', 'true');
    $('settingsProfileBtn').classList.add('hidden');
    $('profileEditName').focus();
  }

  function close() {
    $('profileEdit').classList.add('hidden');
    $('profileEditPlace').innerHTML = '';
    place = null;
    const btn = $('settingsProfileBtn');
    btn.classList.remove('hidden');
    btn.setAttribute('aria-expanded', 'false');
  }

  async function save() {
    const name = $('profileEditName').value.trim();
    if (!name) { say(t('profile.needName')); $('profileEditName').focus(); return; }
    const body = { display_name: name, phone: $('profileEditPhone').value.trim() || null };
    if (isStudent()) {
      body.grade = Number($('profileEditGrade').value) || null;
      body.school = $('profileEditSchool').value.trim() || null;
    }
    if (place) Object.assign(body, place.answer());
    const res = await Net.fetch(BACKEND + '/account/profile', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${Auth.getToken()}` },
      body: JSON.stringify(body),
    }).catch(() => null);
    const data = res ? await res.json().catch(() => ({})) : {};
    if (!res || !res.ok) {
      const d = data && data.detail;
      // a 422 is a list: the first readable message in it
      const text = typeof d === 'string' ? d : Array.isArray(d) && d[0] && d[0].msg ? String(d[0].msg).replace(/^Value error, /, '') : '';
      say(text || t('account.errGeneric'));
      return;
    }
    Auth.updateUser(data);
    close();
    summary();
    $('settingsProfileBtn').focus();
    if (window.Toast) Toast.show(t('profile.saved'));
  }

  function init() {
    const btn = $('settingsProfileBtn');
    if (!btn || !$('profileEdit')) return;
    btn.setAttribute('aria-controls', 'profileEdit');
    btn.setAttribute('aria-expanded', 'false');
    btn.addEventListener('click', () => (isOpen() ? close() : open()));
    $('profileEditCancel').addEventListener('click', () => { close(); btn.focus(); });
    $('profileEdit').addEventListener('submit', e => {
      e.preventDefault();
      Net.guardSubmit(e.currentTarget, save);
    });
    // Escape inside the editor closes the editor, not all of Settings
    $('profileEdit').addEventListener('keydown', e => {
      if (e.key === 'Escape' && !e.defaultPrevented) { e.preventDefault(); e.stopPropagation(); close(); btn.focus(); }
    });
    window.addEventListener('climby:auth-changed', () => { if (isOpen()) close(); summary(); });
    window.addEventListener('climby:user-updated', summary);
    window.addEventListener('climby:lang-changed', () => { summary(); if (isOpen()) open(); });
    // the town's Bulgarian name needs the list of places
    if (typeof Onboarding !== 'undefined' && Onboarding.loadPlaces) Onboarding.loadPlaces().then(summary);
    summary();
  }

  document.addEventListener('DOMContentLoaded', init);
  return { open, summary };
})();

window.Profile = Profile;
