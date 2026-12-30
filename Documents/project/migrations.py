# migrations.py — малки поправки по вече съществуващи таблици.
#
# Base.metadata.create_all() създава липсващи ТАБЛИЦИ, но никога не добавя липсваща
# КОЛОНА към таблица, която вече съществува. Затова добавянето на users.role щеше да
# мине гладко локално (нова, празна база) и да счупи Render, където таблицата users
# вече е пълна с акаунти. Тук колоната се добавя явно и идемпотентно — може да се
# извика при всяко стартиране без вреда.
#
# Това не е Alembic и не се опитва да бъде: проектът има нужда само от "добави
# колона, ако я няма". Ако някой ден потрябват истински миграции, тук е мястото,
# което трябва да се смени.
import sys
import threading
import time
from contextlib import contextmanager

from sqlalchemy import inspect, text
from sqlalchemy.exc import SQLAlchemyError

from db import engine


# Ключ за pg_advisory_lock. Произволно, но постоянно число — важното е всички
# работници да искат ЕДИН И СЪЩ ключ, за да се редят един след друг.
_SCHEMA_LOCK_KEY = 7311982045123001


# Вътре в един процес се редим сами; ключалката в Postgres е за другите процеси.
# RLock, защото server.py взима ключалката около create_all, а run() я взима пак.
_local_lock = threading.RLock()

# Колко се чака чужда ключалка, преди да се мине без нея. Стъпките по схемата са
# идемпотентни, така че по-лошото от два едновременни работника е шумна грешка,
# която те и без това преживяват. По-лошото от безкрайно чакане е сървър, който
# никога не отваря порт — а него никой не го вижда като грешка.
LOCK_WAIT_SECONDS = 15


# Neon и Supabase дават ДВА адреса за една и съща база: пряк и "през басейн"
# (PgBouncer). Басейнът е за среди, които вдигат по един процес на заявка — не е
# нашият случай, а за нас е капан: той връща връзката в общия басейн след всяка
# транзакция, докато ключалката по-долу живее върху КОНКРЕТНАТА връзка. Тоест
# ключалката се взима и веднага се губи, без грешка и без следа — точно тихият
# провал, срещу който е написана.
#
# Не спираме заради това (базата пак работи), но го казваме на глас веднъж, за да
# не се търси после.
def _warn_if_pooled(url: str) -> bool:
    pooled = "-pooler." in url or ":6543/" in url
    if pooled:
        print(
            "[migrations] адресът на базата минава през басейн (PgBouncer). "
            "Ключалката за схемата няма да работи там — сложи ПРЯКАТА връзка в "
            "DATABASE_URL (тази без '-pooler' и без порт 6543).",
            file=sys.stderr,
        )
    return pooled


_warn_if_pooled(str(engine.url))


