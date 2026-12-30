// net.js — обвивка около fetch, която понася "събуждането" на безплатния Render сървър.
//
// Безплатният план приспива сървъра след около 15 минути без заявки. Първата заявка
// след това често не стига до приложението изобщо: ръбът на Render връща 502/503/504
// или връзката пада. За ученика това изглежда като "няма интернет", въпреки че всичко
// е наред — сървърът просто става от сън. Затова изчакваме да се събуди и повтаряме.
//
// Кога е безопасно да повторим заявката (важно за POST — не искаме два акаунта или
// две еднакви задачи):
//   • 502/503/504 — това е отговор от ръба на Render, приложението изобщо не е видяло
//     заявката. Повтарянето е безопасно при всеки метод. Освен ако отговорът е JSON:
//     тогава говори самият Climby („ClimbAI не успя да отговори“), заявката е стигнала
//     и второ пращане би питало — и платило — още веднъж.
//   • Мрежова грешка — не знаем дали заявката е стигнала. Затова първо питаме
//     здравната проверка (GET /). Ако тя отговори веднага, сървърът е бил буден и
//     грешката е друга — тогава НЕ повтаряме, за да не дублираме нещо, което може
//     вече да е записано. Ако и тя не отговаря, сървърът наистина спи и заявката
//     не е стигнала доникъде — изчакваме и повтаряме.
const Net = (() => {
  const BACKEND = window.CLIMBY_BACKEND;

  const COLD_START_STATUSES = [502, 503, 504];
  const asleep = res => COLD_START_STATUSES.includes(res.status)
    && !(res.headers.get('content-type') || '').includes('json');
  const PROBE_EVERY_MS = 3000;
  const WAKE_BUDGET_MS = 60000; // Render обикновено се вдига за 30-50 секунди
  // Заявка, на която връзката е приета, но отговор не идва, не приключва никога.
  // Тогава бутонът "Влез" стои изключен до безкрай и приложението изглежда
  // замръзнало — натискаш и нищо не става. Затова всеки опит има краен срок.
  const ATTEMPT_TIMEOUT_MS = 25000;
  // Заявките към AI са различен вид чакане. Въпросът към учителя носи снимки на
  // страници и иска дълго обяснение стъпка по стъпка — две минути са в реда на нещата,
  // а 25 секунди отрязваха отговора по средата и ученикът виждаше "провери интернета
  // си", докато сървърът още пишеше. Срок все пак има: заявка, която е онемяла
  // завинаги, трябва да свърши някога, иначе бутонът остава заключен.
  const AI_TIMEOUT_MS = 120000;
  // A photographed page is read by the stronger model first (the server stops
  // that read at 75 s) and only then answered — so the first question about a
  // page gets longer than any other AI request. Replies after it are fast.
  const AI_READ_TIMEOUT_MS = 180000;
  const PROBE_TIMEOUT_MS = 8000;

  const sleep = ms => new Promise(r => setTimeout(r, ms));

  // fetch с краен срок. Прекъснатата заявка хвърля както мрежова грешка, което е
  // точно каквото искаме: пътят за "сървърът спи" се включва сам.
  async function _fetch(url, options = {}, timeoutMs = ATTEMPT_TIMEOUT_MS) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    // The caller's own signal (a Cancel button) stops the request too.
    const outer = options.signal;
    const onOuter = () => controller.abort();
    if (outer) {
      if (outer.aborted) controller.abort();
      else outer.addEventListener('abort', onOuter, { once: true });
    }
    let live = false;
    try {
      const res = await fetch(url, { ...options, signal: controller.signal });
      if (!res.ok && window.ServerText) translateErrors(res);
      // An answer that is still being written has only begun: the caller's
      // Stop has to go on reaching it, and so does the limit in readEvents.
      live = isLive(res);
      if (live) hangUp.set(res, onOuter);
      return res;
    } finally {
      clearTimeout(timer);
      if (outer && !live) outer.removeEventListener('abort', onOuter);
    }
  }

  // ---- an answer sent while it is being written (server: answer_stream.py)
  const hangUp = new WeakMap();      // response -> closes its connection
  const isLive = res => (res.headers.get('content-type') || '').includes('event-stream');

  // Calls onEvent for every event as it arrives and returns when there are no
  // more. Throws when the connection breaks, when the caller's signal is
  // aborted, or when nothing at all has come for `silence`.
  async function readEvents(res, onEvent, silence = AI_TIMEOUT_MS) {
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let rest = '';
    for (;;) {
      const timer = setTimeout(() => (hangUp.get(res) || (() => reader.cancel()))(), silence);
      let part;
      try { part = await reader.read(); } finally { clearTimeout(timer); }
      if (part.done) return;
      rest += decoder.decode(part.value, { stream: true });
      const events = rest.split('\n\n');
      rest = events.pop();
      for (const e of events) if (e.startsWith('data: ')) onEvent(JSON.parse(e.slice(6)));
    }
  }

  // An error's `detail` reaches the screen in the app's language (servertext.js).
  function translateErrors(res) {
    const json = res.json.bind(res);
    res.json = async () => {
      const data = await json();
      if (data && typeof data.detail === 'string') data.detail = ServerText.t(data.detail);
      return data;
    };
  }

  // Здравната проверка е GET и нищо не променя — може да се вика колкото трябва.
  async function _isAwake() {
    try {
      const res = await _fetch(BACKEND + '/', { method: 'GET', cache: 'no-store' }, PROBE_TIMEOUT_MS);
      return res.ok;
    } catch {
      return false;
    }
  }

  // Чака сървъра да се вдигне. Връща true, ако е отговорил в рамките на бюджета.
  // The caller's Stop ends the wait at once, with an AbortError.
  async function _waitForWake(loading, signal) {
    if (loading) loading.update('net.waking');
    const deadline = Date.now() + WAKE_BUDGET_MS;
    const stopped = new Promise((_, no) => {
      const stop = () => no(new DOMException('Stopped', 'AbortError'));
      if (signal && signal.aborted) stop();
      else if (signal) signal.addEventListener('abort', stop, { once: true });
    });
    try {
      while (Date.now() < deadline) {
        await Promise.race([sleep(PROBE_EVERY_MS), stopped]);
        if (await Promise.race([_isAwake(), stopped])) return true;
      }
      return false;
    } finally {
      if (loading) loading.update('loading.generic');
    }
  }

  // Същият подпис като fetch, с една добавка: options.timeout казва колко дълго тази
  // конкретна заявка има право да мълчи. Колко е "твърде дълго" зависи от заявката —
  // влизането трябва да се върне за секунди, отговорът на AI учителя честно отнема
  // минути. Затова срокът се задава от викащия, а не е една стойност за всички.
  // Ключът се маха, преди да стигне до fetch — той не го разбира.
  // A 403 from a route that reaches ClimbAI, for a signed-in student, is the
  // age check (PRI-03): a parent may have withdrawn permission while the app
  // was open. The gate explains it; the English error alone would not.
  const AI_ROUTES = /\/(ask|read|plan(\/split)?)(\?|$)/;
  function noteRefusal(url, res) {
    if (res && res.status === 403 && AI_ROUTES.test(String(url)) && window.AgeGate) AgeGate.check();
  }

  const whose = () => { const u = window.Auth && Auth.isLoggedIn() && Auth.getUser(); return u ? String(u.id) : ''; };

  async function request(url, options = {}) {
    // An answer can take a minute from a sleeping server. If somebody else is
    // signed in by then (or nobody), it is not theirs to see: it fails like a
    // lost connection. Same account with a newer token: still theirs.
    const asked = options.headers && options.headers.Authorization ? whose() : null;
    const res = await requestOnce(url, options);
    if (asked !== null && whose() !== asked) throw new Error('The account changed while waiting.');
    noteRefusal(url, res);
    return res;
  }

  async function requestOnce(url, options = {}) {
    const {
      timeout = ATTEMPT_TIMEOUT_MS,
      loadingKey = 'loading.generic',
      loadingVars = null,
      ...init
    } = options;
    // Устройството само знае, че няма мрежа. Без тази проверка заявката влизаше
    // в пътя "сървърът спи" и чакаше цяла минута, за да каже накрая същото,
    // което браузърът е знаел от първата секунда.
    if (navigator.onLine === false) {
      throw new Error(window.t ? window.t('net.offlineShort') : 'No internet connection.');
    }
    const loading = window.Loading ? window.Loading.begin(loadingKey, loadingVars) : null;
    try {
      let res;
      try {
        res = await _fetch(url, init, timeout);
      } catch (err) {
        // Cancelled by the person: nothing to wake, nothing to retry.
        if (init.signal && init.signal.aborted) throw err;
        // Мрежова грешка: повтаряме само ако сървърът наистина е бил долу.
        if (await _isAwake()) throw err;
        if (!(await _waitForWake(loading, init.signal))) throw err;
        return await _fetch(url, init, timeout);
      }

      if (asleep(res)) {
        // Приложението не е видяло заявката — безопасно е да я пратим пак.
        if (await _waitForWake(loading, init.signal)) return await _fetch(url, init, timeout);
      }
      return res;
    } finally {
      if (loading) loading.end();
    }
  }

  // Едно пращане, натиснато два пъти, прави две еднакви задачи. Докато заявката
  // пътува — а на заспал Render това са секунди — бутонът стои изключен, което е
  // и единственият видим знак, че изобщо нещо се случва.
  async function guardSubmit(form, fn) {
    const btn = form.querySelector('button[type="submit"]');
    if (btn && btn.disabled) return;
    if (btn) btn.disabled = true;
    try {
      await fn();
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  // Същото, но за бутон, който не е в <form> — "Питай", "Помощ за плана", "Създай код".
  // Там едно нетърпеливо второ натискане праща втора заявка към AI: двойна сметка,
  // двойно изядена квота и накрая печели онзи отговор, който случайно се е забавил.
  // Надписът нарочно остава непокътнат: тези бутони показват какво става другаде
  // (панелът отдолу вече казва "Мисля…"), а вътре имат иконка, която подмяна на
  // текста би изтрила. Изключеният бутон сам по себе си се вижда — избледнява.
  async function guardClick(btn, fn) {
    if (!btn || btn.disabled) return;
    btn.disabled = true;
    try {
      await fn();
    } finally {
      btn.disabled = false;
    }
  }

  // What the server accepts as conversation history: at most 12 turns, each at
  // most 4000 characters (server.py, AskRequest). A longer thread or one long
  // answer used to make every later question fail with a validation error.
  const HISTORY_TURNS = 12;
  const HISTORY_CHARS = 4000;
  function trimHistory(turns) {
    return (turns || []).slice(-HISTORY_TURNS)
      .map(h => ({ role: h.role, text: String(h.text || '').slice(0, HISTORY_CHARS) }))
      .filter(h => h.text);
  }

  // /ask answers guests too, so a token that has expired does not fail — the
  // student just silently became a guest. The server marks such an answer;
  // sign out properly and say so.
  function noteSession(res) {
    try {
      if (res && res.headers.get('X-Climby-Session') === 'expired' && window.Auth && Auth.isLoggedIn()) {
        Auth.logout(false);
        if (window.Toast && window.t) Toast.show(window.t('checklist.errSession'));
      }
    } catch { /* a header we cannot read changes nothing */ }
  }

  return {
    trimHistory, isLive, readEvents,
    noteSession, fetch: request, guardSubmit, guardClick, AI_TIMEOUT_MS, AI_READ_TIMEOUT_MS };
})();
