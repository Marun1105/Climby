# test_frontend_checks.py — статични проверки на frontend-а, които хващат често срещани
# и тихи счупвания: липсващ превод (показва се суровият ключ), сочене към несъществуващ
# елемент, файл извън кеша на service worker-а.
#
# Пускане:  python -m pytest test_frontend_checks.py -q
import os
import re

import crew
from pathlib import Path

import pytest

FRONTEND = os.path.join(os.path.dirname(__file__), "frontend")
REPOSITORY = Path(__file__).resolve().parent


def _read(name):
    with open(os.path.join(FRONTEND, name), encoding="utf-8") as f:
        return f.read()


@pytest.fixture(scope="module")
def html():
    return _read("index.html")


@pytest.fixture(scope="module")
def i18n():
    return _read("i18n.js")


def _dict_keys(i18n_src, lang):
    """Ключовете на един езиков речник в i18n.js."""
    start = i18n_src.index(f"{lang}: {{")
    # речникът свършва там, където започва следващият (или файлът)
    rest = i18n_src[start + 1:]
    nxt = min(
        (rest.index(f"{other}: {{") for other in ("bg", "en") if f"{other}: {{" in rest),
        default=len(rest),
    )
    block = rest[:nxt]
    return set(re.findall(r"^\s*'([^']+)':", block, re.MULTILINE))


def test_both_languages_define_the_same_keys(i18n):
    bg = _dict_keys(i18n, "bg")
    en = _dict_keys(i18n, "en")
    assert bg, "не намерих български ключове"
    assert bg == en, f"само в bg: {sorted(bg - en)} | само в en: {sorted(en - bg)}"


def test_sidebar_labels_are_playful_but_clear_in_both_locales(i18n):
    labels = {
        "bg": {
            "nav.home": "Начало",
            "nav.tutor": "ClimbAI",
            "nav.checklist": "Домашни",
            "nav.history": "Готово и отметнато",
            "nav.focus": "Режим фокус",
            "nav.family": "Семейство",
            "nav.classes": "Клас",
        },
        "en": {
            "nav.home": "Home",
            "nav.tutor": "ClimbAI",
            "nav.checklist": "Homework",
            "nav.history": "Done & dusted",
            "nav.focus": "Focus mode",
            "nav.family": "Family",
            "nav.classes": "Class",
        },
    }
    for lang, expected in labels.items():
        start = i18n.index(f"{lang}: {{")
        end = i18n.index("en: {" if lang == "bg" else "\n  };", start + 1)
        block = i18n[start:end]
        for key, value in expected.items():
            assert f"'{key}': '{value}'" in block


def test_ai_loading_has_localized_jokes_without_reading_them_as_status(i18n):
    for key in (f"loading.quip{i}" for i in range(1, 7)):
        assert i18n.count(f"'{key}'") == 2, f"{key} must be defined in both languages"
    assert "function loadingAside()" in i18n
    for file in ("tutor.js", "chat.js"):
        source = _read(file)
        assert "I18n.loadingAside()" in source
        assert "setAttribute('aria-hidden', 'true')" in source


def test_every_key_used_in_html_exists(html, i18n):
    bg = _dict_keys(i18n, "bg")
    used = set(re.findall(r'data-i18n(?:-placeholder|-aria)?="([^"]+)"', html))
    missing = sorted(used - bg)
    assert not missing, f"липсват преводи за: {missing}"


def test_memory_is_one_switch_with_the_note_behind_its_own_box(html, i18n):
    """ClimbAI memory is one switch, on by default (the owner's choice, 2026-10-18);
    the note box appears only after its own box is ticked."""
    memory = _read("memory.js")
    assert "const defaults = () => ({ on: true, personal_enabled: false, personal_note: '' });" in memory
    assert 'id="memoryOn" type="checkbox" role="switch"' in html
    assert '<input id="memoryPersonal" type="checkbox">' in html
    assert 'class="memory-note-input hidden"' in html
    for gone in ("memoryGrade", "memoryChecklist", "memoryFocus", "memoryQuestions", "memoryClear"):
        assert f'id="{gone}"' not in html
    # turning it off sends nothing, the note included
    assert "const note = on && value.personal_enabled" in memory
    assert 'id="chatMemoryManage"' in html
    assert 'memory.js' in _read("sw.js")


def test_chat_sends_only_explicit_memory_selection():
    chat = _read("chat.js")
    assert "context: false" in chat
    assert "memory: token && window.Memory ? Memory.request() : null" in chat
    assert "climby:memory-changed" in chat
    assert "selected && selected.checklist" in chat
    assert "memory: token && window.Memory ? Memory.request() : null" in _read("tutor.js")


# HTML-ските ключове се проверяват по-горе, но модулите викат t('...') и от кода —
# сгрешен ключ там също стига до ученика като суров текст, само че по-рядко се вижда.
def test_every_key_used_in_js_exists(i18n):
    bg = _dict_keys(i18n, "bg")
    missing = {}
    for js_file in _js_modules():
        if js_file == "i18n.js":
            continue  # тук ключовете се дефинират, не се ползват
        # a key ending in a dot is only the start of one, as in t('nav.' + view)
        used = {k for k in re.findall(r"\bt\('([a-zA-Z0-9._]+)'", _read(js_file)) if not k.endswith(".")}
        absent = sorted(used - bg)
        if absent:
            missing[js_file] = absent
    assert not missing, f"липсват преводи за ключове от кода: {missing}"


# Изброяването на файловете на ръка се разминава с папката: classes.js и theme.js
# стояха непроверени, защото списъкът не беше пипан, откакто ги има. Затова се чете
# от диска — нов модул влиза в проверката още щом се появи.
# sw.js работи в service worker и няма document, затова отпада.
def _js_modules():
    return sorted(
        f for f in os.listdir(FRONTEND)
        if f.endswith(".js") and f != "sw.js"
    )


@pytest.mark.parametrize("js_file", _js_modules())
def test_element_ids_referenced_by_js_exist(html, js_file):
    src = _read(js_file)
    # A screen that draws its own markup (crew.js) declares its ids in it, and
    # messages.js draws beside that screen, so it may name those as well.
    drawn = src + (_read("crew.js") + _read("holds-fx.js") if js_file == "messages.js" else "")
    ids_in_html = set(re.findall(r'id="([^"]+)"', html)) | set(re.findall(r'id="([^"$]+)"', drawn)) | set(
        re.findall(r"\.id = '([^']+)'", drawn))
    referenced = set(re.findall(r"\$\('([^']+)'\)", src)) | set(
        re.findall(r"getElementById\('([^']+)'\)", src)
    )
    missing = sorted(referenced - ids_in_html)
    assert not missing, f"{js_file} сочи към несъществуващи елементи: {missing}"


def test_service_worker_caches_every_local_script(html):
    sw = _read("sw.js")
    cached = set(re.findall(r"'\./([^']+)'", sw))
    scripts = set(re.findall(r'<script src="(?!http)([^"]+)"', html))
    missing = sorted(scripts - cached)
    assert not missing, f"липсват в кеша на service worker-а: {missing}"


def test_service_worker_shell_files_all_exist():
    sw = _read("sw.js")
    for entry in re.findall(r"'\./([^']+)'", sw):
        if entry:
            assert os.path.isfile(os.path.join(FRONTEND, entry)), f"липсва файл: {entry}"


def test_manifest_icons_exist():
    import json
    manifest = json.loads(_read("manifest.json"))
    for icon in manifest["icons"]:
        assert os.path.isfile(os.path.join(FRONTEND, icon["src"])), icon["src"]


def test_backend_url_is_only_defined_in_config():
    """Адресът на бекенда живее само в config.js — иначе локален тест остава забравен някъде."""
    offenders = []
    for name in os.listdir(FRONTEND):
        if not name.endswith(".js") or name == "config.js":
            continue
        src = _read(name)
        if "onrender.com" in src or "127.0.0.1" in src or "localhost" in src:
            offenders.append(name)
    assert not offenders, f"твърд адрес на бекенда в: {offenders}"


PRODUCTION_BACKEND = "https://my-project-0gyk.onrender.com"


def test_the_local_address_is_only_used_when_actually_running_locally():
    """Локалният адрес вече стои в config.js за постоянно — но зад проверка.

    Така никой не пипа файла на ръка и няма какво да се забрави върнато. Тестът
    пази точно това: стойността по подразбиране да е продукцията, а локалният
    адрес да се стига само през проверка на location.hostname. Махне ли някой
    проверката, изданието тръгва срещу изключен компютър.
    """
    src = _read("config.js")
    default = re.search(r"window\.CLIMBY_BACKEND\s*=\s*'([^']+)'", src)
    assert default and default.group(1) == PRODUCTION_BACKEND, (
        "първото присвояване в config.js трябва да е продукцията"
    )
    if "127.0.0.1" in src or "localhost" in src:
        assert "location.hostname" in src, (
            "config.js споменава локален адрес, но не проверява откъде е отворена страницата"
        )
        # локалният адрес не бива да е безусловен
        for line in src.splitlines():
            stripped = line.strip()
            if stripped.startswith("window.CLIMBY_BACKEND") and ("127.0.0.1" in stripped or "localhost" in stripped):
                raise AssertionError("локалният адрес се присвоява безусловно: " + stripped)


def test_the_csp_allows_the_local_backend_config_points_at():
    """Ако config.js сочи към localhost при разработка, правилото трябва да го пуска.

    Двете се разминаваха: подсказката казваше да се ползва 127.0.0.1, а CSP го
    отказваше. Тогава нищо не работи и нищо не обяснява защо.
    """
    html = _read("index.html")
    # Търси се в самото правило, а не в коментара над него — там думата
    # "connect-src" също се среща и мълчаливо подменяше проверката.
    tag = re.search(r'<meta http-equiv="Content-Security-Policy" content="(.*?)"', html, re.S)
    assert tag, "не намерих CSP meta в index.html"
    csp = re.search(r"connect-src([^;]*);", tag.group(1))
    assert csp, "не намерих connect-src в CSP"
    connect = csp.group(1)
    for origin in ("http://127.0.0.1:8000", "http://localhost:8000"):
        assert origin in connect, f"connect-src не пуска {origin}, а config.js го ползва локално"


def test_config_points_at_production():
    """Проверява самата стойност, не коментара над нея (там локалният адрес е нарочно)."""
    assignment = re.search(r"window\.CLIMBY_BACKEND\s*=\s*'([^']+)'", _read("config.js"))
    assert assignment, "не намерих window.CLIMBY_BACKEND в config.js"
    url = assignment.group(1)
    # Само "започва с https" пропускаше и адреса на друг сървър — например копие
    # за проба. Тестът е тук именно за да не тръгне издание срещу чужда база, а
    # това се познава само по целия адрес.
    assert url == PRODUCTION_BACKEND, (
        f"config.js сочи към {url}, а не към продукцията {PRODUCTION_BACKEND}"
    )


def _our_modules():
    """Модулите, писани в този проект: `const X = (() => {` на най-горно ниво."""
    found = {}
    for name in sorted(os.listdir(FRONTEND)):
        if not name.endswith(".js"):
            continue
        for match in re.finditer(r"^const ([A-Z]\w*) = \(\(\) => \{", _read(name), re.MULTILINE):
            found[match.group(1)] = name
    return found


def test_modules_read_through_window_are_actually_put_on_window():
    """`const X = ...` на най-горно ниво НЕ става window.X — а кодът разчиташе, че става.

    Това мълчи по най-лошия начин: `window.Auth && Auth.isLoggedIn()` просто
    решава, че никой не е влязъл, и продължава. Заради него фокус сесиите не се
    записваха на нито един влязъл ученик, а менюто не скриваше чуждите роли.
    Нищо не гърми, нищо не се вижда в конзолата.
    """
    modules = _our_modules()
    assert "Auth" in modules, "не намерих модулите — проверката е безполезна"

    sources = {name: _read(name) for name in os.listdir(FRONTEND) if name.endswith(".js")}
    everything = "\n".join(sources.values())

    missing = []
    for module, own_file in modules.items():
        if not re.search(rf"\bwindow\.{module}\b(?!\s*=)", everything):
            continue  # никой не го чете през window — няма какво да се чупи
        if f"window.{module} = {module};" not in sources[own_file]:
            missing.append(f"{module} ({own_file})")

    assert not missing, (
        "четат се през window, но никога не се слагат на window: " + ", ".join(missing)
    )


# ---------------------------------------------------------------------------
# phone_page.html — визьорът на телефона
#
# Страницата не се вижда от нито един друг тест: test_devices.py говори с API-то,
# а тукашните проверки дотук гледат frontend/. Тя обаче е единственият екран,
# който детето вижда на телефона си, и се сервира от сървъра — счупи ли се, няма
# как да се забележи от компютъра.
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def phone_page():
    with open(os.path.join(os.path.dirname(__file__), "phone_page.html"), encoding="utf-8") as f:
        return f.read()