@contextmanager
def schema_lock():
    """Един работник пипа схемата в даден момент.

    На Render uvicorn вдига няколко процеса и всеки от тях изпълнява стъпките по
    схемата при внасянето на server.py. Досега между тях нямаше нищо: и двамата
    виждаха липсваща колона, и двамата пускаха ALTER TABLE, Postgres ги нареждаше
    по своята ключалка и вторият получаваше DuplicateColumn. Грешката излизаше от
    внасянето на модула и убиваше работника още при вдигането — тоест половин
    деплой или безкраен рестарт заради нещо, което вече е било направено.

    В SQLite няма такава ключалка и не трябва: там процесът е един. Затова липсата
    ѝ не е грешка — просто минаваме без нея.
    """
    with _local_lock:
        conn = None
        if engine.dialect.name == "postgresql":
            try:
                conn = engine.connect()
                # Чака се, но не безкрайно. pg_advisory_lock блокира БЕЗ срок: ако
                # предишно вдигане е умряло, докато е държало ключалката, а сесията
                # му още се влачи в Postgres, всяко следващо вдигане спира точно
                # тук — преди сървърът да е отворил порт. Отвън това не прилича на
                # грешка: няма грешка, няма следа, само "no open ports detected" и
                # деплой, който изтича. Затова опитваме и се отказваме навреме.
                deadline = time.monotonic() + LOCK_WAIT_SECONDS
                got = False
                while True:
                    got = bool(conn.execute(text("SELECT pg_try_advisory_lock(:k)"),
                                            {"k": _SCHEMA_LOCK_KEY}).scalar())
                    conn.commit()
                    if got or time.monotonic() >= deadline:
                        break
                    time.sleep(0.5)
                if not got:
                    print(
                        f"[migrations] ключалката за схемата беше заета {LOCK_WAIT_SECONDS}s — "
                        "продължавам без нея (стъпките понасят 'вече съществува')",
                        file=sys.stderr,
                    )
                    conn.close()
                    conn = None
                else:
                    # Ключалката е на ниво връзка, не на транзакция — приключваме
                    # транзакцията, за да не държим отворена такава през цялата
                    # миграция, но връзката остава жива и ключалката с нея.
                    conn.commit()
            except SQLAlchemyError as err:
                # Без ключалка е по-зле, но не е фатално: стъпките по-долу и без
                # това преживяват "вече съществува". По-добре стартирал сървър с
                # предупреждение, отколкото мъртъв заради заключване.
                print(f"[migrations] ключалката за схемата не се взе: {err!r}",
                      file=sys.stderr)
                if conn is not None:
                    conn.close()
                conn = None
        try:
            yield
        finally:
            if conn is not None:
                try:
                    conn.execute(text("SELECT pg_advisory_unlock(:k)"),
                                 {"k": _SCHEMA_LOCK_KEY})
                    conn.commit()
                except SQLAlchemyError as err:
                    print(f"[migrations] ключалката не се освободи: {err!r}",
                          file=sys.stderr)
                finally:
                    # Затварянето на връзката така или иначе пуска ключалката.
                    conn.close()


# Признаци, че сме загубили надпревара: другият работник е направил същото нещо
# милисекунда преди нас. Postgres ги дава като SQLSTATE, SQLite — само като текст.
_DUPLICATE_SQLSTATES = {
    "42701",   # duplicate_column
    "42P07",   # duplicate_table
    "42710",   # duplicate_object (индекс, ограничение)
    "23505",   # unique_violation — при backfill на имейлите
}
_DUPLICATE_TEXTS = (
    "duplicate column",
    "already exists",
    "duplicate key",
    "duplicate table",
)


def _is_duplicate_object(err: Exception) -> bool:
    code = getattr(getattr(err, "orig", None), "pgcode", None)
    if code in _DUPLICATE_SQLSTATES:
        return True
    return any(marker in str(err).lower() for marker in _DUPLICATE_TEXTS)


def _tolerantly(name: str, step):
    """Изпълнява една стъпка така, че загубената надпревара да не убива работника.

    Проверката "има ли я колоната" и самият ALTER не са едно действие. Дори с
    ключалката отгоре (а тя може и да не се е взела) остава възможността някой
    да е успял пръв. Тогава единственото вярно поведение е да се провери отново
    и да се продължи: желаното състояние вече е налице, няма какво да се поправя.
    """
    try:
        return step()
    except SQLAlchemyError as err:
        if not _is_duplicate_object(err):
            raise
        print(f"[migrations] {name}: вече е направено от друг работник — продължавам.",
              file=sys.stderr)
        return None


def create_schema(metadata) -> None:
    """create_all(), но преживяло едновременно вдигане на двама работници.

    checkfirst има същата форма като нашите стъпки — виж, после създай — така че
    и той може да получи DuplicateTable и да събори вдигането на сървъра.
    """
    _tolerantly("create_all", lambda: metadata.create_all(bind=engine))


def _table_exists(table: str) -> bool:
    return table in inspect(engine).get_table_names()


def _column_exists(table: str, column: str) -> bool:
    inspector = inspect(engine)
    if table not in inspector.get_table_names():
        return True  # таблицата още не е създадена — create_all ще я направи с колоната
    return any(col["name"] == column for col in inspector.get_columns(table))


def _add_column(table: str, column: str, ddl_type: str, default_sql: str) -> bool:
    if _column_exists(table, column):
        return False
    with engine.begin() as conn:
        conn.execute(text(
            f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type} NOT NULL DEFAULT {default_sql}"
        ))
    return True


def _add_nullable_column(table: str, column: str, ddl_type: str) -> bool:
    """За колони по желание. NOT NULL DEFAULT не върши работа тук: стойност по
    подразбиране върху уникална колона би направила всички стари редове еднакви."""
    if _column_exists(table, column):
        return False
    with engine.begin() as conn:
        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}"))
    return True


