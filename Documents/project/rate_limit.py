# rate_limit.py — лек лимит, за да не може един клиент (или бот) да предизвика
# неограничени разходи за Anthropic API през /ask и /plan.
#
# Брои се по АКАУНТ, където има акаунт, и по адрес само преди вход и за гости.
# Причината е в _identity(): цяло училище излиза в интернет през един адрес.
#
# Two layers (SEC-05). Memory stays first: a bot flooding one key is stopped
# without a database write per request. Behind it, every admitted call is a
# row in rate_hits, so the quota holds across Render's workers and restarts.
# If the database is unreachable the memory brake still stands alone.
import hashlib
import hmac
import logging
import os
import time
from collections import defaultdict
from threading import Lock

from fastapi import HTTPException, Request

log = logging.getLogger("climby.rate_limit")


class _Hits(defaultdict):
    """The memory layer. clear() forgets the database rows as well, so a test
    that starts from a clean slate gets one on both layers."""

    def clear(self):
        super().clear()
        _clear_rows()


_lock = Lock()
_hits: dict[str, list] = _Hits(list)
# Прозорецът на всяка кофа се помни отделно. Ключовете на всички кофи стоят в един
# речник, а изтичат по различно време: "register" е с час, "login" — с петнайсет
# минути. Ако чистенето реши кой ключ е стар по прозореца на кофата, която случайно
# го е задействала, дългите лимити мълчаливо се съкращават до най-късия в приложението.
_bucket_windows: dict[str, int] = {}

# Колко обратни проксита стоят пред приложението (Render = 1). Всяко прокси ДОБАВЯ
# истинския адрес най-отдясно в X-Forwarded-For, затова броим отдясно наляво.
# Лявата част на заглавката е изцяло под контрола на клиента — ако я четем оттам,
# всеки може да сложи произволен адрес на всяка заявка и лимитът става безсмислен.
# 0 = не се доверяваме на заглавката изобщо (локално, без прокси).
def _int_env(name: str, default: int) -> int:
    # Празна стойност в таблото на Render не е същото като липсваща променлива:
    # int("") хвърля ValueError още при import и сървърът изобщо не тръгва.
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default  # непопълнена е нормално — мълчим
    try:
        return int(raw.strip())
    except ValueError:
        log.warning(f"{name}={raw!r} не е число — ползвам {default}.")
        return default


TRUSTED_PROXY_HOPS = _int_env("TRUSTED_PROXY_HOPS", 1)


def _client_key(request: Request) -> str:
    direct = request.client.host if request.client else "unknown"
    if TRUSTED_PROXY_HOPS <= 0:
        return direct

    fwd = request.headers.get("x-forwarded-for")
    if not fwd:
        return direct

    parts = [p.strip() for p in fwd.split(",") if p.strip()]
    if not parts:
        return direct
    # Вземаме адреса, добавен от най-близкото доверено прокси; ако заглавката е
    # по-къса от очакваното, падаме до най-левия наличен, но никога по-наляво.
    index = max(0, len(parts) - TRUSTED_PROXY_HOPS)
    return parts[index]


# Клиентите се сменят постоянно, а ключовете им иначе стоят завинаги в паметта —
# чистим изтеклите наведнъж, вместо при всяка заявка.
_CLEANUP_EVERY = 500
_calls_since_cleanup = 0
# On a quiet day 500 calls can take a week, and the privacy policy says a
# count is deleted once its window has passed: the table is also swept at
# least this often.
_PURGE_EVERY_SECONDS = 600
_last_purge = 0.0


def _evict_stale(now: float) -> None:
    # Ключът е "кофа:адрес", а адресът може сам да съдържа двоеточие (IPv6),
    # затова режем само по първото.
    stale = []
    for key, hits in _hits.items():
        window = _bucket_windows.get(key.split(":", 1)[0])
        if window is None:
            continue  # непозната кофа — по-добре да заеме малко памет, отколкото да падне рано
        if not hits or hits[-1] < now - window:
            stale.append(key)
    for key in stale:
        del _hits[key]


def _who(identity: str) -> str:
    """What the database stores instead of the account id or the address.

    Addresses never left this process's memory before; in a table they would
    be new personal data. A keyed hash still tells two callers apart.
    """
    import security
    digest = hmac.new(security.JWT_SECRET.encode(), identity.encode(), hashlib.sha256)
    return digest.hexdigest()[:32]


def _session():
    from db import SessionLocal
    return SessionLocal()


def _clear_rows() -> None:
    from models import RateHit
    try:
        with _session() as db:
            db.query(RateHit).delete()
            db.commit()
    except Exception:  # the table may not exist yet in a bare test process
        pass


def _purge(db, now: float) -> None:
    from models import RateHit
    db.query(RateHit).filter(RateHit.at + RateHit.window_seconds < now).delete(
        synchronize_session=False)