def test_phone_page_keeps_a_way_to_shoot_without_the_in_page_camera(phone_page):
    """Отказан достъп до камерата не бива да е задънена улица.

    Визьорът иска разрешение, а разрешение се отказва — от самия човек, от
    настройка на браузъра, от служебен телефон. Ако тогава остане само визьор,
    екранът показва празно място и нито един начин да се снима.
    """
    assert 'id="shot"' in phone_page, "резервното поле за файл е махнато"
    assert 'capture="environment"' in phone_page, "резервният път вече не вика камерата на телефона"
    assert "useFallback" in phone_page, "няма преминаване към резервния път"


def test_phone_page_stops_the_camera_when_it_is_not_looking(phone_page):
    """Камерата да не работи в джоба.

    Телефонът се заключва и прибира далеч по-често, отколкото страницата се
    затваря. Останел ли потокът жив, лампичката до камерата свети, а батерията
    се топи, докато никой не гледа.
    """
    for hook in ("visibilitychange", "pagehide", "stopCamera"):
        assert hook in phone_page, f"липсва {hook} — камерата остава пусната"


def test_phone_page_asks_for_a_big_frame(phone_page):
    """Визьорът вече струва качество — да не струва и размер.

    Кадърът от видеопоток е без обработката, която телефонът прави на истинската
    снимка. Дребният печатен текст е първото, което се губи, затова искаме
    възможно най-едрия кадър — и то с ideal, за да даде телефонът каквото има,
    вместо да откаже изобщо.
    """
    assert "width: { ideal: 2560 }" in phone_page
    assert "exact:" not in phone_page, "exact отказва камерата вместо да ѝ поиска по-малко"


def test_phone_page_has_one_place_that_encodes_a_frame(phone_page):
    """Визьорът и файлът да минават през едно кодиране.

    Два почти еднакви екземпляра се разминават тихо: единият получава нов таван
    за размера, другият остава със стария, и разликата се вижда чак когато
    сървърът откаже по-голямата снимка.
    """
    assert phone_page.count("function encodeCanvas") == 1
    assert phone_page.count("toDataURL") == 1, "кодира се на повече от едно място"


def test_phone_page_still_loads_nothing_from_outside(phone_page):
    """Един файл, нула външни заявки — това е причината да се отваря на слаб Wi-Fi."""
    assert "https://" not in phone_page.split("<style>")[1], "външен адрес в страницата"
    assert "<script src" not in phone_page, "външен скрипт в страницата"


def test_phone_page_does_not_use_the_dollar_helper_before_it_exists(phone_page):
    """`$` е var, не функция-декларация — преди присвояването си е undefined.

    Извикана по-рано, тя хвърля TypeError още при вдигането на страницата и
    екранът остава завинаги на „Зареждане…". Нищо друго не хваща това: файлът
    е синтактично редовен, тестовете на API-то минават, а грешката се вижда
    само в конзолата на телефона — където никой не гледа.
    """
    marker = "var $ = function"
    assert marker in phone_page, "помощникът $ е преименуван — проверката трябва да се обнови"
    before = phone_page[:phone_page.index(marker)]
    # интересува ни само скриптът, не и разметката отгоре
    script_start = before.index("<script>")
    early = [line.strip() for line in before[script_start:].splitlines() if "$('" in line]
    assert not early, "\n".join(["$ се вика, преди да съществува:"] + early)


def test_phone_page_never_leaves_a_promise_rejection_unhandled(phone_page):
    """applyConstraints не хвърля, а връща отхвърлено обещание.

    try/catch около него не хваща нищо, а всеки апарат без непрекъснат фокус
    или без лампа оставя необработено отхвърляне при всяко пускане на камерата.
    """
    for line in phone_page.splitlines():
        if "applyConstraints" in line:
            assert "Promise.resolve" in line or ".catch" in line or "return" in line, (
                "applyConstraints без .catch: " + line.strip()
            )


# Имена на екрани, които вече не съществуват. Ключовете в i18n.js още се казват
# checklist.* и history.* — това са вътрешни имена и е нормално. Но текстът, който
# ЧОВЕКЪТ чете, не бива да сочи към екран, който го няма в менюто.
RETIRED_SCREEN_WORDS = [
    "чеклист", "Чеклист", "Семеен напредък", "Family progress", "Homework HQ",
    # The Teacher tab became ClimbAI. Its title was renamed; the strings that
    # *pointed at it* — an empty state, a settings hint — were missed twice,
    # which is exactly the failure this list exists to catch.
    "Teacher tab", "раздел Учител", "раздела „Учител", "focus camera", "фокус камерата",
]


def _translation_values(i18n_src):
    """Само стойностите, не ключовете."""
    out = []
    for line in i18n_src.splitlines():
        stripped = line.strip()
        if not stripped.startswith("'") or "':" not in stripped:
            continue
        value = stripped.split("':", 1)[1].strip().rstrip(",").strip()
        if len(value) >= 2 and value[0] in "'\"":
            out.append((stripped.split("'")[1], value[1:-1]))
    return out


def test_no_text_points_at_a_screen_that_was_renamed(i18n):
    """Преименуването на менюто остави текстове, сочещи към старите имена.

    Екранът за вход казваше "пазим чеклиста и историята ти", а такива екрани вече
    няма — казват се Маршрут и Изкачени. Едно от съобщенията пък пращаше към
    „Семейство", което не е съществувало и преди това.
    """
    offenders = []
    for key, value in _translation_values(i18n):
        for word in RETIRED_SCREEN_WORDS:
            if word in value:
                offenders.append(f"{key}: …{word}…")
    assert not offenders, "текст сочи към преименуван екран: " + "; ".join(offenders[:6])


def test_every_google_string_exists_in_both_languages():
    """A key in one language and missing from the other is a blank on screen."""
    source = _read("i18n.js")
    for key in ("auth.or", "auth.google", "auth.googleFailed", "auth.roleTitle",
                "auth.roleStudent", "auth.roleParent", "auth.roleTeacher"):
        assert source.count(f"'{key}'") >= 2, f"{key} is missing from a language"


def test_the_google_button_exists_and_is_wired():
    html = _read("index.html")
    js = _read("auth.js")
    assert 'id="googleSignIn"' in html
    assert "googleSignIn" in js, "the button exists but nothing listens to it"


def test_a_sign_in_the_app_did_not_ask_for_is_ignored():
    """The nonce check is the only thing standing between a mailed climby:// link
    and a child's homework landing in a stranger's account."""
    js = _read("auth.js")
    assert "climby-oauth-nonce" in js
    assert "payload.nonce !== await nonceHash(expected)" in js, "the deep link is accepted unchecked"


def test_the_sign_in_nonce_is_not_guessable():
    """Math.random() is predictable, and this value is a security token.

    It is the only thing stopping a mailed climby:// link from signing a child's
    app into someone else's account, so it must come from the browser's real
    random source and not from a generator whose next output can be derived from
    its previous ones.
    """
    js = _read("auth.js")
    nonce_block = js[js.index("function startGoogle"):js.index("function receiveDesktopSignIn")]
    # A CALL, not the word: the comment there explains why it is not used.
    assert "Math.random(" not in nonce_block, "the nonce is guessable"
    assert "crypto.getRandomValues" in nonce_block


def test_the_google_button_starts_hidden():
    """It is revealed only after the server says the flow exists here.

    Shipped before the credentials are set, a permanently visible button teaches
    people that Climby is broken rather than that a feature is off.
    """
    html = _read("index.html")
    js = _read("auth.js")
    block = html[html.index('id="googleBlock"'):]
    assert 'class="hidden"' in block[:80], "the block is not hidden to begin with"
    assert "/auth/providers" in js, "nothing ever asks whether it is available"


def test_the_opening_is_welcome_then_menu_then_a_way_past():
    """One screen, in this order, for everyone who is signed out, and the way
    past it is said in words on every step instead of a cross in a corner."""
    html, js = _read("index.html"), _read("auth.js")
    gate = html[html.index('id="entryGate"'):html.index('id="settingsOverlay"')]
    order = [gate.index(f'id="{i}"') for i in ("welcomeTitle", "welcomeStart", "welcomeLogin", "welcomeGoogle", "welcomeGuest")]
    assert order == sorted(order)
    assert "entryGateClose" not in html + js
    assert gate.count("Continue without signing up") == 2      # the welcome, and under the forms
    for button in ("welcomeGuest", "entrySkip"):
        assert f"$('{button}').addEventListener('click', skipEntryGate)" in js
    # signing out, and coming back signed out, lead here and not to a bare form
    assert "showForm(isKnown()" not in js
    assert "showForm('welcome')" in js[js.index("function resetFormsOnLogout"):js.index("function init")]
    # at the role question the person is already signed in: nothing to skip
    role = js[js.index("function showRoleChoice"):js.index("function chooseRole")]
    assert "$('entrySkip').classList.add('hidden')" in role


def test_the_role_question_is_asked_where_it_can_be_seen():
    """#roleForm lives inside #entryGate, and signing in closes that gate.

    Showing the form without re-opening the gate asks the question into a hidden
    overlay: every Google account would silently keep the student default, which
    is precisely what this screen exists to prevent.
    """
    js = _read("auth.js")
    block = js[js.index("function showRoleChoice"):js.index("function chooseRole")]
    assert "showEntryGate()" in block, "the role screen is shown inside a closed gate"


def test_the_google_button_is_only_offered_where_it_can_finish():
    """Only the desktop shell can catch climby://auth.

    In a browser the flow reaches the callback and stops: the token has nowhere
    to go. A button that looks like it works and does not is worse than none.
    """
    js = _read("auth.js")
    block = js[js.index("function revealGoogleIfAvailable"):js.index("function startGoogle")]
    assert "CLIMBY_DESKTOP" in block, "the button would show in a browser too"


def test_read_aloud_strings_exist_in_both_languages():
    source = _read("i18n.js")
    for key in ("tutor.readAloud", "tutor.stopReading"):
        assert source.count(f"'{key}'") >= 2, f"{key} is missing from a language"


def test_read_aloud_is_attached_after_maths_is_rendered():
    """Attached after KaTeX, so what is read is what is on screen.

    And never innerText: KaTeX renders every formula twice, a hidden MathML copy
    and the visible one, so innerText would speak each equation twice.
    """
    speak = _read("speak.js")
    assert "Speak.attach(target" in _read("answer.js")
    for screen, drawn in (("tutor.js", "show(data.answer, target, took)"), ("chat.js", "show(data.answer, theirs, took)")):
        js = _read(screen)
        assert "renderMathInElement(el" in js
        assert js.index(drawn) < js.index("Answer.finish(t", js.index(drawn)), screen
    # The property, not the word: the comment in speak.js names innerText to say why not.
    assert ".katex-mathml" in speak and ".innerText" not in speak


def test_past_paper_strings_exist_in_both_languages():
    source = _read("i18n.js")
    for key in ("entry.paperTitle", "papers.title", "papers.page", "papers.errPaper"):
        assert source.count(f"'{key}'") >= 2, f"{key} is missing from a language"


def test_the_paper_picker_is_a_sibling_of_the_entry_stage():
    """It replaces the entry cards while open. Nested inside them, hiding the
    stage hides the picker with it — which is exactly what happened first."""
    html = _read("index.html")
    a = html.index('id="entryStage"'); b = html.index('id="paperPicker"')
    between = html[a:b]
    assert between.count("<div") == between.count("</div>"), "the picker is inside the entry stage"


def test_preference_strings_exist_in_both_languages():
    source = _read("i18n.js")
    for key in ("settings.text", "settings.reading", "settings.tutorMode", "settings.autoread", "settings.voice",
                "checklist.doneAll", "checklist.progress", "scanner.quickHint", "scanner.quickCheck"):
        assert source.count(f"'{key}'") >= 2, f"{key} is missing from a language"


def test_preferences_are_applied_before_first_paint():
    """prefs.js sets the data attributes at load, not on DOMContentLoaded — a
    large-text reader must not see the small layout flash first."""
    html = _read("index.html")
    assert html.index('<script src="prefs.js">') < html.index('<script src="i18n.js">')
    js = _read("prefs.js")
    assert "root.setAttribute('data-' + k, read(k))" in js


# ---------------------------------------------------------------------------
# The things every app has. Each of these was missing once, and each one broke
# quietly — the kind of gap nobody files a bug for, they just stop using it.
# ---------------------------------------------------------------------------


def test_every_new_script_is_cached_by_the_service_worker():
    """A script in index.html but not in sw.js is a script the app loses the
    moment it opens offline — the failure is invisible until there is no
    connection, which is precisely when it matters."""
    html = _read("index.html")
    sw = _read("sw.js")
    in_page = set(re.findall(r'<script src="([^":/]+\.js)"', html))
    for name in in_page:
        assert f"'./{name}'" in sw, f"{name} is loaded but not cached by the service worker"


def test_the_offline_bar_and_the_fast_failure_agree():
    """The bar tells the person; net.js stops the request. One without the
    other is either a lie on screen or a minute of silent waiting."""
    assert "navigator.onLine" in _read("offline.js")
    assert "navigator.onLine === false" in _read("net.js")