def _add_share_photo() -> bool:
    """The photo switch (PRI-02), and what to do with photos already uploaded.

    Friends used to upload the profile photo without asking. Those copies were
    never chosen, so they are removed in the same step that adds the switch
    (off); the photo is still on each student's device and goes back up the
    moment they turn the switch on.
    """
    if not _add_false_column("social_profiles", "share_photo"):
        return False
    with engine.begin() as conn:
        conn.execute(text("UPDATE social_profiles SET avatar = NULL"))
    return True


def _add_role_chosen_at(ts: str) -> bool:
    """The role lock (SEC-01), and who already counts as having chosen.

    Every account that ticked the Terms or has a password has been through a
    sign-up that asked, so it is locked from now on. A Google account that never
    answered the role screen has neither, and is still asked once. The backfill
    runs only in the same step that adds the column: on a later start it would
    lock new accounts before they had answered.
    """
    if not _add_nullable_column("users", "role_chosen_at", ts):
        return False
    with engine.begin() as conn:
        conn.execute(text(
            "UPDATE users SET role_chosen_at = COALESCE(terms_accepted_at, created_at, CURRENT_TIMESTAMP) "
            "WHERE terms_accepted_at IS NOT NULL OR password_hash IS NOT NULL"
        ))
    return True


def _add_false_column(table: str, column: str) -> bool:
    """A yes/no column that starts as "no" for every existing row."""
    if _column_exists(table, column):
        return False
    with engine.begin() as conn:
        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} BOOLEAN NOT NULL DEFAULT FALSE"))
    return True


def _dialect_name() -> str:
    return engine.dialect.name


def _password_hash_is_nullable() -> bool:
    for column in inspect(engine).get_columns("users"):
        if column["name"] == "password_hash":
            return bool(column.get("nullable"))
    return False


def _drop_password_not_null() -> bool:
    """Let an account exist without a password (Google sign-in).

    Postgres only. SQLite cannot relax a column constraint without rebuilding the
    table, and it does not need to: a fresh database takes the rule from the model
    definition. A pre-existing local climby.db keeps the old NOT NULL, which is
    harmless because nobody signs in with Google locally.
    """
    if _dialect_name() != "postgresql":
        return False
    # Asking first is not politeness. Without it this reported success on every
    # start, so run() never returned [] as it promises, and every worker restart
    # issued a real ALTER TABLE — an ACCESS EXCLUSIVE lock on users, taken again
    # and again for a change that was already made.
    if _password_hash_is_nullable():
        return False
    with engine.connect() as conn:
        conn.execute(text("ALTER TABLE users ALTER COLUMN password_hash DROP NOT NULL"))
        conn.commit()
    return True


def _create_unique_index(table: str, column: str, name: str) -> bool:
    inspector = inspect(engine)
    if table not in inspector.get_table_names():
        return False
    if any(i["name"] == name for i in inspector.get_indexes(table)):
        return False
    # IF NOT EXISTS го има и в SQLite, и в Postgres — не гърми при второ пускане.
    with engine.begin() as conn:
        conn.execute(text(f"CREATE UNIQUE INDEX IF NOT EXISTS {name} ON {table} ({column})"))
    return True


