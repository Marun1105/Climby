# test_rate_limit.py — по кого се брои лимитът.
#
# Пускане:  python -m pytest test_rate_limit.py -q
import os
import types

import pytest
from fastapi import HTTPException

os.environ.setdefault("JWT_SECRET", "test-secret")
os.environ["TRUSTED_PROXY_HOPS"] = "0"

import rate_limit  # noqa: E402


def _request(ip):
    """Най-малкото, което enforce() пипа от заявката."""
    return types.SimpleNamespace(
        client=types.SimpleNamespace(host=ip),
        headers={},
    )


def _user(uid):
    return types.SimpleNamespace(id=uid)


@pytest.fixture(autouse=True)
def _clean():
    rate_limit._hits.clear()
    yield
    rate_limit._hits.clear()


def _ask(request, user=None, times=1):
    for _ in range(times):
        rate_limit.enforce(request, "ask", max_calls=3, window_seconds=3600,
                           message="стига", user=user)


# --------------------------------------------------------------------------
# класната стая
# --------------------------------------------------------------------------

def test_one_classroom_does_not_share_one_quota():
    """Тридесет деца зад един адрес не са един клиент.

    Училището излиза в интернет през един публичен адрес. Докато лимитът се
    броеше по адрес, първите три въпроса в кабинета изяждаха часа на всички —
    и детето, което не е попитало нищо, чуваше "твърде много въпроси". Точно
    там, където приложението е предназначено да работи.
    """
    school = _request("77.77.77.77")
    _ask(school, user=_user("dete-1"), times=3)  # първото дете изчерпва своето

    with pytest.raises(HTTPException):
        _ask(school, user=_user("dete-1"))  # то самото е спряно — така трябва

    _ask(school, user=_user("dete-2"), times=3)  # съседът по чин е недокоснат
    _ask(school, user=_user("dete-30"), times=3)


def test_the_same_account_cannot_start_over_on_another_network():
    """Смяната на мрежата не бива да нулира квотата — инак лимитът е украса."""
    _ask(_request("10.0.0.1"), user=_user("същият"), times=3)
    with pytest.raises(HTTPException):
        _ask(_request("192.168.1.1"), user=_user("същият"))


def test_guests_still_share_the_address():
    """Без акаунт друго няма. Гостите зад един адрес се броят заедно — съзнателно."""
    school = _request("77.77.77.77")
    _ask(school, times=3)
    with pytest.raises(HTTPException):
        _ask(school)


# --------------------------------------------------------------------------
# преди вход
# --------------------------------------------------------------------------

def test_the_limits_before_login_stay_on_the_address():
    """Регистрация и вход НЕ бива да се броят по акаунт.

    Ключ по акаунт там не значи нищо: нападателят прави нов акаунт (или подава
    нов имейл) и защитата изчезва при всеки опит. Единственото, което остава
    общо за него, е адресът.
    """
    attacker = _request("6.6.6.6")
    for _ in range(5):
        rate_limit.enforce(attacker, "register", max_calls=5, window_seconds=3600,
                           message="стига")
    with pytest.raises(HTTPException):
        rate_limit.enforce(attacker, "register", max_calls=5, window_seconds=3600,
                           message="стига")


def test_an_account_key_and_an_address_key_never_collide():
    """Двете пространства са отделни, за да не отваря едното дупка в другото."""
    assert rate_limit._identity(_request("1.2.3.4"), None).startswith("ip:")
    assert rate_limit._identity(_request("1.2.3.4"), _user("x")).startswith("u:")


# --------------------------------------------------------------------------
# the shared table (SEC-05): one quota across workers and restarts
# --------------------------------------------------------------------------

@pytest.fixture
def table():
    import db
    import models
    db.Base.metadata.create_all(db.engine, tables=[models.RateHit.__table__])
    rate_limit._hits.clear()
    yield models.RateHit
    rate_limit._hits.clear()


def _forget_memory():
    """What a restart, or the next worker along, knows: nothing in memory."""
    dict.clear(rate_limit._hits)


def test_a_restart_does_not_forgive_the_hour(table):
    _ask(_request("10.0.0.9"), user=_user("restart"), times=3)
    _forget_memory()
    with pytest.raises(HTTPException) as refused:
        _ask(_request("10.0.0.9"), user=_user("restart"))
    assert refused.value.status_code == 429
    # the refusal cost nothing on either layer
    assert rate_limit.count("ask") == 3
    assert not rate_limit._hits.get(f"ask:u:restart")


def test_memory_stays_in_front_of_the_table(table):
    """A flood is stopped in memory; the table sees only the admitted calls."""
    for _ in range(50):
        try:
            _ask(_request("10.0.0.10"))
        except HTTPException:
            pass
    assert rate_limit.count("ask") == 3


def test_the_table_never_holds_an_address_or_an_account_id(table):
    import db
    _ask(_request("203.0.113.7"))
    _ask(_request("10.0.0.11"), user=_user("acct-42"))
    with db.SessionLocal() as s:
        stored = [w for (w,) in s.query(table.who).all()]
    assert len(stored) == 2
    assert not any("203.0.113.7" in w or "acct-42" in w for w in stored)


def test_forgive_takes_the_call_back_from_the_table(table):
    _ask(_request("10.0.0.12"), times=2)
    rate_limit.forgive(_request("10.0.0.12"), "ask")
    assert rate_limit.count("ask") == 1


def test_old_calls_are_deleted_from_the_table(table, monkeypatch):
    import db
    real = rate_limit.time.time
    monkeypatch.setattr(rate_limit.time, "time", lambda: real() - 7200)
    _ask(_request("10.0.0.13"))               # two hours ago
    monkeypatch.setattr(rate_limit.time, "time", real)
    monkeypatch.setattr(rate_limit, "_calls_since_cleanup", rate_limit._CLEANUP_EVERY - 1)
    monkeypatch.setattr(rate_limit, "_last_purge", real())
    _ask(_request("10.0.0.14"))               # the 500th call purges
    with db.SessionLocal() as s:
        assert s.query(table).count() == 1


def test_a_quiet_app_still_sweeps_the_table(table, monkeypatch):
    import db
    real = rate_limit.time.time
    monkeypatch.setattr(rate_limit.time, "time", lambda: real() - 7200)
    _ask(_request("10.0.0.16"))
    monkeypatch.setattr(rate_limit.time, "time", real)
    monkeypatch.setattr(rate_limit, "_calls_since_cleanup", 0)
    monkeypatch.setattr(rate_limit, "_last_purge", real() - rate_limit._PURGE_EVERY_SECONDS)
    _ask(_request("10.0.0.17"))               # ten minutes since the last sweep
    with db.SessionLocal() as s:
        assert s.query(table).count() == 1


def test_a_broken_table_leaves_the_memory_brake(table, monkeypatch):
    def broken():
        raise RuntimeError("database down")
    monkeypatch.setattr(rate_limit, "_session", broken)
    _ask(_request("10.0.0.15"), times=3)      # no 500, still counted in memory
    with pytest.raises(HTTPException):
        _ask(_request("10.0.0.15"))