def test_connection_strings_exist_in_both_languages():
    source = _read("i18n.js")
    for key in ("net.offline", "net.offlineShort", "net.backOnline",
                "checklist.deleted", "checklist.undo",
                "answer.copy", "answer.copied",
                "auth.showPassword", "auth.hidePassword",
                "checklist.editHint", "checklist.saveEdit", "entry.pasteHint"):
        assert source.count(f"'{key}'") >= 2, f"{key} is missing from a language"


def test_deleting_a_task_offers_a_way_back():
    """No confirmation box, but no silent loss either: the toast carries the
    task's own text, subject and deadline, so Undo restores the same task."""
    js = _read("checklist.js")
    assert "Toast.show(window.t('checklist.deleted')" in js
    assert "addTask(t.text, t.subject, t.deadline)" in js


def test_the_chat_thread_is_kept_per_account():
    """A shared computer must not hand the next student the last one's
    conversation, so what is stored records whose it is and is checked on the
    way back in.

    Checking the name of the local variable is not enough: `saved.who !== who`
    reads the same whether `who` came from an account id or from the literal
    'guest' that gave every guest one identity. What matters is that the value
    can only be an account id, so the assertion is on owner() itself."""
    js = _read("chat.js")
    owner = js[js.index("const owner = ()"):]
    owner = owner[:owner.index("};") + 2]
    assert "Auth.getUser()" in owner
    assert "(u && u.id) ? String(u.id) : null" in owner, (
        "the stored identity must be an account id or nothing at all"
    )
    # the chats are stored under the account's own key, and the single thread
    # kept before them is only taken over by the account that wrote it
    assert "localStorage.getItem(CHATS_PREFIX + who)" in js
    assert "localStorage.setItem(CHATS_PREFIX + who," in js
    assert "old.who === who" in js


def test_the_thread_is_thrown_away_only_on_purpose():
    """Two things may throw a thread away, and both are a decision by the
    student: the "new chat" button, and a deliberate "Log out" click — in a
    school that button means the computer is being handed over, so the
    conversation goes too.

    Nothing else may. Signing in and out swaps whose thread is shown and the
    handler is `clearView(); restore();`, so a deletion anywhere on that path
    fires for a token quietly expiring into logout(false) as well, and takes a
    conversation from a student still sitting there. That is why the sign-out
    clearing is gated on detail.showGate, which auth.js sets true only for the
    click, and why persist(), restore() and clearView() must not delete at all.

    This asserts where the removal is reached FROM, not merely that reset()
    reaches it. The first version of this test checked reset() and clearView()
    only, and passed for a day while persist() and restore() both deleted."""
    js = _read("chat.js")

    forget = js[js.index("function forgetThread(who)"):]
    forget = forget[:forget.index("\n  }")]
    assert "removeItem(CHATS_PREFIX + who)" in forget

    # "New chat" puts the chat away now; it no longer deletes it. A chat goes
    # only by its own ✕ (removeThread) or a deliberate log out.
    reset = js[js.index("function reset()"):]
    reset = reset[:reset.index("\n  }")]
    assert "forgetThread" not in reset and "removeItem" not in reset

    after = js.index("function forgetThread(who)")
    after = js.index("\n  }", after) + 4
    body = js[after:]
    callers = []
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("//") or stripped.startswith("*"):
            continue
        # the chats' own key; the old single thread is only removed by load()
        # after it has been copied into the chats (checked below)
        if "forgetThread(" in stripped or "removeItem(CHATS_PREFIX" in stripped:
            callers.append(stripped)
    migrate = js[js.index("function load()"):]
    migrate = migrate[:migrate.index("return s;")]
    assert migrate.index("s.chats.unshift(") < migrate.index("localStorage.removeItem(THREAD_KEY)")
    assert callers == ["if (e && e.detail && e.detail.showGate) forgetThread(shownFor);"], (
        "chats are thrown away from somewhere that is not a deliberate "
        "choice by the student: %r" % (callers,)
    )

    # the sign-out clearing must stay gated: ungated, it also fires on a 401
    handler = js[js.index("'climby:auth-changed'"):]
    handler = handler[:handler.index("\n    });")]
    assert "detail.showGate" in handler, (
        "the sign-out clearing is no longer gated on an explicit log out, so a "
        "silent token expiry now deletes the conversation again"
    )

    for name in ("function persist()", "function restore()", "function clearView()"):
        fn = js[js.index(name):]
        fn = fn[:fn.index("\n  }")]
        assert "forgetThread" not in fn and "removeItem" not in fn, (
            f"{name} deletes the thread; it runs with no user on the way OUT "
            f"of an account, so it would delete that account's conversation"
        )


def test_back_goes_to_the_previous_screen():
    """Every view leaves a history entry, and popstate puts the one behind it
    back — otherwise the back button/gesture drops out of the app entirely."""
    js = _read("nav.js")
    assert "history.pushState({ view, depth: depth + 1 }" in js
    assert "'popstate'" in js
    # a view that no longer exists must not open a blank screen
    assert "knownView(view)" in js


def test_a_picture_can_arrive_by_paste_or_by_drop():
    js = _read("scanner.js")
    for wiring in ("'paste'", "'drop'", "'dragenter'"):
        assert wiring in js, f"{wiring} is not wired"
    # typing in a field must keep its own paste
    assert "TEXTAREA" in js


def test_the_window_remembers_where_it_was():
    path = os.path.join(os.path.dirname(__file__), "desktop", "main.js")
    with open(path, encoding="utf-8") as f:
        js = f.read()
    assert "window-bounds.json" in js
    # a window restored onto a screen that is gone is a window you cannot find
    assert "getAllDisplays" in js
    # and Windows has no paste without a right-click menu
    assert "'context-menu'" in js


def test_open_panels_keep_the_keyboard_inside_them():
    """Tab used to walk out of Settings and down the page behind it. The trap
    loops at both ends, and closing hands focus back to whatever opened it —
    never to document.body, which is the same drop under another name."""
    js = _read("dialog.js")
    assert "e.shiftKey" in js and "last.focus()" in js and "first.focus()" in js
    assert "back !== document.body" in js
    # the panels are found by the one thing they all do: drop the hidden class
    assert "MutationObserver" in js and "attributeFilter: ['class']" in js


def test_the_settings_panel_says_what_it_is():
    html = _read("index.html")
    card = html[html.index('id="settingsOverlay"'):]
    card = card[:card.index("</h2>")]
    assert 'role="dialog"' in card
    assert 'aria-labelledby="settingsTitle"' in card and 'id="settingsTitle"' in card


# ---------------------------------------------------------------------------
# What the review of d3306ae found. Each of these shipped and had to be undone.
# ---------------------------------------------------------------------------


def test_the_copied_answer_keeps_its_line_breaks():
    """innerText on a detached clone is not the rendered text — the node was
    never laid out, so it falls back to textContent and a stepped answer pastes
    as one run-on line wearing the HTML source's indentation."""
    js = _read("copy.js")
    assert ".innerText" not in js, "innerText on a detached node does not do what it looks like"
    assert "textContent" in js and "BLOCKS" in js
    assert "querySelectorAll('li')" in js, "a list without its markers reads as loose sentences"


def test_the_copy_button_makes_room_for_itself():
    """It shares the corner with the read-aloud button, which Speak.attach
    declines to add when the system has no voice for the language. Which of the
    two cases it is has to be asked of the element, not assumed."""
    css = _read("style.css")
    assert ".answer:has(.speak-btn) .copy-btn" in css
    assert ".chat-ai .copy-btn" in css, "a chat bubble reserves a smaller strip than a card"
    assert ".chat-ai:has(.copy-btn):has(.speak-btn)" in css, "two buttons need more padding than one"


def test_a_restored_answer_has_both_buttons():
    """Otherwise the top half of a reopened thread looks unlike the bottom
    half, and the read-every-answer preference has nothing to bind to."""
    js = _read("chat.js")
    restore = js[js.index("function restore()"):]
    restore = restore[:restore.index("\n  }")]
    assert "draw(history)" in restore
    draw = js[js.index("function draw(turns)"):]
    draw = draw[:draw.index("\n  }")]
    assert "Answer.finish(el" in draw and "quiet: true" in draw
    finish = _read("answer.js")
    finish = finish[finish.index("function finish("):]
    finish = finish[:finish.index("\n  }")]
    assert "Speak.attach" in finish and "Copy.attach" in finish


def test_only_a_file_drop_is_cancelled():
    """A preventDefault on every drop at document level also cancelled dragging
    selected text into the chat box: the drop landed nowhere."""
    js = _read("scanner.js")
    drop = js[js.index("document.addEventListener('drop'"):]
    drop = drop[:drop.index("});")]
    assert "includes('Files')" in drop
    assert drop.index("includes('Files')") < drop.index("e.preventDefault()")


def test_a_failed_task_edit_keeps_the_form_standing():
    """showListError empties the whole list, which would take the open editor
    with it — and with it the text just retyped."""
    js = _read("checklist.js")
    editor = js[js.index("function openEditor"):js.index("function buildTaskItem")]
    assert "showListError" not in editor, "the editor must report its own failure, in place"
    assert "task-edit-error" in editor


def test_the_app_moving_itself_does_not_fill_the_back_button():
    """The tour walks six screens on its own. Back afterwards should return the
    person to where they were, not replay the tour backwards."""
    nav = _read("nav.js")
    assert "record = 'push'" in nav and "record === 'replace'" in nav
    for name in ("tour.js", "phone.js"):
        js = _read(name)
        for line in js.splitlines():
            if "Nav.activate(" in line:
                assert "'replace'" in line, f"{name}: {line.strip()} records a history entry nobody asked for"


def test_the_offline_bar_makes_room_for_itself():
    """It is fixed at the top. On a phone the one thing up there is .mobile-bar,
    which holds the only way into the navigation."""
    css = _read("style.css")
    assert "body.is-offline .app-shell" in css, "nothing moved aside for the bar"
    assert "body.is-offline .entry-gate" in css


def test_a_remembered_window_fits_the_screen_it_returns_to():
    """Remembered at 2560x1400 on an external monitor and reopened on a laptop,
    the window came back larger than the display with its bottom edge off the
    end of it."""
    path = os.path.join(os.path.dirname(__file__), "desktop", "main.js")
    with open(path, encoding="utf-8") as f:
        js = f.read()
    remembered = js[js.index("function rememberedBounds()"):js.index("function createWindow()")]
    assert "Math.min(b.width, area.width)" in remembered
    assert "Math.min(b.height, area.height)" in remembered


def test_both_screens_say_which_one_they_are():
    """The chat and the photo tutor post to the same endpoint. Without this the
    server cannot tell them apart, and the chat inherits the photo rules."""
    assert "surface: 'chat'" in _read("chat.js")
    assert "surface: 'tutor'" in _read("tutor.js")


# Everything the tutor is told the app contains. The map is prose, but it
# quotes the app's own labels verbatim, which is what makes it checkable — and
# is also better for the student, who is then told the exact words on screen.
_MAP_MUST_NAME = [
    # the screens
    "nav.home", "nav.tutor", "nav.checklist", "nav.history", "nav.focus", "nav.classes", "nav.family", "nav.crew",
    "nav.week", "nav.myclasses",
    # the ways into ClimbAI
    "entry.cameraTitle", "entry.phoneTitle", "entry.paperTitle",
    # every row of Settings
    "settings.secAppearance", "settings.language", "settings.theme", "settings.text",
    "settings.reading", "settings.secTutor", "settings.tutorMode", "settings.autoread",
    "settings.voice", "settings.secApp", "settings.tour", "settings.version",
    "settings.checkUpdates", "settings.devicesTitle", "settings.secAccount",
    "settings.profileTitle", "account.passwordTitle", "account.exportTitle",
    "account.deleteTitle",
]


def _app_map_halves():
    path = os.path.join(os.path.dirname(__file__), "prompts.py")
    with open(path, encoding="utf-8") as f:
        server_src = f.read()
    app_map = server_src[server_src.index("APP_MAP = {"):server_src.index("SURFACE = {")]
    return {
        "en": app_map[app_map.index('"en": """'):app_map.index('"bg": """')],
        "bg": app_map[app_map.index('"bg": """'):],
    }


def _dict_block(i18n_src, lang):
    return i18n_src[i18n_src.index(f"{lang}: {{"):]


def test_the_tutor_knows_every_screen_and_setting_the_app_has():
    """A map written by hand goes stale the moment the app moves, and it did:
    within one day it still described a Motion setting that had been deleted,
    still counted four ways into ClimbAI after one was removed, and had never
    heard of the Voice picker added an hour earlier. A tutor confidently naming
    a menu row that does not exist is worse than one that says it doesn't know.

    Each language is checked separately. Searching the whole map at once let a
    rename pass unnoticed, because the Bulgarian lines carry English names in
    brackets and satisfied the search on their own."""
    i18n = _read("i18n.js")
    halves = _app_map_halves()
    assert len(halves["en"]) > 500 and len(halves["bg"]) > 500, "a language lost its map"

    for lang in ("en", "bg"):
        block = _dict_block(i18n, lang)
        for key in _MAP_MUST_NAME:
            m = re.search(r"'" + re.escape(key) + r"':\s*'([^']+)'", block)
            assert m, f"{key} is missing from the {lang} dictionary"
            label = m.group(1)
            assert label in halves[lang], (
                f"the {lang} half of APP_MAP in prompts.py never names {label!r} ({key}). "
                f"APP_MAP is generated from these strings — if the app changed, the map has "
                f"to be regenerated, or the tutor will describe an app that no longer exists."
            )