def _drop_unique_phone_index() -> bool:
    """Сваля уникалността от users.phone, като оставя обикновен индекс.

    Уникалният индекс изглеждаше като защита, а вършеше обратното: пазеше
    непотвърдена претенция за номер точно толкова строго, колкото потвърдена.
    Който пръв впишеше чужд номер, го заключваше за собственика му завинаги.
    Уникалността на потвърдените номера вече се проверява в auth.py.

    Сваляне на индекс не докосва редовете и не може да се спъне в данните —
    затова е безопасно и върху пълната таблица в Render. Второто пускане
    намира индекса вече неуникален и не прави нищо.
    """
    if not _table_exists("users"):
        return False
    inspector = inspect(engine)
    indexes = {i["name"]: i for i in inspector.get_indexes("users")}
    unique_constraints = [
        c["name"] for c in inspector.get_unique_constraints("users")
        if c.get("column_names") == ["phone"] and c.get("name")
    ]
    idx = indexes.get("ix_users_phone")
    if not unique_constraints and (idx is None or not idx.get("unique")):
        return False
    with engine.begin() as conn:
        # Възможно е уникалността да е дошла като ограничение, а не като индекс,
        # ако таблицата е правена от по-стара версия на модела — покриваме и двете.
        for name in unique_constraints:
            conn.execute(text(f"ALTER TABLE users DROP CONSTRAINT IF EXISTS {name}"))
        if idx is not None and idx.get("unique"):
            conn.execute(text("DROP INDEX IF EXISTS ix_users_phone"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_users_phone ON users (phone)"))
    return True


def _normalize_existing_emails() -> int:
    """Смъква главните букви в заварените имейли — но само където това е безопасно.

    Приложението вече записва и търси имейла смъкнат, така че този backfill не е
    задължителен за работата му; той просто подрежда данните, за да не се налага
    после да се мисли за два вида на един и същ адрес.

    Точно затова обаче се прави ред по ред, а не с едно UPDATE. Старият дефект
    позволяваше едновременно "Ivan@Abv.bg" и "ivan@abv.bg"; сляпо смъкване би
    ударило уникалния индекс, миграцията би гръмнала при стартиране и цялото
    приложение нямаше да се вдигне заради два реда. Ред, който би се сблъскал с
    вече съществуващ, се прескача и се изписва в лога — такъв случай иска човек,
    който да реши кой от двата акаунта е истинският, а не автоматика.
    """
    if not _table_exists("users"):
        return 0
    changed = 0
    with engine.begin() as conn:
        rows = conn.execute(text(
            "SELECT id, email FROM users WHERE email <> lower(email)"
        )).fetchall()
        for row_id, email in rows:
            lowered = email.strip().lower()
            taken = conn.execute(
                text("SELECT id FROM users WHERE lower(email) = :e AND id <> :id"),
                {"e": lowered, "id": row_id},
            ).first()
            if taken:
                print(
                    f"[migrations] ВНИМАНИЕ: {email!r} не е нормализиран — вече има друг "
                    f"акаунт със същия адрес (id={taken[0]}). Двата акаунта трябва да се "
                    "обединят на ръка.",
                    file=sys.stderr,
                )
                continue
            conn.execute(
                text("UPDATE users SET email = :e WHERE id = :id"),
                {"e": lowered, "id": row_id},
            )
            changed += 1
    return changed


def _normalize_existing_usernames() -> int:
    """Usernames to lowercase, the same careful way as emails above: row by
    row, and a row that would collide is left alone and logged for a person."""
    if not _table_exists("users") or not _column_exists("users", "username"):
        return 0
    changed = 0
    with engine.begin() as conn:
        rows = conn.execute(text(
            "SELECT id, username FROM users WHERE username IS NOT NULL AND username <> lower(username)"
        )).fetchall()
        for row_id, name in rows:
            lowered = name.lower()
            taken = conn.execute(
                text("SELECT id FROM users WHERE lower(username) = :u AND id <> :id"),
                {"u": lowered, "id": row_id},
            ).first()
            if taken:
                print(f"[migrations] WARNING: username {name!r} not lowercased — account "
                      f"{taken[0]} has the same name. Sort the two out by hand.", file=sys.stderr)
                continue
            conn.execute(text("UPDATE users SET username = :u WHERE id = :id"),
                         {"u": lowered, "id": row_id})
            changed += 1
    return changed


def _normalize_existing_phones() -> int:
    """Подрежда заварените телефони към международния вид, ред по ред.

    Без това нормализирането е половинчато и опасно. Новите записи минават през
    auth.normalize_phone, а старите остават както са били въведени — тоест
    "0888123456" в базата и "+359888123456" от клавиатурата са един и същ
    телефон, но два различни низа. А точно по този низ се търси акаунтът при
    възстановяване на паролата по SMS.

    Какво излизаше от това: заварен ред с потвърден "0888123456" не се брои за
    зает, някой друг записва "+359888123456", потвърждава го със СВОЯ SMS и вече
    има два потвърдени реда за един апарат. При "забравена парола" по SMS
    заявката се свежда до международния вид и .first() връща новия акаунт —
    истинският собственик тихо губи възстановяването по телефон.

    Ред, който би се сблъскал с вече потвърден чужд номер, се прескача и се
    изписва в лога: кой от двата акаунта е истинският е човешко решение.
    """
    if not _table_exists("users"):
        return 0
    columns = {col["name"] for col in inspect(engine).get_columns("users")}
    if not {"phone", "is_phone_verified"} <= columns:
        return 0

    from auth import normalize_phone  # локален внос: няма нужда от него при всяко пускане

    changed = 0
    with engine.begin() as conn:
        rows = conn.execute(text(
            "SELECT id, phone, is_phone_verified FROM users WHERE phone IS NOT NULL"
        )).fetchall()
        for row_id, phone, verified in rows:
            canonical = normalize_phone(phone)
            if not canonical or canonical == phone:
                continue
            clash = conn.execute(
                text("SELECT id FROM users WHERE phone = :p AND is_phone_verified = TRUE "
                     "AND id <> :id"),
                {"p": canonical, "id": row_id},
            ).first()
            if clash and verified:
                print(
                    f"[migrations] ВНИМАНИЕ: телефонът на акаунт {row_id} не е приведен "
                    f"към {canonical!r} — вече има потвърден акаунт със същия номер "
                    f"(id={clash[0]}). Двата трябва да се разгледат на ръка.",
                    file=sys.stderr,
                )
                continue
            conn.execute(
                text("UPDATE users SET phone = :p WHERE id = :id"),
                {"p": canonical, "id": row_id},
            )
            changed += 1
    return changed


def _create_verified_phone_unique_index() -> bool:
    """Уникалност само върху ПОТВЪРДЕНИТЕ номера.

    Пълната уникалност беше свалена нарочно: докато номерът не е потвърден, той
    не е ничие доказателство и не бива да заключва истинския собственик отвън.
    Но след като е потвърден, той трябва да е един — иначе двама души минават
    проверката "не е зает" едновременно и и двамата записват, а при
    възстановяване по SMS .first() решава кой е собственикът.

    Частичният индекс пази точно това и връща смисъла на except IntegrityError в
    auth.py, който след сваляне на стария индекс беше останал мъртъв код.

    Сравнението е "= TRUE", а не "= 1", и това НЕ е разкрасяване. SQLite пази
    истината като число и приема двете; Postgres няма оператор boolean = integer
    и отказва заявката. Понеже тестовете вървят върху SQLite, разликата не се
    виждаше тук — тя събаряше вдигането чак на Render, при това с грешка, която
    _tolerantly не разпознава като "вече направено" и препуска нагоре. Сървърът
    не тръгваше, Render оставаше на предишното качване, а новите екрани мълчаха
    срещу стар сървър. Пази го test_no_boolean_column_is_compared_to_a_number_in_raw_sql.
    """
    if not _table_exists("users"):
        return False
    name = "ix_users_phone_verified"
    if any(i["name"] == name for i in inspect(engine).get_indexes("users")):
        return False
    with engine.begin() as conn:
        dupes = conn.execute(text(
            "SELECT phone FROM users WHERE phone IS NOT NULL AND is_phone_verified = TRUE "
            "GROUP BY phone HAVING COUNT(*) > 1"
        )).fetchall()
        if dupes:
            # Създаването би гръмнало и сървърът нямаше да тръгне — заради данни,
            # които и без това искат човешко решение. По-добре без индекс и на глас.
            print(
                "[migrations] ВНИМАНИЕ: не създавам ix_users_phone_verified — има "
                f"потвърдени дублирани номера: {[d[0] for d in dupes]}. Оправи ги и "
                "пусни отново.",
                file=sys.stderr,
            )
            return False
        conn.execute(text(
            f"CREATE UNIQUE INDEX IF NOT EXISTS {name} ON users (phone) "
            "WHERE is_phone_verified = TRUE"
        ))
    return True


def _create_code_attempts_unique_index() -> bool:
    """Уникалност на (user_id, purpose) в code_attempts върху заварена таблица.

    На нова база таблицата идва от create_all() и ограничението е в модела.
    Но Render вече има таблицата отпреди него, а там create_all() не пипа нищо
    заварено — тоест точно в базата, която трябва да се пази, таванът от пет
    опита продължаваше да се дели между дублирани броячи. Затова индексът се
    добавя и оттук.

    Преди създаването дублиращите редове се сливат в един. От двата реда взимаме
    НАЙ-ГОЛЕМИЯ failed_count и НАЙ-КЪСНИЯ locked_until, а не сбора: излишните
    редове са наша грешка, не детска, и не е редно тя да се събере в заключване
    върху човек, който не е сгрешил толкова пъти. Загубеното е най-много няколко
    опита в един петнадесетминутен прозорец — а прозорците след този вече са
    защитени от самия индекс.
    """
    if not _table_exists("code_attempts"):
        return False
    inspector = inspect(engine)
    cols = ["user_id", "purpose"]
    already = [
        c for c in inspector.get_unique_constraints("code_attempts")
        if list(c.get("column_names") or []) == cols
    ] + [
        i for i in inspector.get_indexes("code_attempts")
        if i.get("unique") and list(i.get("column_names") or []) == cols
    ]
    if already:
        return False
    name = "uq_code_attempts_user_purpose"
    with engine.begin() as conn:
        dupes = conn.execute(text(
            "SELECT user_id, purpose FROM code_attempts "
            "GROUP BY user_id, purpose HAVING COUNT(*) > 1"
        )).fetchall()
        for user_id, purpose in dupes:
            rows = conn.execute(text(
                "SELECT id, failed_count, locked_until FROM code_attempts "
                "WHERE user_id = :u AND purpose = :p"
            ), {"u": user_id, "p": purpose}).fetchall()
            keep = rows[0][0]
            failed = max((r[1] or 0) for r in rows)
            locks = [r[2] for r in rows if r[2] is not None]
            conn.execute(text(
                "UPDATE code_attempts SET failed_count = :f, locked_until = :l "
                "WHERE id = :id"
            ), {"f": failed, "l": max(locks) if locks else None, "id": keep})
            conn.execute(text(
                "DELETE FROM code_attempts WHERE user_id = :u AND purpose = :p "
                "AND id <> :id"
            ), {"u": user_id, "p": purpose, "id": keep})
        conn.execute(text(
            f"CREATE UNIQUE INDEX IF NOT EXISTS {name} "
            "ON code_attempts (user_id, purpose)"
        ))
    return True


def _create_pair_unique_index(table: str, cols: list, name: str) -> bool:
    """One row per pair on a table that already exists (family links, class
    members). create_all() does not touch an existing table, so on the live
    database the constraint in the model changes nothing without this.

    Duplicates are removed first, keeping the oldest row of each pair: the rows
    are identical in meaning, and the index cannot be created over them.
    """
    if not _table_exists(table):
        return False
    inspector = inspect(engine)
    already = [
        c for c in inspector.get_unique_constraints(table)
        if list(c.get("column_names") or []) == cols
    ] + [
        i for i in inspector.get_indexes(table)
        if i.get("unique") and list(i.get("column_names") or []) == cols
    ]
    if already:
        return False
    a, b = cols
    with engine.begin() as conn:
        dupes = conn.execute(text(
            f"SELECT {a}, {b} FROM {table} GROUP BY {a}, {b} HAVING COUNT(*) > 1"
        )).fetchall()
        for va, vb in dupes:
            rows = conn.execute(text(
                f"SELECT id FROM {table} WHERE {a} = :a AND {b} = :b ORDER BY created_at, id"
            ), {"a": va, "b": vb}).fetchall()
            conn.execute(text(
                f"DELETE FROM {table} WHERE {a} = :a AND {b} = :b AND id <> :keep"
            ), {"a": va, "b": vb, "keep": rows[0][0]})
        conn.execute(text(f"CREATE UNIQUE INDEX IF NOT EXISTS {name} ON {table} ({a}, {b})"))
    return True


def _create_plain_index(table: str, cols: list, name: str) -> bool:
    if not _table_exists(table):
        return False
    if any(i.get("name") == name for i in inspect(engine).get_indexes(table)):
        return False
    with engine.begin() as conn:
        conn.execute(text(f"CREATE INDEX IF NOT EXISTS {name} ON {table} ({', '.join(cols)})"))
    return True


def _add_sign_in_code_purpose() -> bool:
    """SEC-05 adds CodePurpose.sign_in. On Postgres the column is a native enum
    type, and a value the type does not know cannot be stored. SQLite stores
    the text, so there is nothing to do there. ADD VALUE runs outside a
    transaction, which older Postgres requires."""
    if _dialect_name() != "postgresql":
        return False
    with engine.connect() as conn:
        known = {row[0] for row in conn.execute(text(
            "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid WHERE t.typname = 'codepurpose'"))}
    if not known or "sign_in" in known:
        return False
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("ALTER TYPE codepurpose ADD VALUE IF NOT EXISTS 'sign_in'"))
    return True


def _copy_birth_from_friends() -> bool:
    """Students who set up Friends already gave a month and year of birth."""
    insp = inspect(engine)
    if "social_profiles" not in insp.get_table_names():
        return False
    with engine.begin() as conn:
        moved = conn.execute(text(
            "UPDATE users SET birth_year = (SELECT s.birth_year FROM social_profiles s WHERE s.user_id = users.id), "
            "birth_month = (SELECT s.birth_month FROM social_profiles s WHERE s.user_id = users.id) "
            "WHERE birth_year IS NULL AND id IN (SELECT user_id FROM social_profiles)")).rowcount
    return bool(moved and moved > 0)


def run() -> list:
    """Връща имената на приложените промени — полезно в логовете на Render.

    Целият блок минава под една ключалка, а всяка стъпка поотделно преживява
    "вече е направено". Двете заедно са нужни: ключалката подрежда работниците,
    а търпимостта покрива случая, в който ключалка няма (SQLite) или не се е
    взела. Функцията си остава идемпотентна — второто пускане връща [].
    """
    applied = []
    with schema_lock():
        # Съществуващите акаунти стават "ученик": това е ролята, с която всички са
        # използвали приложението досега, така че никой не губи достъп до нищо.
        if _tolerantly("users.role",
                       lambda: _add_column("users", "role", "VARCHAR", "'student'")):
            applied.append("users.role")
        # Потребителското име идва по-късно от акаунтите — старите остават без него,
        # докато собственикът им не си го избере.
        if _tolerantly("users.username",
                       lambda: _add_nullable_column("users", "username", "VARCHAR")):
            applied.append("users.username")
        if _tolerantly("ix_users_username",
                       lambda: _create_unique_index("users", "username", "ix_users_username")):
            applied.append("ix_users_username")
        # PRI-03: the age lives on the account. Friends asked for it before,
        # so those students are not asked twice.
        for column in ("birth_year", "birth_month"):
            if _tolerantly(f"users.{column}",
                           lambda c=column: _add_nullable_column("users", c, "INTEGER")):
                applied.append(f"users.{column}")
        if _tolerantly("users.birth_from_friends", _copy_birth_from_friends):
            applied.append("users.birth_from_friends")
        if _tolerantly("users.heard_from",
                       lambda: _add_nullable_column("users", "heard_from", "VARCHAR")):
            applied.append("users.heard_from")
        if _tolerantly("users.grade",
                       lambda: _add_nullable_column("users", "grade", "INTEGER")):
            applied.append("users.grade")
        if _tolerantly("users.city",
                       lambda: _add_nullable_column("users", "city", "VARCHAR")):
            applied.append("users.city")
        for col in ("country", "school"):
            if _tolerantly(f"users.{col}",
                           lambda c=col: _add_nullable_column("users", c, "VARCHAR")):
                applied.append(f"users.{col}")
        # What friends may see: off for everyone until they choose otherwise.
        for col in ("share_live", "share_points"):
            if _tolerantly(f"social_profiles.{col}",
                           lambda c=col: _add_false_column("social_profiles", c)):
                applied.append(f"social_profiles.{col}")
        if _tolerantly("social_profiles.share_photo", _add_share_photo):
            applied.append("social_profiles.share_photo")
        # Accounts from before the Terms existed stay NULL: they never ticked it.
        ts = "TIMESTAMP WITH TIME ZONE" if _dialect_name() == "postgresql" else "TIMESTAMP"
        if _tolerantly("users.terms_accepted_at",
                       lambda: _add_nullable_column("users", "terms_accepted_at", ts)):
            applied.append("users.terms_accepted_at")
        # Accounts from before this stay NULL; the app also counts any answer
        # already given as done, so nobody old is asked again.
        if _tolerantly("users.onboarded_at",
                       lambda: _add_nullable_column("users", "onboarded_at", ts)):
            applied.append("users.onboarded_at")
        # Всички заварени акаунти тръгват от версия 0 — числото важи само спрямо
        # само себе си, така че стойността по подразбиране не ощетява никого.
        # Акаунт през Google няма парола — колоната трябва да приема NULL.
        if _tolerantly("users.password_hash:nullable", _drop_password_not_null):
            applied.append("users.password_hash:nullable")
        if _tolerantly("users.token_version",
                       lambda: _add_column("users", "token_version", "INTEGER", "0")):
            applied.append("users.token_version")
        # FALSE, не 0: на SQLite двете са едно и също, а Postgres няма оператор
        # boolean = integer и грешката излиза чак на живо.
        if _tolerantly("scan_history.solved_unaided",
                       lambda: _add_column("scan_history", "solved_unaided", "BOOLEAN", "FALSE")):
            applied.append("scan_history.solved_unaided")
        if _tolerantly("users.phone:drop-unique", _drop_unique_phone_index):
            applied.append("users.phone:drop-unique")
        if _tolerantly("users.pending_phone",
                       lambda: _add_nullable_column("users", "pending_phone", "VARCHAR")):
            applied.append("users.pending_phone")
        if _tolerantly("users.role_chosen_at", lambda: _add_role_chosen_at(ts)):
            applied.append("users.role_chosen_at")
        if _tolerantly("verification_codes.failed_attempts",
                       lambda: _add_column("verification_codes", "failed_attempts", "INTEGER", "0")):
            applied.append("verification_codes.failed_attempts")
        # The full problem report form; reports from before it have none of these.
        for column, ddl in (("kind", "VARCHAR(20)"), ("expected", "VARCHAR"), ("frequency", "VARCHAR(20)")):
            if _tolerantly(f"problem_reports.{column}",
                           lambda c=column, d=ddl: _add_nullable_column("problem_reports", c, d)):
                applied.append(f"problem_reports.{column}")
        if _tolerantly("user_reports.note", lambda: _add_nullable_column("user_reports", "note", "VARCHAR")):
            applied.append("user_reports.note")
        # Подреждане на заварените имейли към смъкнатия вид, с който работи auth.py.
        normalized = _tolerantly("users.email:lower", _normalize_existing_emails)
        if normalized:
            applied.append(f"users.email:lower x{normalized}")
        usernames = _tolerantly("users.username:lower", _normalize_existing_usernames)
        if usernames:
            applied.append(f"users.username:lower x{usernames}")
        # Телефоните — същото подреждане, и чак след него уникалността върху
        # потвърдените, за да не се спъне индексът в номер, който още не е приведен.
        phones = _tolerantly("users.phone:canonical", _normalize_existing_phones)
        if phones:
            applied.append(f"users.phone:canonical x{phones}")
        if _tolerantly("ix_users_phone_verified", _create_verified_phone_unique_index):
            applied.append("ix_users_phone_verified")
        # Броячът на грешните кодове — уникалност на (акаунт, цел) там, където
        # таблицата е заварена и create_all() няма как да я поправи.
        if _tolerantly("uq_code_attempts_user_purpose", _create_code_attempts_unique_index):
            applied.append("uq_code_attempts_user_purpose")
        # One link per parent and child, one membership per class and student.
        for table, cols, name in (
            ("family_links", ["parent_user_id", "student_user_id"], "uq_family_link_pair"),
            ("classroom_members", ["classroom_id", "student_user_id"], "uq_classroom_member_pair"),
        ):
            if _tolerantly(name, lambda t=table, c=cols, n=name: _create_pair_unique_index(t, c, n)):
                applied.append(name)
        # "This person, newest first" — asked on every screen that lists anything.
        for table, name in (("focus_sessions", "ix_focus_sessions_user_created"),
                            ("scan_history", "ix_scan_history_user_created"),
                            ("hold_entries", "ix_hold_entries_user_created")):
            if _tolerantly(name, lambda t=table, n=name: _create_plain_index(t, ["user_id", "created_at"], n)):
                applied.append(name)
        if _tolerantly("codepurpose.sign_in", _add_sign_in_code_purpose):
            applied.append("codepurpose.sign_in")
    return applied
