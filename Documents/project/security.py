# security.py — хеширане на пароли, JWT сесии, кодове за потвърждение
import os
import secrets
import string
import sys
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
import bcrypt

# bcrypt directly. passlib, which used to wrap it, has had no release since
# 2020 and broke on every bcrypt newer than 4.0 — it was holding the one
# library that guards the passwords on an old version. The hashes it wrote are
# ordinary bcrypt ("$2b$12$…"), so every existing password keeps working.
_BCRYPT_ROUNDS = 12   # what passlib used


def _secret(text: str) -> bytes:
    # bcrypt reads the first 72 bytes and no more. Older versions cut the rest
    # off silently, newer ones refuse; cutting here keeps both the old hashes
    # and long passwords working.
    return text.encode("utf-8")[:72]


def _hash(text: str) -> str:
    return bcrypt.hashpw(_secret(text), bcrypt.gensalt(rounds=_BCRYPT_ROUNDS)).decode("ascii")


def _verify(text: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(_secret(text), hashed.encode("ascii"))
    except (ValueError, TypeError, AttributeError):
        return False   # not a bcrypt hash at all

# Без зададен JWT_SECRET НЕ ползваме фиксирана стойност по подразбиране: тя стои в
# публичното repo, а всеки, който я знае, може да си направи валиден токен за чужд
# акаунт. Вместо това вдигаме случаен ключ за текущия процес — сесиите изтичат при
# рестарт (малко неудобство), но никой не може да ги подправи.
JWT_SECRET = os.environ.get("JWT_SECRET")
# Read by /healthz as "config" (SEC-16): whether the key came from the
# environment, never the key. On a real server a missing key is fatal (below).
JWT_SECRET_FROM_ENV = bool(JWT_SECRET)
if not JWT_SECRET:
    JWT_SECRET = secrets.token_urlsafe(48)
    print(
        "[security] ВНИМАНИЕ: JWT_SECRET не е зададен — ползвам временен случаен ключ. "
        "Всички сесии ще изтекат при рестарт. Задай JWT_SECRET в средата (Render → Environment).",
        file=sys.stderr,
    )
    if os.environ.get("DATABASE_URL"):
        # DATABASE_URL значи, че това не е нечия локална машина, а истинският
        # сървър — там ключът е случаен ЗА ВСЕКИ ПРОЦЕС поотделно. Render пуска
        # повече от един работник, така че токен, издаден от единия, се отхвърля
        # от другия и децата изхвърчат от профилите си без причина и без
        # закономерност: обновяват страницата и понякога са влезли, понякога не.
        _banner = "!" * 78
        for _line in (
            "",
            _banner,
            "[security] JWT_SECRET ЛИПСВА В ПРОДУКЦИОННА СРЕДА (открит е DATABASE_URL).",
            "[security] Всеки работен процес вдига СВОЙ случаен ключ, затова входовете",
            "[security] ще се разпадат на случаен принцип между процесите, а всяко",
            "[security] стартиране ще изхвърля всички навън.",
            "[security] Поправка: Render → Environment → JWT_SECRET = дълъг случаен низ",
            "[security] (напр. python -c \"import secrets; print(secrets.token_urlsafe(48))\"),",
            "[security] след което рестарт на услугата.",
            _banner,
            "",
        ):
            print(_line, file=sys.stderr)
        # The owner confirmed on 10 Dec 2026 that JWT_SECRET is set on Render
        # (SEC-16). So a missing key now stops the server at start-up: a failed
        # deploy that keeps the old build running is far better than a server
        # that signs children out at random.
        raise RuntimeError("JWT_SECRET is missing. Set it in Render → Environment.")
JWT_ALGORITHM = "HS256"
# Seven days that renew while the app is used (SEC-12, Design 7): an open app
# swaps its token for a fresh one at most once a day, so a person who uses
# Climby every week never sees the sign-in screen, and a lost laptop goes cold
# within a week.
JWT_EXPIRE_DAYS = 7

CODE_TTL_MINUTES = 15


# Passwords everyone already knows. "12345678" and "password1" pass the length
# rule and are the first things anyone guessing would try. The list is the ten
# thousand most common leaked passwords (tools/build_common_passwords.py);
# checked here, on the server, and by the app while the person types. Nothing
# is sent anywhere to check it.
def _load_common_passwords() -> frozenset:
    try:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "common_passwords.txt")
        with open(path, encoding="utf-8") as f:
            return frozenset(line.strip() for line in f if line.strip())
    except OSError:
        print("[security] common_passwords.txt is missing — common passwords are not being refused", file=sys.stderr)
        return frozenset()


COMMON_PASSWORDS = _load_common_passwords()
COMMON_PASSWORD_MESSAGE = "That password is one of the most commonly used ones and is easy to guess. Please choose another."


def is_common_password(password: str) -> bool:
    return (password or "").strip().lower() in COMMON_PASSWORDS


def hash_password(password: str) -> str:
    return _hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    # An account made with Google has no hash. Answering at once for it would
    # tell anyone timing the login which addresses sign in with Google (SEC-14),
    # so it pays for the same bcrypt round as everyone else, and fails.
    if not password_hash:
        _verify(password, DUMMY_PASSWORD_HASH)
        return False
    return _verify(password, password_hash)


# Хеш на случайна парола, която никой не знае и никога няма да бъде позната.
# Служи само за да има какво да сравнява входът, когато такъв акаунт няма:
# bcrypt е бавен нарочно и точно тази бавност издаваше кои адреси са
# регистрирани — с акаунт отговорът идваше за ~250 мс, без акаунт за ~5 мс.
# Сега и двата пътя минават през едно и също сравнение.
DUMMY_PASSWORD_HASH = _hash(secrets.token_urlsafe(32))


def generate_code() -> str:
    # secrets, не random: тези кодове потвърждават имейл и сменят парола. random е
    # Mersenne Twister — предвидим е, ако някой събере достатъчно негови изходи,
    # което тук би означавало превземане на чужд акаунт.
    return "".join(secrets.choice(string.digits) for _ in range(6))


def hash_code(code: str) -> str:
    return _hash(code)


def verify_code(code: str, code_hash: str) -> bool:
    return _verify(code, code_hash)


def code_expiry() -> datetime:
    return datetime.now(timezone.utc) + timedelta(minutes=CODE_TTL_MINUTES)


def create_access_token(user_id: str, token_version: int = 0) -> str:
    # "tv" е версията на сесиите за този акаунт. Токенът важи, само докато
    # съвпада с users.token_version — смяната на паролата вдига числото и с това
    # прекратява всички стари сесии. Без него откраднат токен си работеше още
    # тридесет дни, каквото и да прави собственикът на акаунта.
    payload = {
        "sub": user_id,
        "tv": int(token_version or 0),
        "iat": datetime.now(timezone.utc),
        "exp": datetime.now(timezone.utc) + timedelta(days=JWT_EXPIRE_DAYS),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_token_claims(token: str) -> Optional[dict]:
    """Връща целия payload, а не само "sub".

    Функцията нарочно е с ново име. Предишният ѝ вид връщаше идентификатора на
    потребителя и се подаваше право на db.get(User, ...); ако беше сменена само
    стойността, всяко невнимателно останало извикване щеше да продължи да се
    компилира и да се чупи чак по време на работа. С ново име такова извикване
    гърми веднага и на видимо място.
    """
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.PyJWTError:
        return None