def test_the_map_names_no_setting_the_app_has_dropped():
    """The other direction. Motion was deleted from the app and stayed in the
    prompt, so the tutor would have told a student to go and change it."""
    halves = _app_map_halves()
    i18n = _read("i18n.js")
    for gone in ("Motion", "Движение", "Спокойно"):
        for lang in ("en", "bg"):
            assert gone not in halves[lang], f"{gone!r} is in the {lang} map but gone from the app"
        assert gone not in i18n, f"{gone!r} is still in i18n.js"


def test_every_screen_in_the_html_is_on_the_list_the_map_is_checked_against():
    """_MAP_MUST_NAME is hand-kept, so it needs its own guard: add a screen to
    index.html and this fails until the list — and through it the map — knows."""
    html = _read("index.html")
    views = set(re.findall(r'id="view-([a-z]+)"', html))
    i18n = _read("i18n.js")
    for view in sorted(views):
        if not re.search(r"'nav\." + view + r"':", i18n):
            continue        # a screen with no menu entry of its own
        assert f"nav.{view}" in _MAP_MUST_NAME, (
            f"the {view} screen exists but nothing checks that the tutor knows about it — "
            f"add 'nav.{view}' to _MAP_MUST_NAME"
        )


def test_a_chosen_preference_is_visible_as_well_as_announced():
    """apply() set aria-pressed, which a screen reader hears, but never the
    .active class, which is what the CSS highlights. So five rows never showed
    their own value and pressing one looked like pressing a dead button."""
    js = _read("prefs.js")
    assert "classList.toggle('active', active)" in js
    assert "select[data-pref]" in js, "a dropdown reports itself with change, not click"


def test_the_quiz_marks_the_answer_you_picked():
    """The picked grade uses the theme's paired foreground and accent tokens."""
    css = _read("style.css")
    assert ".quiz-grade.is-picked, #quizHeard .chat-starter.is-picked { background: var(--accent); border-color: var(--accent); color: var(--on-accent); }" in css


def test_no_accent_surface_hardcodes_its_text_colour():
    """Theme-specific accent surfaces must not use a fixed foreground color."""
    css = _read("style.css")
    lines = css.split("\n")
    for i, line in enumerate(lines):
        if "background: var(--accent)" not in line:
            continue
        start = i
        while start > 0 and "{" not in lines[start]:
            start -= 1
        end = i
        while end < len(lines) - 1 and "}" not in lines[end]:
            end += 1
        block = "\n".join(lines[start:end + 1])
        for colour in re.findall(r"(?<!-)color:\s*([^;]+);", block):
            c = colour.strip().lower()
            assert not (c.startswith("#f") or c == "white"), (
                f"{lines[start].split('{')[0].strip()} writes {c} on the accent — "
                f"use var(--on-accent), which flips with the theme"
            )


def test_github_style_theme_defaults_dark_and_keeps_light_mode():
    css = _read("style.css")
    theme = _read("theme.js")
    html = _read("index.html")
    # Everyone who has not picked a theme starts on Midnight (Dec 2026, the
    # owner's decision; Nov 2026 had tried the device's own setting).
    assert "return BY_ID[saved] ? saved : 'midnight';" in theme
    assert "{ id: 'midnight', base: 'dark' }" in theme
    assert "--bg: #0d1117;" in css and "--accent: #8957e5;" in css
    assert '[data-theme="light"] {' in css and "--accent: #8250df;" in css
    assert 'data-theme-mode="light"' in html and 'data-theme-mode="dark"' in html
    # the window chrome follows the page colour of whatever theme is on
    assert "meta[name=\"theme-color\"]" in theme and "getPropertyValue('--bg')" in theme
    # the 1.0.24 flat look is the default; glow and the background logo are opt-in
    assert "bg: 'glow'," in theme and "watermark: 'off'," in theme


def test_brand_assets_are_used_on_app_and_public_surfaces():
    html = _read("index.html")
    with open(os.path.join(os.path.dirname(__file__), "site", "index.html"), encoding="utf-8") as f:
        site = f.read()
    # UI-03: the page shows small copies of the same mark; logo.png stays as their source
    assert 'src="logo-128.webp"' in html and 'src="logo-256.webp"' in html
    for name in ("logo-128.webp", "logo-256.webp"):
        assert os.path.getsize(os.path.join(FRONTEND, name)) < 20_000, f"{name} is no longer small"
    assert 'src="climby.png"' in site and 'content="climby-dark.jpg"' in site
    assert os.path.isfile(os.path.join(os.path.dirname(__file__), "site", "climby-dark.jpg"))
    assert os.path.isfile(os.path.join(os.path.dirname(__file__), "desktop", "build", "icon.ico"))
    for name in ("logo-icon.png", "logo.png", "logo-favicon.png", "icon-192.png", "icon-512.png"):
        assert os.path.isfile(os.path.join(FRONTEND, name)), f"missing branded asset {name}"


def test_every_password_field_gets_its_own_wrapper():
    """The sign-in form gives each input a .field of its own; the Settings form
    holds two inputs and a button in one <form>. Hanging the button on
    input.parentElement put both eyes in the middle of that form."""
    js = _read("password-eye.js")
    assert "eye-wrap" in js
    assert "querySelectorAll('input, textarea, select').length === 1" in js


def test_a_voice_can_be_heard_before_it_is_chosen():
    js = _read("voices.js")
    assert "SpeechSynthesisUtterance" in js
    assert "climby-voice-" in js, "the choice is kept per language"
    assert "rank" in js, "with no choice made, the best voice should win, not the first"
    # and speak.js must actually ask
    assert "Voices.chosen(prefix)" in _read("speak.js")


def test_a_language_with_no_voice_says_so():
    """Bulgarian has no voice on a stock Windows. Before this the read-aloud
    button simply never appeared and nothing anywhere explained why."""
    js = _read("voices.js")
    assert "voice.noneTitle" in js and "voice.noneBody" in js
    source = _read("i18n.js")
    for key in ("voice.noneTitle", "voice.noneBody", "voice.test", "settings.voice"):
        assert source.count(f"'{key}'") >= 2, f"{key} is missing from a language"


def test_the_delete_button_looks_like_what_it_does():
    html = _read("index.html")
    assert 'id="accountDeleteBtn" class="btn-danger-outline"' in html
    i18n = _read("i18n.js")
    assert "'account.deleteBtn': 'Delete my account'" in i18n, "the ellipsis should be gone"
    assert "\u2026" not in i18n[i18n.index("'account.deleteBtn'"):i18n.index("'account.deleteBtn'") + 60]


def test_deleting_the_account_still_asks_for_the_password():
    """The red styling is a warning, not the safeguard. The safeguard is this."""
    js = _read("account.js")
    assert "accountDeletePw" in js
    assert "password:" in js


def test_settings_fills_the_screen():
    css = _read("style.css")
    assert "#settingsOverlay .settings-card" in css
    assert "height: 100dvh" in css
    # and the control sits beside its label, not under it
    assert "#settingsOverlay .settings-row > .settings-control" in css
    assert "grid-column: 2; grid-row: 1;" in css


def test_family_and_class_are_sections_inside_settings_with_role_visibility():
    html = _read("index.html")
    sidebar = html[html.index('<nav class="side-nav">'):html.index("</nav>", html.index('<nav class="side-nav">'))]
    assert 'data-view="family"' not in sidebar
    assert 'data-view="classes"' not in sidebar
    # not screens of their own any more: sections of Settings, for the student's half
    assert 'id="view-family"' not in html and 'id="view-classes"' not in html
    assert '<section class="settings-group" id="setFamily" data-settings-role="student">' in html
    assert '<section class="settings-group" id="setClass" data-settings-role="student">' in html
    # UI-16: the parent's and the teacher's halves are their own homes now
    week = html[html.index('<main id="view-week"'):html.index('</main>', html.index('<main id="view-week"'))]
    mine = html[html.index('<main id="view-myclasses"'):html.index('</main>', html.index('<main id="view-myclasses"'))]
    assert 'id="familyParentHalf"' in week and 'id="familyStudentHalf"' not in week
    assert 'id="teacherApp"' in mine and 'id="studentClassesApp"' not in mine
    assert '<div class="nav-group" data-role="parent">' in sidebar and 'data-view="week"' in sidebar
    assert '<div class="nav-group" data-role="teacher">' in sidebar and 'data-view="myclasses"' in sidebar
    nav = _read("nav.js")
    assert "HOMES = { parent: 'week', teacher: 'myclasses' }" in nav
    assert "role() || 'guest'" in nav, "a guest must not see a role's own screen"
    assert 'data-settings-jump="setFamily"' in html and 'data-settings-jump="setClass"' in html
    # the account comes first
    main = html[html.index('<div class="settings-main">'):]
    assert main.index('id="accountRows"') < main.index('id="setAppearance"')
    settings = _read("settings.js")
    assert "updateSettingsAccess" in settings and "open: openSettings" in settings


def test_theme_selector_only_appears_in_settings():
    html = _read("index.html")
    assert html.count('data-theme-mode=') == 3
    assert html.index('data-theme-mode="auto"') > html.index('id="settingsOverlay"')


def test_voice_picker_uses_separate_keyboard_accessible_preview_and_choice_controls():
    js = _read("voices.js")
    assert "setAttribute('role', 'radiogroup')" in js
    assert "setAttribute('role', 'radio')" in js
    assert "ArrowDown" in js and "ArrowRight" in js
    assert "voice.pickerHint" in js or "settings.voice" in js


def test_the_motion_setting_is_gone_everywhere():
    """Left half-removed it would be a row that reads a preference nothing
    applies, or a preference applied by a row that no longer exists."""
    assert "data-pref=\"motion\"" not in _read("index.html")
    assert "motion:" not in _read("prefs.js")
    assert "'settings.motion'" not in _read("i18n.js")


def test_the_file_card_is_gone_but_the_file_input_stays():
    """Paste, drag-and-drop and the no-camera fallback all reach a picture
    through that input; removing it would stop three working things.

    The fourth "file" card stays gone (three ways in). What replaced it for
    keyboards and screen readers (A11Y-07) is one small "Choose a file"
    button in the paste line, and the camera card turning into a file picker
    where there is no camera."""
    html = _read("index.html")
    assert 'id="entryFileBtn"' not in html
    assert len(re.findall(r'<button id="entry\w+Btn" class="entry-choice[ "]', html)) == 3
    assert 'id="uploadInput"' in html
    assert 'id="entryChooseFile"' in html
    scanner = _read("scanner.js")
    assert "entryFileBtn" not in scanner, "a listener on a button that is gone"
    assert "$('entryChooseFile').addEventListener('click'" in scanner
    assert "dataset.mode === 'file'" in scanner


# ---------------------------------------------------------------------------
# The tutor offering homework to the Route.
# ---------------------------------------------------------------------------


def test_the_offer_is_a_suggestion_until_it_is_pressed():
    """Nothing may reach the Route on the tutor's say-so alone."""
    js = _read("suggest.js")
    render = js[js.index("function render("):js.index("const YES")]
    assert "Checklist.addTask(" not in render, "render must draw the card, not act on it"
    accept = js[js.index("async function accept("):js.index("async function undo(")]
    assert "Checklist.addTask(" in accept, "pressing the button is what adds it"


def test_waiting_phone_photos_go_before_the_scanner_asks_for_the_next():
    """Both listen for account-left on window, and listeners there run in the
    order they were added: phone.js adds its own while loading, scanner.js later."""
    phone = _read("phone.js")
    assert phone.index("'climby:account-left'") < phone.index("function init(")
    scanner = _read("scanner.js")
    assert scanner.index("'climby:account-left'") > scanner.index("function init(")


def test_adding_from_the_chat_can_be_undone():
    js = _read("suggest.js")
    assert "Checklist.removeTask(added.id)" in js, "by id: two tasks can have the same words"
    assert "Toast.show" in js and "checklist.undo" in js
    # and the Route actually offers that door
    checklist = _read("checklist.js")
    assert re.search(r"return { init, getPendingTasks, syncBadge, addTask, removeTask[,} ]", checklist)


def test_a_typed_yes_costs_no_ai_call():
    """The tutor already asked the question; sending "yes" back would buy an
    answer that says "done"."""
    chat = _read("chat.js")
    send = chat[chat.index("async function send()"):chat.index("function clearView()")]
    yes_branch = send[:send.index("setFlight({")]
    assert "Suggest.looksLikeYes(text)" in yes_branch
    assert "Suggest.acceptPending()" in yes_branch
    assert "return;" in yes_branch, "the yes path must not fall through to the tutor"