def _admit_in_db(bucket: str, identity: str, max_calls: int, window_seconds: int,
                 now: float, purge: bool) -> bool:
    """Count this call in the shared table. False means over the limit.

    Count-then-insert is not atomic, so two workers racing can let one call
    too many through. For a brake that is fine. Any database error lets the
    call through: the memory layer has already counted it, and a Neon hiccup
    must not turn every limited route into a 500.
    """
    from models import RateHit
    from sqlalchemy import func
    who = _who(identity)
    try:
        with _session() as db:
            if purge:
                _purge(db, now)
            used = (db.query(func.count(RateHit.id))
                    .filter(RateHit.bucket == bucket, RateHit.who == who,
                            RateHit.at > now - window_seconds)
                    .scalar())
            if used >= max_calls:
                db.commit()  # keep the purge
                return False
            db.add(RateHit(bucket=bucket, who=who, at=now, window_seconds=window_seconds))
            db.commit()
            return True
    except Exception as exc:
        log.warning("rate limit table unavailable, memory only: %s", type(exc).__name__)
        return True


def _forgive_in_db(bucket: str, identity: str) -> None:
    from models import RateHit
    from sqlalchemy import func
    who = _who(identity)
    try:
        with _session() as db:
            newest = (db.query(func.max(RateHit.id))
                      .filter(RateHit.bucket == bucket, RateHit.who == who).scalar())
            if newest is not None:
                db.query(RateHit).filter(RateHit.id == newest).delete()
                db.commit()
    except Exception as exc:
        log.warning("rate limit table unavailable, memory only: %s", type(exc).__name__)


def count(bucket: str) -> int:
    """How many calls the shared table holds for a bucket (for tests and /healthz)."""
    from models import RateHit
    from sqlalchemy import func
    with _session() as db:
        return db.query(func.count(RateHit.id)).filter(RateHit.bucket == bucket).scalar()


def _identity(request: Request, user) -> str:
    """По кого се брои лимитът: по акаунта, ако има такъв, инак по адреса.

    Адресът е единственото, с което разполагаме преди вход — но е ужасен начин да
    се брои СЛЕД него. Тридесет ученици в един кабинет излизат в интернет през
    един публичен адрес: първите трима изчерпват часа, а тридесет и първото дете,
    което не е попитало нищо, чува "твърде много въпроси". Точно в класната стая,
    тоест точно там, където приложението е предназначено да работи.

    Затова където има акаунт, броим по акаунта. Адресът остава за гостите и за
    всичко ПРЕДИ вход (регистрация, вход, забравена парола) — там ключ по акаунт
    не значи нищо: нападателят просто прави нов акаунт, а защитата изчезва.
    """
    if user is not None and getattr(user, "id", None):
        return f"u:{user.id}"
    return f"ip:{_client_key(request)}"


def enforce(request: Request, bucket: str, max_calls: int, window_seconds: int,
            message: str, user=None) -> None:
    global _calls_since_cleanup, _last_purge
    identity = _identity(request, user)
    key = f"{bucket}:{identity}"
    now = time.time()
    purge = False
    with _lock:
        # Записваме прозореца, преди да е създаден ключ на тази кофа — така чистенето
        # никога не среща ключ, за който не знае по колко време изтича.
        _bucket_windows[bucket] = window_seconds

        # Броят се и отхвърлените заявки: това е ритъм на чистенето, а не квота.
        # Безопасно е само защото всяка кофа вече се чисти със собствения си прозорец.
        _calls_since_cleanup += 1
        if _calls_since_cleanup >= _CLEANUP_EVERY:
            _calls_since_cleanup = 0
            _evict_stale(now)
            purge = True
        if now - _last_purge >= _PURGE_EVERY_SECONDS:
            purge = True
        if purge:
            _last_purge = now

        hits = _hits[key]
        cutoff = now - window_seconds
        while hits and hits[0] < cutoff:
            hits.pop(0)
        if len(hits) >= max_calls:
            raise HTTPException(429, message)
        hits.append(now)

    # The table is asked only once memory has let the call through, and outside
    # the lock: a slow database must not hold up every other request.
    if not _admit_in_db(bucket, identity, max_calls, window_seconds, now, purge):
        with _lock:
            hits = _hits.get(key)
            if hits and now in hits:
                hits.remove(now)  # refused calls cost nothing, as in memory
        raise HTTPException(429, message)


def forgive(request: Request, bucket: str, user=None) -> None:
    """Take back the most recent hit for this caller.

    The in-memory brake must stay first — it is what stands between a bot and
    the database — so the daily budget is checked after it. When the budget
    then refuses, the hit is returned: a call that spent nothing should cost
    nothing, or the hour after the reset is spent on 429s.
    """
    identity = _identity(request, user)
    key = f"{bucket}:{identity}"
    with _lock:
        hits = _hits.get(key)
        if hits:
            hits.pop()
    _forgive_in_db(bucket, identity)