def test_a_yes_only_counts_while_something_is_on_offer():
    """Otherwise "ok" as a reply to an explanation would be swallowed instead
    of answered."""
    assert "Suggest.hasPending() && Suggest.looksLikeYes(text)" in _read("chat.js")


def test_yes_is_recognised_in_both_languages():
    js = _read("suggest.js")
    yes = js[js.index("const YES ="):js.index("function looksLikeYes")]
    for word in ("yes", "ok", "sure", "\u0434\u0430", "\u0434\u043e\u0431\u0440\u0435", "\u0434\u0430\u0432\u0430\u0439"):
        assert word in yes, f"{word!r} is not accepted as yes"


def test_a_new_chat_drops_any_standing_offer():
    js = _read("chat.js")
    clear = js[js.index("function clearView()"):js.index("function reset()")]
    assert "Suggest.clearPending()" in clear


def test_the_offer_strings_exist_in_both_languages():
    source = _read("i18n.js")
    for key in ("suggest.add", "suggest.added", "suggest.addedToast", "suggest.failed",
                "suggest.confirmOne", "suggest.confirmMany", "suggest.today", "suggest.tomorrow"):
        assert source.count(f"'{key}'") >= 2, f"{key} is missing from a language"


def test_the_add_button_escapes_the_global_button_rule():
    """`button { flex: 1; padding: 15px 18px }` is written for full-width
    buttons. An icon or inline button that does not reset it comes out stretched
    — or, as the password eye did, with a content box of zero width."""
    css = _read("style.css")
    rule = css[css.index(".suggest-add {"):css.index(".suggest-add:hover")]
    assert "flex: none" in rule and "width: auto" in rule and "padding:" in rule


def test_the_task_text_is_never_treated_as_markup():
    """It comes from the model, by way of the server. It is text."""
    js = _read("suggest.js")
    assert "title.textContent = task.text" in js
    assert "innerHTML = task" not in js


def test_the_scan_keeps_enough_quality_for_pencil():
    """Pencil on paper is a thin, low-contrast edge — the first thing JPEG
    spends its error budget on. Measured at 1568px on a real photo: 121 KB at
    0.82 against 187 KB at 0.92, with a 1.4 MB ceiling per image."""
    js = _read("scanner.js")
    m = re.search(r"const UPLOAD_QUALITY = ([0-9.]+);", js)
    assert m, "the upload quality is not where it was"
    assert float(m.group(1)) >= 0.9, "faint handwriting will not survive this"
    assert "const MAX_UPLOAD_DIM = 1568;" in js, "1568 is what the model resizes to anyway"


def test_the_task_card_is_neither_read_aloud_nor_copied():
    """Both extractors read the live bubble when the button is pressed, and by
    then the suggestion card is inside it. The card is interface, not answer:
    without this the voice read "Add to my Route" aloud, in the tutor's voice,
    and the clipboard took the task title and its date line along with it."""
    for name in ("speak.js", "copy.js"):
        js = _read(name)
        body = js[js.index("function textOf(el) {"):]
        body = body[:body.index("\n  }")]
        m = re.search(r"querySelectorAll\('([^']+)'\)[^\n]*\.remove\(\)", body)
        assert m, f"{name}: textOf no longer strips anything by selector"
        selector = m.group(1)
        assert ".suggest-list" in selector, f"{name} still reads the task card as content"
        assert "button" in selector, (
            f"{name} names button classes one by one; the next button added to an "
            f"answer would be read out. copy.js solved this generally — both should"
        )


def test_a_chat_answer_gets_its_speaker_once_the_voices_arrive():
    """The re-scan only ever looked at .answer, the card on the ClimbAI screen.
    A chat answer that arrived before the system's voices had loaded never got
    a speaker button at all."""
    js = _read("speak.js")
    assert ".answer:not(.hidden), .chat-ai" in js


def test_the_voice_rescue_repairs_every_answer_not_the_last_one():
    """It took cards[cards.length - 1]. #chatLog sits below #answer in the
    document, so one chat bubble was enough to stop the ClimbAI card — the case
    this handler was written for — being repaired at all. A restored thread
    holds up to twelve bubbles and only one was ever fixed."""
    js = _read("speak.js")
    # one repair, run when the computer's voices load and when the online
    # list arrives from the server
    rescue = js[js.index("const reattach = () => {"):]
    rescue = rescue[:rescue.index(chr(10) + "    };")]
    assert "synth.addEventListener('voiceschanged', reattach)" in js
    assert "addEventListener('climby:voices-online', reattach)" in js
    assert "cards.length - 1" not in rescue, "still repairing only one"
    assert "for (const el of" in rescue
    # a spinner and an error bubble are not answers
    assert "chat-thinking" in rescue and "chat-error" in rescue
    # and repairing a button is not the moment to start talking
    assert "{ silent: true }" in rescue


def test_repairing_a_button_does_not_start_reading():
    """With autoread on, the widened rescue would read last session's chat
    answer aloud at page load, from a panel that is still closed."""
    js = _read("speak.js")
    assert "if (!(opts && opts.silent) && window.Prefs" in js


# ---------------------------------------------------------------------------
# A focus session that outlives the screen it was started on.
# ---------------------------------------------------------------------------


def test_leaving_the_screen_no_longer_throws_the_session_away():
    """It called stopSession(true) — silent, which does not save. A student who
    opened the Route mid-session lost everything worked up to that point, and
    nothing anywhere said why."""
    js = _read("focus.js")
    handler = js[js.index("'climby:view-shown'"):]
    handler = handler[:handler.index("\n    });")]
    assert "stopSession" not in handler, "leaving the screen must not end the session"
    assert "suspendCamera()" in handler and "resumeCamera()" in handler


def test_the_camera_is_released_when_the_screen_is_not_showing():
    """A camera filming on a screen where nothing can be seen is the thing that
    would make a parent switch the whole feature off."""
    js = _read("focus.js")
    body = js[js.index("function suspendCamera()"):js.index("async function resumeCamera()")]
    assert "dropMedia(stream)" in body and "stopTracking()" in body
    assert "sessionStart = null" not in body, "the clock must keep running"
    # Leaving the screen does not pause the session: the owner asked for it to
    # keep running in the other menus, and the pause read as the timer
    # "just stopping". The face check carries on when the student comes back.
    assert "pauseForIdentityMismatch" not in body, "leaving the Focus screen must not pause the session"


def test_leaving_while_the_camera_is_still_opening_cancels_it():
    """stream is null for the second or two getUserMedia takes. Returning early
    on that left startId untouched, so the request finished, passed its own
    staleness check and opened the camera on a screen showing something else."""
    js = _read("focus.js")
    body = js[js.index("function suspendCamera()"):js.index("async function resumeCamera()")]
    bump = body.index("startId++")
    guard = body.index("if (!stream) return")
    assert bump < guard, (
        "suspendCamera returns before cancelling the in-flight camera request — "
        "navigating away mid-open leaves the camera running out of sight"
    )


def test_the_camera_is_asked_for_the_same_thing_in_both_places():
    """Two copies of the constraints would drift."""
    js = _read("focus.js")
    assert js.count("getUserMedia(CAMERA)") == 2
    assert "const CAMERA = {" in js


def test_face_verification_is_required_before_each_focus_session():
    html = _read("index.html")
    js = _read("focus.js")
    translations = _read("i18n.js")
    privacy = _read(os.path.join("..", "site", "privacy.html"))
    service_worker = _read("sw.js")

    assert 'class="focus-verify-notice"' in html
    assert 'id="focusVerifyToggle"' not in html
    assert "Изцяло по избор" not in html
    assert "same person continues the session" not in html
    assert 'id="focusStatus"' in html
    assert 'id="focusVerifyPaused" class="focus-verify-paused hidden" role="alert"' in html
    assert html.index('src="face-verification.js"') < html.index('src="focus.js"')
    assert "'./face-verification.js'" in service_worker
    assert "VERIFY_KEY" not in js
    assert "await enrollIdentity(video, attempt)" in js
    assert js.index("await enrollIdentity(video, attempt)") < js.index("sessionStart = Date.now();")
    assert "if (!recognitionReady)" in js
    assert "Optional face matching" not in privacy
    assert "If you want, turn on the check" not in translations
    assert "it's entirely optional" not in translations
    assert "verifyAndResume" in js and "checkIdentity(descriptor)" in js
    assert "referenceDescriptor.fill(0)" in js
    assert "FaceVerification.createMonitor(referenceDescriptor" in js
    assert "temporary reference in memory only for that session" in privacy
    assert "not liveness detection or secure identity authentication" in privacy
    for key in ("focus.verifyCancelled", "focus.verifyCameraNeeded", "focus.verifyPausedStatus"):
        assert translations.count(f"'{key}'") == 2, f"{key} must exist in both languages"


def test_desktop_update_check_has_visible_progress_and_results():
    html = _read("index.html")
    settings = _read("settings.js")
    assert 'id="settingsUpdateStatus"' in html and 'role="status" aria-live="polite"' in html
    assert "bridge.onUpdateStatus(receiveUpdateStatus)" in settings
    assert "bridge.checkForUpdates().then(result =>" in settings
    assert "settings.updateChecking" in settings and "settings.updateError" in settings


def test_loading_stays_in_context_and_backend_wake_uses_a_compact_notice():
    html = _read("index.html")
    net = _read("net.js")
    loading = _read("loading.js")
    service_worker = _read("sw.js")
    assert 'id="appLoading"' not in html
    assert 'id="netWakeStatus"' in html and 'aria-live="polite"' in html
    assert html.index('src="loading.js"') < html.index('src="net.js"')
    assert "'./loading.js'" in service_worker
    assert "window.Loading.begin(loadingKey, loadingVars)" in net
    assert "loading.end()" in net
    assert "SHOW_DELAY_MS" in loading and "MIN_VISIBLE_MS" in loading
    assert loading.count("climby:lang-changed") == 1
    assert "nextKey === 'net.waking'" in loading
    assert ".net-wake-status" in _read("style.css")


def test_climbai_video_loops_are_inline_and_respect_reduced_motion():
    html = _read("index.html")
    chat = _read("chat.js")
    tutor = _read("tutor.js")
    activity = _read("ai-activity.js")
    css = _read("style.css")
    service_worker = _read("sw.js")
    assert html.index('src="ai-activity.js"') < html.index('src="chat.js"')
    assert "AIActivity.create('thinking'" in chat
    assert "AIActivity.create('thinking'" in tutor
    assert "AIActivity.create('reading'" in tutor
    assert "video.loop = true" in activity and "video.muted = true" in activity
    assert "prefers-reduced-motion: reduce" in activity
    assert "mix-blend-mode: screen" in css
    assert "@media (prefers-reduced-motion: reduce)" in css
    assert "'./media/climbai-thinking.webm'" in service_worker
    assert "'./media/climbai-reading.webm'" in service_worker
    for asset in (
        "media/climbai-thinking.webm",
        "media/climbai-thinking-poster.jpg",
        "media/climbai-reading.webm",
        "media/climbai-reading-poster.jpg",
    ):
        assert (REPOSITORY / "frontend" / asset).is_file(), f"missing ClimbAI activity asset: {asset}"


def test_a_running_session_can_be_stopped_from_anywhere():
    html = _read("index.html")
    assert 'id="focusBadgeStop"' in html
    assert 'id="focusBadgeTime"' in html
    js = _read("focus.js")
    assert "focusBadgeStop" in js and "stopSession(false)" in js, "stopping must save, not discard"


def test_the_badge_clock_is_stopped_with_the_session():
    """An interval left running after the session ends is a leak that paints a
    clock for a session that is over."""
    js = _read("focus.js")
    assert "startBadgeClock()" in js and "stopBadgeClock()" in js
    stop = js[js.index("function stopSession("):]
    stop = stop[:stop.index("\n  }")]
    assert "stopBadgeClock()" in stop


def test_the_session_history_only_shows_what_is_really_stored():
    """Sessions keep a duration, a focus percentage and a time. Anything else on
    that screen would be invented, and a number a student cannot trust is worse
    than no number."""
    js = _read("sessions.js")
    assert "presence_pct" in js and "duration_seconds" in js and "created_at" in js
    # a session with the camera off says so rather than showing 0%
    assert "sessions.noCamera" in js
    assert "pct(session) === null" in js


def test_the_session_strings_exist_in_both_languages():
    source = _read("i18n.js")
    for key in ("sessions.title", "sessions.started", "sessions.ended", "sessions.lasted",
                "sessions.focus", "sessions.noCamera", "sessions.focusNote",
                "sessions.min", "sessions.hour", "sessions.hourMin",
                "sessions.today", "sessions.yesterday", "focus.stopAria"):
        assert source.count(f"'{key}'") >= 2, f"{key} is missing from a language"


def test_the_tutor_offers_more_than_exercises():
    """The kinds were named in one sentence, but every example under them was an
    exercise with a page number — and that is what the model anchored on."""
    path = os.path.join(os.path.dirname(__file__), "prompts.py")
    with open(path, encoding="utf-8") as f:
        server_src = f.read()
    offer = server_src[server_src.index("TASK_OFFER = {"):server_src.index("SOLVED_MARK = {")]
    for kind in ("Revise for", "Read chapter", "Write the essay", "Learn the poem",
                 "Bring squared paper", "Practise the piano"):
        assert kind in offer, f"no example of {kind!r} — the model will keep offering only exercises"
    for kind in ("\u0434\u0430 \u043f\u043e\u0432\u0442\u043e\u0440\u044f", "\u0421\u044a\u0447\u0438\u043d\u0435\u043d\u0438\u0435"):
        assert kind.lower() in offer.lower(), "the Bulgarian half needs its own examples"



# ------------------------------------------ the study relay and the 09-30 pass


def test_tutor_follow_ups_name_the_page_instead_of_resending_it():
    js = _read("tutor.js")
    assert "brief_id: withPages ? null : briefId" in js
    assert "images: withPages ? scannedImages : []" in js
    # the server lost the page: send the photographs once, carry on
    assert "res.status === 410" in js
    assert "Net.AI_READ_TIMEOUT_MS" in js and "AI_READ_TIMEOUT_MS" in _read("net.js")


def test_what_was_read_is_shown_and_the_solution_never_is():
    js = _read("tutor.js")
    assert "showRead(data.read)" in js
    # the worked solution stays on the server; nothing here reads or shows it
    assert "data.solution" not in js and "solution_text" not in js
    assert 'id="readPanel"' in _read("index.html")


def test_a_late_chat_answer_cannot_land_in_the_next_students_thread():
    js = _read("chat.js")
    assert "asked !== epoch" in js
    assert "epoch++" in js


def test_removing_access_asks_first():
    fam = _read("family.js")
    assert fam.count("InlineConfirm.wire(") == 2
    assert "InlineConfirm.wire" in _read("classes.js")
    assert "window.InlineConfirm" in _read("dialog.js")


def test_ai_helpers_send_the_account_token():
    assert "authHeader()" in _read("ai-planner.js")
    around_split = _read("checklist.js").split("'/plan/split'")[1][:400]
    assert "Authorization" in around_split


def test_secondary_buttons_have_a_style_of_their_own():
    css = _read("style.css")
    assert re.search(r"(?m)^\.btn-secondary \{[^}]*background: transparent", css)


def test_the_subject_filter_lives_in_the_route_not_the_window():
    html = _read("index.html")
    assert html.index('id="subjectBar"') < html.index('id="taskList"')
    assert "position: fixed" not in _read("subjects.css")


def test_a_guest_conversation_is_never_written_down():
    """owner() used to answer the literal string 'guest' for everyone not signed
    in, so every guest on a shared computer had the same identity: student A
    asked something and left, student B opened the app, and restore() matched
    'guest' against 'guest' and put A's conversation on B's screen. The comment
    above owner() names that as the thing it prevents, and it prevented it only
    for accounts. A guest has no account to tie a thread to, so nothing is
    stored for them at all."""
    js = _read("chat.js")
    owner = js[js.index("const owner = ()"):]
    owner = owner[:owner.index("};") + 2]
    assert "'guest'" not in owner, "a shared identity is not an identity"
    assert ": null" in owner

    # every read and write goes through load()/store(), which do nothing
    # without an account
    for name in ("function load()", "function store(s)"):
        fn = js[js.index(name):]
        fn = fn[:fn.index("\n  }")]
        assert "if (!who) return" in fn, (
            f"{name} still acts for a signed-out visitor"
        )
    for name in ("function persist()", "function restore()"):
        fn = js[js.index(name):]
        fn = fn[:fn.index("\n  }")]
        assert "load()" in fn
        # ...and returns without deleting: it also runs on the way OUT of an
        # account, where deleting took the leaving account's own conversation.
        assert "forgetThread" not in fn, f"{name} deletes somebody else's thread"


def test_the_screen_does_not_promise_more_privacy_than_the_server_keeps():
    """The help text on the photo screen told students the picture was
    "processed once and kept nowhere" and that Summited held "only" the question
    and the answer. The picture half is true — the image bytes are never
    written. The "only" was not: what the reader makes of the page is stored as
    a ProblemBrief so the cheap model can answer follow-ups without the page
    being read again.

    A sentence a child reads about their own data has to be the true one, and it
    has to stay true when the storage changes — hence the tie to the model
    rather than to a form of words. Both copies are checked: index.html carries
    the English inline as the pre-i18n default, so it is what a student reads
    before i18n.js runs, and all a student ever reads if it fails to load."""
    import models
    assert hasattr(models, "ProblemBrief"), (
        "if the brief is gone the promise can go back to being the simple one"
    )
    # Tied to the columns, not to the class: read_text was disclosed and
    # solution_text - a full worked solution to the child's homework, up to
    # 30000 characters, which account.py exports as "worked_solution" - was
    # not. The same omission as the one being fixed, one column over. A new
    # stored column fails here until the sentence has been looked at again.
    stored = {c.name for c in models.ProblemBrief.__table__.columns}
    assert stored == {"id", "user_id", "subject", "read_text", "solution_text", "created_at"}, (
        f"ProblemBrief stores something the help text was never checked against: {stored}"
    )

    bodies = re.findall(r"'tutor\.howBody': '(.*?)',\n", _read("i18n.js"))
    assert len(bodies) == 2, "one of the two languages has lost the help text"

    inline = re.search(r'<span data-i18n="tutor\.howBody">(.*?)</span>', _read("index.html"))
    assert inline, "the inline default for tutor.howBody is gone"
    assert inline.group(1) == bodies[1], (
        "index.html and i18n.js disagree about what is kept; the inline copy is "
        "what is on screen until i18n.js runs"
    )

    for body in bodies + [inline.group(1)]:
        # what it must not claim
        assert "kept nowhere" not in body
        assert "only what you asked" not in body
        assert u"\u043d\u0435 \u0441\u0435 \u043f\u0430\u0437\u0438 \u043d\u0438\u043a\u044a\u0434\u0435;" not in body
        assert u"\u0441\u0430\u043c\u043e \u043a\u0430\u043a\u0432\u043e \u0441\u0438 \u043f\u0438\u0442\u0430\u043b" not in body
        # and what it must: that the reading is written down, not only the Q and A
        assert "ClimbAI" in body, (
            "the sentence no longer says who read the page or that the reading is kept"
        )

    # and each language says a solution is kept too, in its own words
    assert "worked solution" in bodies[1], "the English text omits solution_text"
    assert u"\u0440\u0435\u0448\u0435\u043d\u0438\u0435" in bodies[0], "the Bulgarian text omits solution_text"



def test_the_climbai_star_keeps_its_own_colours():
    """The star in the menu, the corner button and the chat header is the
    picture itself — purple, lilac and highlight. 1.0.24 masked it into a flat
    one-colour silhouette and the owner wanted it back."""
    css = _read("style.css")
    html = _read("index.html")
    assert html.count("climbai-mark--color") >= 3
    block = css.split(".climbai-mark.climbai-mark--color,", 1)[1].split("}", 1)[0]
    assert "mask: none" in block and "url('climbai-mark.png" in block
    # nothing later re-masks the coloured star with a flat fill
    rest = css.split(".climbai-mark.climbai-mark--color,", 1)[1].split("}", 1)[1]
    import re
    for rule in re.findall(r"([^{}]*climbai-mark--color[^{}]*)\{([^}]*)\}", rest):
        assert "mask:" not in rule[1] or "mask: none" in rule[1], rule[0].strip()



def test_no_face_never_pauses_a_session():
    """Looking down at the notebook used to count as "a different person" and
    pause after three seconds. Only a clear, different face counts now, and
    the session resumes by itself."""
    fv = _read("face-verification.js")
    js = _read("focus.js")
    assert "if (!candidate) return" in fv
    assert "DEFAULT_THRESHOLD = 0.6" in fv
    assert "IDENTITY_DISTANCE = FaceVerification.DEFAULT_THRESHOLD" in js
    assert "createResumeWatch(referenceDescriptor" in js and "resumeAfterMatch()" in js


def test_pdfjs_never_evaluates_code_from_a_pdf():
    """SEC-08: pdf.js 3.x compiles font glyphs with eval unless told not to
    (CVE-2024-4367). Every getDocument call has to say isEvalSupported: false."""
    for name in sorted(os.listdir(FRONTEND)):
        if not name.endswith(".js") or name.startswith("vendor"):
            continue
        src = _read(name)
        for call in re.findall(r"getDocument\(\{[^}]*\}", src):
            assert "isEvalSupported: false" in call, f"{name}: {call}"


def test_formulas_go_back_into_text_nodes_only():
    """SEC-02: formulas used to be swapped back into the sanitised HTML string
    under a fixed placeholder, with quotes left unescaped, so an answer could
    close an attribute and add onerror= or style=. Checked in Chromium with the
    bundled marked and DOMPurify against the review's two attack strings; this
    keeps the shape of the fix in place."""
    src = _read("markdown.js")
    assert "crypto.getRandomValues" in src, "the placeholder needs a random part per render"
    assert "createTreeWalker(box.content, NodeFilter.SHOW_TEXT)" in src
    assert "node.nodeValue = " in src
    # the old way: a string replace on the sanitised HTML
    assert ".sanitize(marked.parse(lifted)).replace" not in src.replace("\n", "")
    assert "return html.replace(" not in src


def test_a_failed_fetch_keeps_the_homework_list_on_screen():
    """UI-01: offline, one failed add re-fetched /tasks, that failed as well,
    and showListError emptied the whole list under "Climby keeps working
    offline". A list already loaded for this account is redrawn instead."""
    js = _read("checklist.js")
    render = js.split("async function render()", 1)[1].split("function drawList(", 1)[0]
    assert "if (lastTasks) drawList(lastTasks);" in render
    assert "else showListError(err);" in render
    action = js.split("function showActionError(", 1)[1].split("function showListError(", 1)[0]
    assert "drawList(lastTasks)" in action
    # drawList only draws: a fetch inside it would bring the bug back
    draw = js.split("function drawList(", 1)[1].split("\n  async function ", 1)[0]
    assert "api(" not in draw


def test_the_friends_heading_stays_put():
    """A11Y-01: the H1 itself rotated every 5.2 s inside aria-live, so screen
    readers announced it forever and the page heading kept changing."""
    page = _read("index.html").split('id="view-crew"', 1)[1].split("</main>", 1)[0]
    assert page.count("<h1") == 1 and '<h1 data-i18n="nav.crew">Friends</h1>' in page
    assert "aria-live" not in page
    assert "<h1" not in _read("crew.js"), "the script draws under the heading, never the heading"


def test_the_friends_layout_is_measured_on_what_holds_the_page():
    """Measured on the page itself, opening a chat changed the width that had
    chosen the layout, and the two layouts took turns on every frame."""
    js = _read("crew.js")
    assert "const room = $('view-crew').parentElement;" in js
    assert "room.clientWidth >= WIDE)).observe(room);" in js
    assert js.count("new ResizeObserver(") == 1


def test_a_request_shows_its_warnings_wherever_it_can_be_accepted():
    """In the list, and in Find friends when the person found has asked already."""
    js = _read("crew.js")
    assert "personRow(p, warningsHtml(p) + requestButtons(p))" in js
    assert "personRow(p, addBtn(p), p.request === 'incoming' && !nowFriends.has(p.username) ? warningsHtml(p) : '')" in js
    assert "${action}${after}</div>`" in js


def test_points_are_in_the_frame_around_every_page():
    page = _read("index.html")
    frame, views = page.split('<main id="view-home"', 1)
    assert len(re.findall(r'<button class="points hidden"', frame)) == 2, "one for a wide window, one for the phone's bar"
    assert 'class="points' not in views
    css = _read("style.css")
    assert ".main-area > .points { position: fixed;" in css
    assert ".mobile-bar { display: flex; position: sticky; top: 0;" in css


def test_the_climbai_page_carries_its_logo():
    rule = _read("style.css").split("#view-tutor.view > .page-header h1::before {", 1)[1].split("}", 1)[0]
    assert "climbai-mark.png" in rule


def _ratio(a, b):
    def lum(h):
        c = [int(h.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    x, y = lum(a), lum(b)
    return (max(x, y) + 0.05) / (min(x, y) + 0.05)


def _over_white(rgba):
    r, g, b, a = [float(v) for v in re.match(r"rgba\(([^,]+),([^,]+),([^,]+),([^)]+)\)", rgba.replace(" ", "")).groups()]
    return "#" + "".join("%02x" % round(a * v + (1 - a) * 255) for v in (r, g, b))


def test_light_theme_text_tokens_hold_4_5_to_1():
    """A11Y-04: the subject pills (#8250df on the violet tint) were 4.43:1 at
    12 px and the inline error red #ef4444 3.76:1 on white. axe now reports no
    contrast failures on the main screens in either theme; this keeps the
    tokens behind them honest."""
    css = _read("style.css")
    light = css.split('[data-theme="light"] {', 1)[1].split("}", 1)[0]
    var = lambda name: re.search(rf"--{name}:\s*([^;]+);", light).group(1).strip()
    assert _ratio(var("accent-fg"), _over_white(var("accent-soft"))) >= 4.5
    assert _ratio(var("warn"), _over_white(var("warn-soft"))) >= 4.5
    assert _ratio(var("danger"), "#ffffff") >= 4.5
    assert not re.search(r"(?<![-\w])color:\s*#ef4444", css), "error text uses var(--danger)"
    assert "#8a84a6; font: 600 12px" not in _read("crew.css")


def test_done_and_dusted_deletes_wait_for_the_undo_window():
    """UI-04: one stray tap deleted a finished task or a saved answer for
    good. The row now hides, a toast offers Undo, and the DELETE goes only
    when the toast closes by itself (or the page is left)."""
    js = _read("history.js")
    assert "function deleteLater(" in js
    assert "onClose: commit" in js
    assert "window.addEventListener('pagehide'" in js
    assert "keepalive: true" in js
    for builder in ("function buildHistoryItem(", "function buildScanItem("):
        body = js.split(builder, 1)[1].split("\n  function ", 1)[0]
        assert "deleteLater(li," in body, builder
    toast = _read("toast.js")
    assert "onClose = null" in toast and "if (!viaAction && onClose) onClose();" in toast
    assert "'focusin', hold" in toast, "a keyboard user tabbing to Undo stops the clock"


def test_auth_errors_are_announced_and_tied_to_their_field():
    """A11Y-02: a sign-in or sign-up error appeared silently under the button,
    far from the field it was about. It is now an alert, and the field it
    names gets aria-invalid, aria-describedby and the focus."""
    html = _read("index.html")
    assert re.search(r'<p id="authError"[^>]*role="alert"', html)
    js = _read("auth.js")
    body = js.split("function setError(msg, kind, fieldId)", 1)[1].split("\n  function ", 1)[0]
    assert "setAttribute('aria-invalid', 'true')" in body
    assert "concat('authError')" in body and "field.focus()" in body
    assert "function clearFieldErrors()" in js
    assert len(re.findall(r"setError\([^;]*, '?error'?, (?:firstEmpty\(|'\w+')", js)) >= 5
    css = _read("style.css")
    rule = '.field input[aria-invalid="true"]:focus'
    assert rule in css and css.index(rule) > css.index(".field input:focus, .task-form"), \
        "the red edge must survive the shared focus style"


def test_tick_boxes_and_the_focus_switch_have_names():
    """A11Y-03: axe found 32 task checkboxes read as a bare "checkbox, not
    checked", and the Focus toggle had no name at all."""
    for name, prefix in (("checklist.js", "task-title-"), ("history.js", "done-title-")):
        js = _read(name)
        assert f"textEl.id = `{prefix}${{t.id}}`" in js, name
        assert "checkbox.setAttribute('aria-labelledby', textEl.id)" in js, name
    html = _read("index.html")
    toggle = re.search(r'<input[^>]*id="focusEnableToggle"[^>]*>', html).group(0)
    assert 'role="switch"' in toggle and 'data-i18n-aria-label="focus.toggleName"' in toggle
    assert '<label for="focusEnableToggle" id="focusToggleLabel"' in html


def test_help_and_contact_is_reachable_and_opens_the_report_form():
    """GAP-01: no in-app contact, and "write to support" led nowhere. Help &
    contact sits in Settings and in the account menu, and its button opens the
    same form as the menu does."""
    html = _read("index.html")
    assert 'id="setHelp"' in html and 'data-settings-jump="setHelp"' in html
    assert 'id="helpMenuBtn"' in html and "mailto:" in html.split('id="setHelp"', 1)[1]
    js = _read("support.js")
    assert "$('helpReportBtn').addEventListener('click', () => openReport())" in js
    assert js.count("send('/support/problem', 'POST'") == 1, "one form, one way to send it"
    assert "AccountUI.open('setHelp')" in js
    assert "navigator.userAgent" in js and "userAgent," not in js, "only the OS name leaves the device"
    css = _read("style.css")
    assert ":first-child + a.btn-secondary" in css, "a link in a settings row sits where a button would"


def test_report_button_sits_by_the_account_and_never_sends_by_accident():
    """The menu has Report a problem right above the account, for guests too.
    A button that is always in reach is pressed by mistake, so it opens a window
    and only Send files the report."""
    html = _read("index.html")
    menu = html.split('id="reportOpen"', 1)[1]
    assert menu.index("</button>") < menu.index('class="sidebar-account"') < menu.index('id="accountBtn"')
    assert html.index('id="reportPanel"') < html.index('class="app-shell"'), "inside it, Settings would cover the form"
    js = _read("support.js")
    opening = js.split("function openReport(where, known)", 1)[1].split("\n  function ", 1)[0]
    assert "send(" not in opening and "closeSidebar" in opening
    sending = js.split("async function submitReport(", 1)[1].split("\n  // ", 1)[0]
    assert sending.index("await send(") < sending.index("clear()"), "a failed report keeps the words"
    assert "('reportSend').focus()" in sending, "a failed send must not leave the keyboard outside"
    assert ".report-panel" in _read("dialog.js"), "Tab stays inside and focus comes back"
    css = _read("style.css").split(".sidebar-report {", 1)[1].split("}", 1)[0]
    assert "flex: none" in css, "a <button> in the menu grows by default (.sidebar is a column)"


def test_a_report_never_carries_the_camera():
    """Help says no camera picture is saved or sent. The report's picture is of
    the window, which can have the camera view in it."""
    shot = _read("support.js").split("async function takeShot()", 1)[1].split("\n  function ", 1)[0]
    assert shot.index("cameraBoxes()") < shot.index(".capture()") < shot.rindex("cameraBoxes()"), "a session can end meanwhile"
    assert shot.index("drawImage(") < shot.index("fillRect("), "blacked out before anyone sees it"
    main = open(os.path.join(os.path.dirname(FRONTEND), "desktop", "main.js"), encoding="utf-8").read()
    capture = main.split("'climby:capture'", 1)[1].split("ipcMain.handle(", 1)[0]
    assert "event.senderFrame !== mainWindow.webContents.mainFrame" in capture
    assert "desktopCapturer" not in main, "Climby's own window, never the whole screen"


def test_report_this_is_offered_only_for_climbys_own_errors():
    """A limit, a missing sign-in or no internet is not a bug to report."""
    offer = _read("support.js").split("function offer(", 1)[1].split("\n  function ", 1)[0]
    assert "status === 'slow' || status === 200 || status >= 500" in offer
    for name in ("chat.js", "tutor.js"):
        js = _read(name)
        assert "Support.offer(" in js and "if (slow && window.Support)" in js
    assert "Support.offer(card, r.status)" in _read("crew.js")
    # the chat opens over every page: its errors are ClimbAI's, not that page's
    assert "Support.offer(theirs, res.status, 'tutor')" in _read("chat.js")


def test_blocked_people_are_listed_with_unblock_and_undo():
    """GAP-01: a block was final and invisible. Who can see what lists your
    blocks; Unblock is one tap with Undo, and focus never drops to the page."""
    html = _read("index.html")
    blocked = html.split('id="whoseesBlocked"', 1)[1].split("</div>", 1)[0]
    assert 'id="whoseesBlockedList"' in blocked and 'id="whoseesBlockedEmpty"' in blocked
    js = _read("whosees.js")
    assert "call('/crew/blocked')" in js and "'/crew/unblock'" in js
    assert "label: t('checklist.undo')" in js and "'/crew/block'" in js
    assert "next.querySelector('button').focus()" in js and "$('whoseesBlockedEmpty').focus()" in js
    assert "climby:settings-opened', refreshBlocked" in js


def test_reporting_someone_in_friends_sends_nothing_before_send():
    """GAP-01: Report sits on friend cards, on requests and in the chat. It opens
    a form; only Send files it, with the block on unless it is switched off."""
    js = _read("crew.js")
    assert 'data-act="report"' in js and 'data-report="${esc(p.username)}"' in js
    opening = js.split("function reportPerson(", 1)[1].split("\n  function ", 1)[0]
    assert "api(" not in opening and "block: true" in opening
    assert js.count("api('/crew/report'") == 1
    assert re.findall(r"^    \['(\w+)', 'crew\.reason", js, re.M) == list(crew.REASON_NAMES)
    assert "cameFrom !== document.body && cameFrom.isConnected" in js, "focus never drops to the page"
    css = _read("crew.css")
    close = css.split(".crew-card-close {", 1)[1].split("}", 1)[0]
    assert "z-index" in close, "the skewed title must not take the close button's click"


def test_friend_requests_show_their_warnings_and_tie_them_to_accept():
    """SEC-01 / Design 1: a request shows its warnings above the choice, each
    with a line saying what it means, and Accept is described by them."""
    js = _read("crew.js")
    for kind in ("no_mutual", "new_account", "grade_gap", "age_gap", "reported"):
        assert f"case '{kind}'" in js, kind
    assert js.count("${describedBy(p)}") == 2, "Accept on the request list and in search"
    assert "warningsHtml(p)" in js and "crew.warnOnly" in js
    i18n = _read("i18n.js")
    for key in ("warnNoMutual", "warnNoMutualWhy", "warnNewToday", "warnNewOne", "warnNew", "warnNewWhy",
                "warnGrade", "warnGradeWhy", "warnAgeWhy", "warnReported", "warnReportedWhy", "warnOnly", "warnAria"):
        assert i18n.count(f"'crew.{key}':") == 2, key


def test_the_friends_gate_asks_a_parent_by_email_and_waits_for_them():
    """PRI-01 / decision 1: the under-14 gate takes a parent's email, shows the
    code to type on the parent's page, and opens by itself when they say yes."""
    js = _read("crew.js")
    body = js.split("function parentGate(", 1)[1].split("\n  // ---", 1)[0]
    assert "const path = '/parent-check?purpose=' + ask.purpose" in body
    assert "api(path, { method: 'POST'" in body and "api(path, { method: 'DELETE' })" in body
    assert 'class="crew-code" role="img"' in body and 'role="status"' in body
    assert "document.visibilityState !== 'visible'" in body, "no polling in a hidden tab"
    assert "if (!card.isConnected) { clearInterval(poll); return; }" in body, "a closed gate stops asking"
    i18n = _read("i18n.js")
    for key in ("parentEmailSub", "parentEmailLabel", "parentEmailHint", "parentSend", "parentBadEmail",
                "parentHasClimby", "parentInApp", "parentCodeTitle", "parentCodeSub", "parentCodeAria",
                "parentWaiting", "parentOther"):
        assert i18n.count(f"'crew.{key}':") == 2, key


def test_the_app_renews_its_session_and_offers_sign_out_everywhere():
    """SEC-12: renew once a day while open; a button in Account ends the rest."""
    read = lambda name: open(os.path.join(FRONTEND, name), encoding="utf-8").read()
    auth = read("auth.js")
    assert "/auth/refresh" in auth and "visibilitychange" in auth and "swapToken" in auth
    account = read("account.js")
    assert "/auth/sign-out-all" in account and "Auth.swapToken" in account
    html = read("index.html")
    assert 'id="accountSignOutAllBtn"' in html and 'data-icon="devices"' in html
    css = read("style.css")
    assert '[data-icon="devices"]' in css


def test_google_sign_in_swaps_a_one_time_code_for_the_session():
    """SEC-17: the app asks for a code (v=3) and swaps it with its nonce, which
    never travels in an address: only its hash does."""
    read = lambda name: open(os.path.join(FRONTEND, name), encoding="utf-8").read()
    auth = read("auth.js")
    assert "google/start?v=3&app=' + await nonceHash(nonce)" in auth and "/auth/google/exchange" in auth
    shell = open(os.path.join(os.path.dirname(__file__), "desktop", "main.js"), encoding="utf-8").read()
    assert "searchParams.get('c')" in shell


def test_students_are_asked_their_age_and_young_ones_wait_for_a_parent():
    """PRI-03, then "block only ClimbAI": the card opens on the way into
    ClimbAI and can be put away; the ClimbAI page says it waits."""
    read = lambda name: open(os.path.join(FRONTEND, name), encoding="utf-8").read()
    gate = read("agegate.js")
    assert "/account/age" in gate and "/account/birth" in gate and "purpose=account" in gate
    assert "blocksAI" in gate and "AgeGate.blocksAI()" in read("chat.js")
    assert "data-ai-wait-open" in read("index.html")
    assert ".ai-waiting:not(.is-guest) #view-tutor [data-ai-only]" in read("style.css")
    assert "'/account/birth'" in read("onboarding.js"), "the first-run questions ask the age"
    html = read("index.html")
    assert 'id="ageGate"' in html and '<script src="agegate.js"></script>' in html
    i18n = read("i18n.js")
    for key in ("age.birthTitle", "age.parentTitle", "age.codeTitle", "age.doneTitle", "age.confirmBody"):
        assert i18n.count(f"'{key}'") == 2, key
    assert ".age-gate-open #aiFab" in read("style.css")


def test_guests_see_one_sign_in_button_instead_of_climbai():
    """Decision 8: every AI control is marked, and one button replaces them."""
    read = lambda name: open(os.path.join(FRONTEND, name), encoding="utf-8").read()
    html = read("index.html")
    for part in ("entryStage", "cameraStage", "uploadRow", "qa", "chatLog", "chatEmpty"):
        assert f'id="{part}"' in html
        tag = html[html.rindex("<", 0, html.index(f'id="{part}"')):html.index(">", html.index(f'id="{part}"'))]
        assert "data-ai-only" in tag, part
    assert html.count("data-ai-signin") == 4  # Home, the chat, and two on the ClimbAI page
    css = read("style.css")
    assert ".is-guest [data-ai-only]" in css and ".is-guest .ai-signin" in css
    assert "is-guest" in read("auth.js")
    i18n = read("i18n.js")
    assert i18n.count("'ai.signIn'") == 2


def test_the_csp_names_exact_cdn_files_not_all_of_jsdelivr():
    """SEC-07: jsDelivr serves any npm or GitHub file, so the bare host in the
    CSP let any script in. Each CDN file the app uses is listed exactly."""
    html = open(os.path.join(FRONTEND, "index.html"), encoding="utf-8").read()
    csp = re.search(r'http-equiv="Content-Security-Policy" content="([^"]*)"', html).group(1)
    directives = {d.split()[0]: d.split()[1:] for d in (x.strip() for x in csp.split(";")) if d}
    for name, sources in directives.items():
        for src in sources:
            assert src.rstrip("/") != "https://cdn.jsdelivr.net", f"{name} allows all of jsDelivr"
    scripts = directives["script-src"]
    connects = directives["connect-src"]
    sources = html + "".join(open(os.path.join(FRONTEND, f), encoding="utf-8").read()
                             for f in os.listdir(FRONTEND) if f.endswith(".js"))
    for url in set(re.findall(r"https://cdn\.jsdelivr\.net/[^'\"\s`)]+", sources)):
        if url.endswith((".js",)) and url in scripts:
            continue
        assert url in connects or url + "/" in connects or any(
            c.endswith("/") and url.startswith(c) for c in connects), f"the CSP does not name {url}"


def test_heavy_libraries_wait_until_they_are_needed():
    """UI-03: OpenCV (2.4 MB) and face-api used to load with the welcome screen.
    They now come from lazy.js when the camera, a picture or the focus camera
    asks, with the same pinned files and integrity hashes the CSP allows."""
    html = _read("index.html")
    lazy = _read("lazy.js")
    assert not re.search(r'<script[^>]+src="https://cdn\.jsdelivr\.net/npm/@techstark/opencv-js', html)
    assert not re.search(r'<script[^>]+src="https://cdn\.jsdelivr\.net/npm/@vladmandic/face-api', html)
    assert html.index('src="lazy.js"') < html.index('src="scanner.js"') < html.index('src="focus.js"')
    meta = re.search(r'<meta http-equiv="Content-Security-Policy" content="(.*?)"', html, re.S).group(1)
    csp = re.search(r'script-src ([^;]+);', meta).group(1)
    for url in re.findall(r"src: '([^']+)'", lazy):
        assert url in csp, f"{url} loads lazily but the CSP does not allow it"
    assert lazy.count("integrity: 'sha384-") == 2
    assert "Lazy.load('opencv')" in _read("scanner.js")
    assert "Lazy.load('faceapi')" in _read("focus.js")
    assert "'./lazy.js'" in _read("sw.js")


def test_the_opening_never_stands_in_the_way():
    """The intro plays once per window, can be skipped, respects "animations
    off", and leaves by itself even if its script fails."""
    html, js, css = _read("index.html"), _read("intro.js"), _read("stage.css")
    assert html.index('id="intro"') < html.index('src="intro.js"') < html.index('id="entryGate"')
    assert "sessionStorage" in js and "prefers-reduced-motion" in js
    assert "'pointerdown', end" in js and "'keydown', end" in js
    assert "'climby-look'" in js and "KEY_LOOK = 'climby-look'" in _read("theme.js")
    assert "intro-failsafe" in css
    sw = _read("sw.js")
    for name in ("intro.js", "stage.css", "media/climby-unfold.webm", "media/climby-unfold-poster.webp"):
        assert f"'./{name}'" in sw
        assert os.path.exists(os.path.join(FRONTEND, name))


def test_every_screen_has_a_way_back():
    """Sign-in steps lead back to the welcome, app screens lead back home, and
    the menu can be hidden on a wide window."""
    html, auth, nav = _read("index.html"), _read("auth.js"), _read("nav.js")
    assert 'id="entryGateBack"' in html and "BACK_TO[current]" in auth
    assert html.count("data-nav-back") == 2  # phone bar and wide window
    assert 'id="menuHide"' in html and "climby-menu-hidden" in nav
    # beside the menu: hide it, back, forward
    row = html.split('<div class="shell-controls">')[1].split("</div>")[0]
    assert row.index("menuHide") < row.index("data-nav-back") < row.index("data-nav-forward")


def test_the_climbai_star_keeps_its_colours():
    """On quiet buttons and badges the star was a one-colour silhouette."""
    css = _read("stage.css")
    block = css[css.index("ClimbAI's star keeps its own colours"):]
    assert "mask: none" in block and "climbai-mark.png" in block


def test_home_is_its_own_screen_and_the_menu_is_one_flat_list():
    """The ClimbAI page used to double as the home screen, and Focus and Done
    were folded inside other menu rows."""
    html, nav = _read("index.html"), _read("nav.js")
    menu = html[html.index('<nav class="side-nav">'):html.index("</nav>", html.index('<nav class="side-nav">'))]
    assert re.findall(r'data-view="([a-z]+)"', menu) == [
        "week", "myclasses", "home", "tutor", "checklist", "focus", "history", "crew"]
    assert "nav-children" not in menu and "nav-chevron" not in menu
    assert "|| 'home'" in nav
    home = html[html.index('<main id="view-home"'):html.index('<main id="view-tutor"')]
    for part in ("mirror", "homeAi", "homeTasks", "routeNext", "homeGoals", "homeWeek", "homeDays", "homeSteps"):
        assert f'id="{part}"' in home
    # a parent's and a teacher's home is their own screen, not this one
    assert '<div class="nav-group" data-role="guest student">' in menu
    # a phone photo and a pasted picture still arrive while Home is open
    assert "view === 'home' || view === 'tutor'" in _read("phone.js")
    assert "['home', 'tutor'].includes" in _read("scanner.js")


def test_the_empty_halves_of_home_and_climbai_have_something_in_them():
    html = _read("index.html")
    entry = html[html.index('id="entryStage"'):html.index('id="paperPicker"')]
    assert 'id="recentAsked"' in entry and entry.count("data-ask=") == 4
    i18n = _read("i18n.js")
    for key in re.findall(r'data-ask="([^"]+)"', entry):
        assert i18n.count(f"'{key}':") == 2, key
    home = _read("home.js")
    assert "fetch(" not in home, "drawn from what mirror.js already asked for"
    assert "'./home.js'" in _read("sw.js")
    # the example is filled in, not sent
    ask = _read("chat.js").split("function ask(text)")[1].split("function removeThread")[0]
    assert "send()" not in ask
    # a guest sees an example that says it is one
    assert 'data-i18n="demo.tag"' in html and ".is-guest .home-side { display: none; }" in _read("stage.css")


def test_the_app_starts_in_english():
    """English until someone picks Bulgarian, and no Bulgarian in the page
    itself: it showed for a moment before i18n.js replaced it."""
    i18n = _read("i18n.js")
    start = i18n.split("function get() {")[1].split("function t(")[0]
    assert "return 'en';" in start and "navigator" not in start
    html = re.sub(r"<!--.*?-->|<(script|style)\b.*?</\1>", "", _read("index.html"), flags=re.S)
    html = html.replace(">Български</button>", "")      # the language switch names itself
    # an exam's own name, and the letters on the Bulgarian card
    html = html.replace("НВО", "").replace(">Аа<", "><")
    left = re.findall(r"[^<>\n]*[А-Яа-я]+[^<>\n]*", html)
    assert not left, left[:5]


def test_messages_are_written_as_text_and_never_as_markup():
    """What a friend wrote reaches the page only through textContent. innerHTML in
    messages.js is for its own icons and the avatar, which crew.js escapes."""
    js = _read("messages.js")
    for line in js.splitlines():
        if "innerHTML" in line:
            assert ".text" not in line and "m." not in line.replace("Crew.ui.", ""), line
    assert "el('p', 'msg-text' + (onlyEmoji(m.text) ? ' is-emoji' : ''), m.text)" in js


def test_messages_never_interrupt_a_focus_session():
    """No badge is asked for during Focus or in a hidden tab, and nothing pops up."""
    js = _read("messages.js")
    body = js.split("async function askUnread(", 1)[1].split("\n  }", 1)[0]
    assert "focus-live" in body and "visibilityState !== 'visible'" in body
    assert "Toast" not in js and "Notification" not in js and "Audio" not in js


def test_every_reason_a_message_is_held_back_is_explained(i18n):
    """messages.py answers with a reason; the chat needs words for each."""
    import message_check
    held = {c for c in message_check.CATEGORIES if message_check.decide(c, 13, 17).held}
    assert held == {"harmful", "personal", "risky"}
    for lang in ("bg", "en"):
        assert {f"msg.held.{c}" for c in held} <= _dict_keys(i18n, lang)


def test_the_pressed_day_stays_pointed_at():
    """The list draws twice on the way in; a mark made on the first drawing
    only lived for 15 ms. It goes when another page opens."""
    js = _read("checklist.js")
    point = js[js.index("function pointAtDay"):js.index("function restoreFocus")]
    assert "dayToShow = null" not in point and "scrollToDay = false" in point
    assert "else dayToShow = null;" in js[js.index("addEventListener('climby:view-shown'"):]


def test_every_animation_that_is_used_exists():
    """The "aurora" background asked for an animation and a layer nobody drew
    any more, so the choice in Settings did nothing."""
    css = "".join(_read(n) for n in ("style.css", "stage.css", "crew.css", "messages.css", "themes.css", "night.css", "classes.css", "subjects.css"))
    used = set(re.findall(r"animation(?:-name)?:\s*([a-z][\w-]*)", css)) - {"none", "inherit"}
    assert used <= set(re.findall(r"@keyframes\s+([\w-]+)", css)), used - set(re.findall(r"@keyframes\s+([\w-]+)", css))
    assert re.search(r'data-bg="aurora"\] body::before \{\s*content: ""', css)


def test_the_default_theme_carries_the_opening_look_and_only_it():
    """night.css puts the opening's paper on every page of Midnight. The other
    themes must not change with it, and a colour chosen in Settings wins."""
    night, html, sw = _read("night.css"), _read("index.html"), _read("sw.js")
    assert '<link rel="stylesheet" href="night.css">' in html and "'./night.css'" in sw
    assert html.index("themes.css") < html.index("night.css"), "it has to win over the palettes"
    rules = re.sub(r"/\*.*?\*/", "", night, flags=re.S)
    unscoped = ("page-scraps", "#view-crew", "@media", "@keyframes")
    for selector in re.findall(r"(?:^|\})\s*([^{}@]+)\{", rules):
        assert '[data-palette="midnight"]' in selector or any(u in selector for u in unscoped), selector.strip()
    assert ":not([data-own-accent]) :is(.btn-primary" in night
    assert "toggleAttribute('data-own-accent'" in _read("theme.js")
    # one colour for the window, the browser bar and the first paint
    for text in (html, _read("manifest.json"), open(os.path.join(os.path.dirname(__file__), "desktop", "main.js"), encoding="utf-8").read()):
        assert "#0a0618" in text and "#0d1117" not in text


def test_nothing_moves_for_ever_on_a_page_at_rest():
    """The shimmer, the scraps and the bird kept the app painting 60 times a second."""
    css = _read("style.css")
    for rule in re.findall(r"([^{}]+)\{([^{}]*climby-ai-wave[^{}]*infinite[^{}]*)\}", css):
        assert ":hover" in rule[0], f"always moving: {rule[0].strip()[-80:]}"
    assert not re.search(r"climby-halo[^;}]*infinite", css)
    assert "stage-float" not in _read("stage.css")
    assert ".page-scraps b { animation: none; }" in _read("night.css")
    welcome = _read("welcome.js")
    assert "done = true; video.pause();" in welcome and "if (done) return;" in welcome


def test_the_bird_needs_no_black_to_disappear():
    """On KDE black came out grey, and a box showed around the bird."""
    here = os.path.dirname(__file__)
    clip = open(os.path.join(here, "frontend", "media", "climby-unfold.webm"), "rb").read()
    assert b"\x53\xc0\x81\x01" in clip, "the clip has no transparency (WebM AlphaMode)"
    assert "mix-blend-mode" not in _read("stage.css")
    shell = open(os.path.join(here, "desktop", "main.js"), encoding="utf-8").read()
    assert "WaylandWpColorManagerV1" in shell and shell.index("WaylandWpColorManagerV1") < shell.index("whenReady")
