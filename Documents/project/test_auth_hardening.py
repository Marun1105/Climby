# test_auth_hardening.py — тестовете за поправките по вход и потвърждение.
#
# Всеки тест тук описва конкретен начин, по който чужд акаунт можеше да бъде
# взет или блокиран, а не просто "работи ли ендпойнтът". Затова имената им са
# дълги: важното е какво НЕ бива да може да се случи.
#
# Както в test_smoke.py, базата се подменя ОЩЕ преди внасянето на server.py —
# иначе тестовете биха писали в истинския climby.db.
import os
import tempfile
import time
from datetime import datetime, timedelta, timezone

import pytest

_tmp_db = os.path.join(tempfile.mkdtemp(), "hardening.db")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp_db}"
os.environ["JWT_SECRET"] = "test-secret-test-secret-test-secret"
os.environ["TRUSTED_PROXY_HOPS"] = "0"

import jwt  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import func, text  # noqa: E402

import auth  # noqa: E402
import email_service  # noqa: E402
import rate_limit  # noqa: E402
import security  # noqa: E402
import server  # noqa: E402
import sms_service  # noqa: E402
from db import SessionLocal, engine  # noqa: E402
from models import CodePurpose, LoginThrottle, User, VerificationCode  # noqa: E402

client = TestClient(server.app)


@pytest.fixture(autouse=True)
def _clear_rate_limits():
    # Лимитът по IP е за истински нападател, не за тестовете — иначе третият
    # тест в реда би падал заради втория.
    rate_limit._hits.clear()
    yield
    rate_limit._hits.clear()


@pytest.fixture
def codes(monkeypatch):
    """Прихваща кодовете, които иначе биха тръгнали по имейл или SMS."""
    sent = []
    monkeypatch.setattr(email_service, "send_verification_email", lambda to, code: sent.append(code))
    monkeypatch.setattr(email_service, "send_reset_email", lambda to, code: sent.append(code))
    monkeypatch.setattr(sms_service, "send_verification_sms", lambda to, code: sent.append(code))
    monkeypatch.setattr(sms_service, "send_reset_sms", lambda to, code: sent.append(code))
    return sent


def test_sign_up_needs_the_terms_ticked_and_remembers_when():
    res = _register("no-terms@example.com", accept_terms=False)
    assert res.status_code == 400 and "Terms" in res.json()["detail"]
    db = SessionLocal()
    assert db.query(User).filter(User.email == "no-terms@example.com").first() is None
    db.close()

    assert _register("terms@example.com").status_code == 200
    db = SessionLocal()
    assert db.query(User).filter(User.email == "terms@example.com").first().terms_accepted_at is not None
    db.close()


def _register(email, password="testpass123", **extra):
    rate_limit._hits.clear()
    phone_suffix = str(sum((index + 1) * ord(char) for index, char in enumerate(email)) % 10_000_000_000).zfill(10)
    body = {
        "display_name": "Тест",
        "email": email,
        "phone": "+1" + phone_suffix,
        "password": password,
        "accept_terms": True,
    }
    body.update(extra)
    return client.post("/auth/register", json=body)


def _find(email):
    db = SessionLocal()
    try:
        return db.query(User).filter(func.lower(User.email) == email.strip().lower()).first()
    finally:
        db.close()


def _mark_verified(email):
    db = SessionLocal()
    try:
        u = db.query(User).filter(func.lower(User.email) == email.strip().lower()).first()
        u.is_email_verified = True
        u.is_phone_verified = True
        db.commit()
    finally:
        db.close()


def _login(email, password="testpass123"):
    rate_limit._hits.clear()
    return client.post("/auth/login", json={"email": email, "password": password})


def _account(email, password="testpass123", **extra):
    assert _register(email, password, **extra).status_code == 200
    _mark_verified(email)
    res = _login(email, password)
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


# --------------------------------------------------------------- имейл (1)

def test_the_same_mailbox_cannot_get_two_accounts():
    # Точният случай от продукцията: EmailStr смъква домейна, но не и името
    # преди кучето, и "Ivan@Abv.bg" минаваше за друг адрес.
    # Отговорът е нарочно еднакъв и за трите: екранът не издава кой адрес е зает
    # (виж test_register_does_not_reveal_which_addresses_exist). Че вторият и
    # третият опит НЕ са направили акаунт, се вижда от базата отдолу.
    assert _register("Ivan@Abv.bg").status_code == 200
    assert _register("ivan@abv.bg").status_code == 200
    assert _register("  IVAN@ABV.BG  ").status_code == 200

    db = SessionLocal()
    try:
        assert db.query(User).filter(func.lower(User.email) == "ivan@abv.bg").count() == 1
    finally:
        db.close()


def test_email_is_stored_lowercase():
    _register("MiXeD@Example.COM")
    assert _find("mixed@example.com").email == "mixed@example.com"


def test_login_ignores_capitalisation():
    _account("Case@Example.com")
    for spelling in ("Case@Example.com", "case@example.com", "CASE@EXAMPLE.COM"):
        assert _login(spelling).status_code == 200, spelling


def test_username_can_be_used_to_sign_in_case_insensitively():
    assert _register("username@example.com", username="Climby.User").status_code == 200
    _mark_verified("username@example.com")
    for spelling in ("Climby.User", "climby.user", "CLIMBY.USER"):
        res = client.post("/auth/login", json={
            "identifier": spelling, "password": "testpass123",
        })
        assert res.status_code == 200, (spelling, res.text)


def test_a_confirmed_email_signs_in_without_waiting_for_an_sms(codes):
    """SMS is not configured on Render. When the token waited for an SMS code,
    every new account could be created and never used."""
    assert _register("sms-required@example.com", username="sms.user").status_code == 200
    email_result = client.post("/auth/verify-email", json={"password": "testpass123", 
        "email": "sms-required@example.com", "code": codes[-1],
    })
    assert email_result.status_code == 200, email_result.text
    assert email_result.json()["token"]
    accepted = client.post("/auth/login", json={
        "identifier": "sms.user", "password": "testpass123",
    })
    assert accepted.status_code == 200, accepted.text
    assert not _find("sms-required@example.com").is_phone_verified


def test_the_phone_number_is_optional_at_sign_up(codes):
    rate_limit._hits.clear()
    res = client.post("/auth/register", json={"accept_terms": True, 
        "display_name": "Без телефон", "email": "no-phone@example.com", "password": "testpass123",
    })
    assert res.status_code == 200, res.text
    assert _find("no-phone@example.com").phone is None


def test_an_unconfirmed_phone_never_blocks_a_sign_in():
    """Accounts that typed a number once and never got the SMS were locked out."""
    assert _register("unconfirmed-phone@example.com").status_code == 200
    db = SessionLocal()
    try:
        u = db.query(User).filter(User.email == "unconfirmed-phone@example.com").first()
        u.is_email_verified = True
        u.is_phone_verified = False
        db.commit()
    finally:
        db.close()
    assert _login("unconfirmed-phone@example.com").status_code == 200


def test_resending_the_phone_code_says_nothing_about_the_account(monkeypatch, codes):
    """Unauthenticated: the reply must not tell a real account from a made-up
    address, or a failed SMS from a sent one."""
    assert _register("sms-retry@example.com").status_code == 200
    assert client.post("/auth/verify-email", json={"password": "testpass123", 
        "email": "sms-retry@example.com", "code": codes[-1],
    }).status_code == 200

    def fail_delivery(phone, code):
        raise RuntimeError("SMS provider unavailable")

    monkeypatch.setattr(sms_service, "send_verification_sms", fail_delivery)
    real_failed = client.post("/auth/resend-registration-phone", json={"email": "sms-retry@example.com"})
    unknown = client.post("/auth/resend-registration-phone", json={"email": "nobody-here@example.com"})
    monkeypatch.setattr(sms_service, "send_verification_sms", lambda phone, code: codes.append(code))
    before = len(codes)
    real_sent = client.post("/auth/resend-registration-phone", json={"email": "sms-retry@example.com"})
    assert real_failed.status_code == unknown.status_code == real_sent.status_code == 200
    assert real_failed.json() == unknown.json() == real_sent.json() == {"status": "ok"}
    assert len(codes) == before + 1, "the code still goes out to the real account"


def test_invalid_and_expired_registration_sms_codes_do_not_verify_phone(codes):
    assert _register("sms-invalid@example.com").status_code == 200
    assert client.post("/auth/verify-email", json={"password": "testpass123", 
        "email": "sms-invalid@example.com", "code": codes[-1],
    }).status_code == 200
    assert client.post("/auth/resend-registration-phone",
                       json={"email": "sms-invalid@example.com"}).status_code == 200
    assert client.post("/auth/verify-registration-phone", json={
        "email": "sms-invalid@example.com", "code": "000000",
    }).status_code == 400

    db = SessionLocal()
    try:
        row = (
            db.query(VerificationCode)
            .filter(
                VerificationCode.user_id == _find("sms-invalid@example.com").id,
                VerificationCode.purpose == CodePurpose.verify_phone,
                VerificationCode.used.is_(False),
            )
            .one()
        )
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    finally:
        db.close()

    expired = client.post("/auth/verify-registration-phone", json={
        "email": "sms-invalid@example.com", "code": codes[-1],
    })
    assert expired.status_code == 400
    assert not _find("sms-invalid@example.com").is_phone_verified


def test_adding_a_phone_without_sms_answers_503_not_500(monkeypatch):
    headers = _account("add-phone-down@example.com")

    def down(phone, code):
        raise RuntimeError("SMS delivery is not configured.")

    monkeypatch.setattr(sms_service, "send_verification_sms", down)
    res = client.post("/auth/phone", json={"phone": "+359888777009"}, headers=headers)
    assert res.status_code == 503
    assert "SMS" in res.json()["detail"]


def test_sms_reset_answers_the_same_for_known_and_unknown_numbers(monkeypatch, codes):
    """A raise for registered numbers only told anyone which numbers have accounts."""
    headers = _account("reset-known@example.com")
    client.post("/auth/phone", json={"phone": "+359888777010"}, headers=headers)
    assert client.post("/auth/verify-phone", json={"code": codes[-1]}, headers=headers).status_code == 200

    def down(phone, code):
        raise RuntimeError("SMS delivery failed.")

    monkeypatch.setattr(sms_service, "send_reset_sms", down)
    rate_limit._hits.clear()
    known = client.post("/auth/forgot-password", json={"channel": "sms", "contact": "+359888777010"})
    unknown = client.post("/auth/forgot-password", json={"channel": "sms", "contact": "+359888777011"})
    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json()


def test_sms_delivery_fails_closed_when_production_is_not_configured(monkeypatch):
    monkeypatch.setattr(sms_service, "TWILIO_SID", None)
    monkeypatch.setattr(sms_service, "TWILIO_TOKEN", None)
    monkeypatch.setattr(sms_service, "TWILIO_FROM", None)
    monkeypatch.setenv("CLIMBY_ENV", "production")
    monkeypatch.delenv("RENDER", raising=False)
    with pytest.raises(RuntimeError, match="not configured"):
        sms_service.send_verification_sms("+15550000011", "123456")


def test_a_legacy_mixed_case_row_is_still_found(codes):
    # Заварен ред от Render, записан преди нормализацията. Търсенето трябва да
    # го намира — иначе поправката щеше да заключи точно тези хора отвън.
    _register("legacy@example.com")
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET email = 'Legacy@Example.com' "
                          "WHERE lower(email) = 'legacy@example.com'"))
    _mark_verified("legacy@example.com")

    assert _login("legacy@example.com").status_code == 200
    codes.clear()
    res = client.post("/auth/forgot-password", json={"channel": "email", "contact": "LEGACY@EXAMPLE.COM"})
    assert res.status_code == 200
    assert len(codes) == 1, "заварен акаунт с главни букви трябва да получи код"


def test_bulgarian_phone_spellings_collapse_to_one_number():
    assert auth.normalize_phone("0888 123 456") == "+359888123456"
    assert auth.normalize_phone("+359 888 123 456") == "+359888123456"
    assert auth.normalize_phone("00359888123456") == "+359888123456"
    assert auth.normalize_phone("(0888) 123-456") == "+359888123456"


def test_remote_postgres_urls_require_tls_without_losing_credentials():
    from db import _require_postgres_tls

    secure = _require_postgres_tls("postgresql://climby:secret@db.example.test/app")
    assert "sslmode=require" in secure
    assert "climby:secret@" in secure
    assert "***" not in secure
    assert "sslmode=disable" not in _require_postgres_tls(
        "postgresql://climby:secret@db.example.test/app?sslmode=disable"
    )
    assert _require_postgres_tls("postgresql://climby:secret@localhost/app") == (
        "postgresql://climby:secret@localhost/app"
    )
    assert _require_postgres_tls("sqlite:///./climby.db") == "sqlite:///./climby.db"
    # чужд номер остава както е дошъл — не се правим, че го разбираме
    assert auth.normalize_phone("+442071234567") == "+442071234567"
    assert auth.normalize_phone(None) is None


# --------------------------------------------------------- кодове (2)

def test_a_new_code_invalidates_the_previous_one(codes):
    _account("codes@example.com")
    codes.clear()
    for _ in range(3):
        rate_limit._hits.clear()
        client.post("/auth/forgot-password", json={"channel": "email", "contact": "codes@example.com"})
    assert len(codes) == 3

    user = _find("codes@example.com")
    db = SessionLocal()
    try:
        alive = db.query(VerificationCode).filter(
            VerificationCode.user_id == user.id,
            VerificationCode.purpose == CodePurpose.reset_password,
            VerificationCode.used.is_(False),
        ).count()
    finally:
        db.close()
    assert alive == 1, "само последният код бива да е валиден"

    # старият код вече не сменя парола
    rate_limit._hits.clear()
    old = client.post("/auth/reset-password", json={
        "channel": "email", "contact": "codes@example.com",
        "code": codes[0], "new_password": "stolenpass1",
    })
    assert old.status_code == 400
    # а последният — сменя
    rate_limit._hits.clear()
    fresh = client.post("/auth/reset-password", json={
        "channel": "email", "contact": "codes@example.com",
        "code": codes[-1], "new_password": "freshpass1",
    })
    assert fresh.status_code == 200, fresh.text


def test_wrong_codes_spoil_the_code_but_never_lock_the_owner_out(codes):
    """SEC-04. The lock used to be per account: anyone who knew a child's
    address could send five wrong codes, and the child's own correct code was
    refused for fifteen minutes, over and over. Now the wrong guesses spoil
    only that code, and a new one works at once."""
    _account("bruteforce@example.com")
    codes.clear()
    client.post("/auth/forgot-password", json={"channel": "email", "contact": "bruteforce@example.com"})
    spoilt = codes[-1]

    statuses = []
    for _ in range(auth.MAX_CODE_ATTEMPTS):
        rate_limit._hits.clear()
        statuses.append(client.post("/auth/reset-password", json={
            "channel": "email", "contact": "bruteforce@example.com",
            "code": "000000", "new_password": "guessedpass1",
        }))
    assert [r.status_code for r in statuses] == [400] * auth.MAX_CODE_ATTEMPTS
    assert "new one" in statuses[-1].json()["detail"]

    # the guessed-at code is dead, even typed correctly...
    rate_limit._hits.clear()
    assert client.post("/auth/reset-password", json={
        "channel": "email", "contact": "bruteforce@example.com",
        "code": spoilt, "new_password": "realownerpw1",
    }).status_code == 400
    # ...and the owner just asks for another, which works straight away
    rate_limit._hits.clear()
    client.post("/auth/forgot-password", json={"channel": "email", "contact": "bruteforce@example.com"})
    rate_limit._hits.clear()
    assert client.post("/auth/reset-password", json={
        "channel": "email", "contact": "bruteforce@example.com",
        "code": codes[-1], "new_password": "realownerpw1",
    }).status_code == 200


def test_codes_are_capped_per_account_per_hour(codes):
    """Without a cap, "spoil a code, ask for another" is unlimited guessing."""
    _account("codecap@example.com")
    codes.clear()
    for _ in range(auth.MAX_CODES_PER_HOUR + 2):
        rate_limit._hits.clear()
        res = client.post("/auth/forgot-password", json={"channel": "email", "contact": "codecap@example.com"})
        assert res.status_code == 200 and "If that account exists" in res.json()["message"]
    assert len(codes) == auth.MAX_CODES_PER_HOUR, "the same answer, but nothing more is sent"


def test_two_mistyped_codes_do_not_lock_anyone_out(codes):
    # Детето, което бърка — а то бърка — трябва да успее от третия път.
    _account("typo@example.com")
    codes.clear()
    client.post("/auth/forgot-password", json={"channel": "email", "contact": "typo@example.com"})
    for _ in range(2):
        rate_limit._hits.clear()
        assert client.post("/auth/reset-password", json={
            "channel": "email", "contact": "typo@example.com",
            "code": "000000", "new_password": "somethingnew1",
        }).status_code == 400
    rate_limit._hits.clear()
    ok = client.post("/auth/reset-password", json={
        "channel": "email", "contact": "typo@example.com",
        "code": codes[-1], "new_password": "somethingnew1",
    })
    assert ok.status_code == 200, ok.text


def test_a_code_spoilt_by_guesses_is_reported_plainly_to_its_signed_in_owner(codes):
    """Where we know who is asking (a signed-in phone check), say what happened."""
    headers = _account("spoilt-phone@example.com")
    rate_limit._hits.clear()
    client.post("/auth/phone", json={"phone": "+359888777030"}, headers=headers)
    res = None
    for _ in range(auth.MAX_CODE_ATTEMPTS):
        rate_limit._hits.clear()
        res = client.post("/auth/verify-phone", json={"code": "000000"}, headers=headers)
    assert res.status_code == 400 and "Ask for a new one" in res.json()["detail"]


# ------------------------------------------------ изброяване на акаунти (3)

def test_resend_code_answers_the_same_for_known_and_unknown_addresses():
    _register("enum-known@example.com")
    rate_limit._hits.clear()
    known = client.post("/auth/resend-code", json={"email": "enum-known@example.com"})
    rate_limit._hits.clear()
    unknown = client.post("/auth/resend-code", json={"email": "enum-nobody@example.com"})
    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json()


def test_verify_email_answers_the_same_for_known_and_unknown_addresses():
    _register("enum2-known@example.com")
    rate_limit._hits.clear()
    known = client.post("/auth/verify-email", json={"password": "testpass123", "email": "enum2-known@example.com", "code": "123456"})
    rate_limit._hits.clear()
    unknown = client.post("/auth/verify-email", json={"password": "testpass123", "email": "enum2-nobody@example.com", "code": "123456"})
    assert known.status_code == unknown.status_code == 400
    assert known.json() == unknown.json()

    # и вече потвърденият акаунт не се отличава по отговора си
    _mark_verified("enum2-known@example.com")
    rate_limit._hits.clear()
    done = client.post("/auth/verify-email", json={"password": "testpass123", "email": "enum2-known@example.com", "code": "123456"})
    assert (done.status_code, done.json()) == (400, unknown.json())


def test_login_takes_similar_time_for_registered_and_unregistered_addresses():
    # Преди поправката несъществуващият адрес се връщаше без нито едно bcrypt
    # сравнение: ~5 мс срещу ~250 мс. Никакъв текст не крие такава разлика.
    _account("timing@example.com")

    def median_ms(email):
        xs = []
        for _ in range(5):
            rate_limit._hits.clear()
            t = time.perf_counter()
            client.post("/auth/login", json={"email": email, "password": "wrong-password-here"})
            xs.append((time.perf_counter() - t) * 1000)
        xs.sort()
        return xs[len(xs) // 2]

    known = median_ms("timing@example.com")
    unknown = median_ms("timing-nobody@example.com")
    # прагът е широк нарочно — тестът пази реда на величината, не милисекунди
    assert 0.4 < unknown / known < 2.5, f"registered {known:.1f} ms vs unknown {unknown:.1f} ms"


# ------------------------------------------------------ телефон (4)

def test_an_unverified_phone_claim_does_not_block_the_real_owner():
    squatter = _account("squatter@example.com")
    rate_limit._hits.clear()
    assert client.post("/auth/phone", json={"phone": "+359888777001"}, headers=squatter).status_code == 200

    owner = _account("owner@example.com")
    rate_limit._hits.clear()
    res = client.post("/auth/phone", json={"phone": "0888777001"}, headers=owner)
    assert res.status_code == 200, res.text


def test_a_verified_phone_is_taken(codes):
    owner = _account("phone-owner@example.com")
    codes.clear()
    rate_limit._hits.clear()
    client.post("/auth/phone", json={"phone": "+359888777002"}, headers=owner)
    rate_limit._hits.clear()
    assert client.post("/auth/verify-phone", json={"code": codes[-1]}, headers=owner).status_code == 200

    other = _account("phone-other@example.com")
    free = _account("phone-free@example.com")
    rate_limit._hits.clear()
    # SEC-15: a taken number and a free one get the same answer...
    res = client.post("/auth/phone", json={"phone": "0888777002"}, headers=other)
    same = client.post("/auth/phone", json={"phone": "0888777099"}, headers=free)
    assert res.status_code == same.status_code == 200 and res.json() == same.json()
    # ...and "taken" is said only once the code proves the number is yours
    rate_limit._hits.clear()
    res = client.post("/auth/verify-phone", json={"code": codes[-2]}, headers=other)
    assert res.status_code == 400 and "another account" in res.json()["detail"]
    assert _find("phone-other@example.com").phone != "+359888777002"
    # the owner keeps it
    assert _find("phone-owner@example.com").is_phone_verified


def test_sign_up_does_not_say_whether_a_phone_number_has_an_account(codes):
    owner = _account("su-phone-owner@example.com")
    codes.clear()
    rate_limit._hits.clear()
    client.post("/auth/phone", json={"phone": "+359888777011"}, headers=owner)
    client.post("/auth/verify-phone", json={"code": codes[-1]}, headers=owner)
    rate_limit._hits.clear()
    taken = _register("su-phone-a@example.com", phone="+359888777011")
    free = _register("su-phone-b@example.com", phone="+359888777012")
    assert taken.status_code == free.status_code and taken.json() == free.json()


def test_reset_by_sms_requires_a_verified_phone(codes):
    holder = _account("sms-holder@example.com")
    rate_limit._hits.clear()
    client.post("/auth/phone", json={"phone": "+359888777003"}, headers=holder)
    # номерът стои в профила, но НЕ е потвърден

    codes.clear()
    rate_limit._hits.clear()
    assert client.post("/auth/forgot-password",
                       json={"channel": "sms", "contact": "+359888777003"}).status_code == 200
    assert codes == [], "непотвърден номер не бива да получава код за смяна на парола"

    # и самата смяна не бива да намира акаунта по непотвърден номер
    user = _find("sms-holder@example.com")
    db = SessionLocal()
    try:
        db.add(VerificationCode(user_id=user.id, purpose=CodePurpose.reset_password,
                                code_hash=security.hash_code("424242"),
                                expires_at=security.code_expiry()))
        db.commit()
    finally:
        db.close()
    rate_limit._hits.clear()
    res = client.post("/auth/reset-password", json={
        "channel": "sms", "contact": "+359888777003",
        "code": "424242", "new_password": "takenover12",
    })
    assert res.status_code == 400
    assert security.verify_password("testpass123", _find("sms-holder@example.com").password_hash), (
        "the rejected SMS reset must leave the original password intact"
    )


# ------------------------------------- смяна на потвърден телефон (PRI-01)

@pytest.fixture
def texts(monkeypatch):
    """Like `codes`, but keeps the number each SMS went to as well."""
    sent = []
    monkeypatch.setattr(sms_service, "send_verification_sms", lambda to, code: sent.append((to, code)))
    monkeypatch.setattr(sms_service, "send_reset_sms", lambda to, code: sent.append((to, code)))
    return sent


def _phone_state(email):
    user = _find(email)
    return user.phone, user.pending_phone, user.is_phone_verified


def test_a_new_number_waits_until_its_code_is_right(texts):
    headers = _account("phone-change@example.com")
    old_phone, _, verified = _phone_state("phone-change@example.com")
    assert verified and old_phone

    rate_limit._hits.clear()
    res = client.post("/auth/phone", json={"phone": "0888777020"}, headers=headers)
    assert res.status_code == 200, res.text
    assert texts[-1][0] == "+359888777020", "the code goes to the NEW number"
    assert _phone_state("phone-change@example.com") == (old_phone, "+359888777020", True)
    assert client.get("/auth/me", headers=headers).json()["pending_phone"] == "+359888777020"

    # While the new number waits, the verified one still resets the password.
    texts.clear()
    rate_limit._hits.clear()
    client.post("/auth/forgot-password", json={"channel": "sms", "contact": old_phone})
    assert [to for to, _ in texts] == [old_phone]
    # ...and the pending one does not: it has proved nothing yet.
    texts.clear()
    rate_limit._hits.clear()
    client.post("/auth/forgot-password", json={"channel": "sms", "contact": "+359888777020"})
    assert texts == []

    rate_limit._hits.clear()
    client.post("/auth/phone", json={"phone": "0888777020"}, headers=headers)
    right = texts[-1][1]
    wrong = "000000" if right != "000000" else "111111"
    rate_limit._hits.clear()
    assert client.post("/auth/verify-phone", json={"code": wrong}, headers=headers).status_code == 400
    assert _phone_state("phone-change@example.com") == (old_phone, "+359888777020", True)

    rate_limit._hits.clear()
    assert client.post("/auth/verify-phone", json={"code": right}, headers=headers).status_code == 200
    assert _phone_state("phone-change@example.com") == ("+359888777020", None, True)


def test_a_failed_sms_keeps_the_verified_phone(monkeypatch):
    headers = _account("phone-sms-down@example.com")
    before = _phone_state("phone-sms-down@example.com")

    def down(to, code):
        raise RuntimeError("provider down")

    monkeypatch.setattr(sms_service, "send_verification_sms", down)
    rate_limit._hits.clear()
    res = client.post("/auth/phone", json={"phone": "0888777021"}, headers=headers)
    assert res.status_code == 503
    phone, _, verified = _phone_state("phone-sms-down@example.com")
    assert (phone, verified) == (before[0], True), "an SMS outage must not cost the verified number"


def test_re_entering_the_verified_number_sends_nothing(texts):
    headers = _account("phone-retype@example.com")
    phone, _, _ = _phone_state("phone-retype@example.com")
    # A half-finished change to another number is dropped by retyping the old one.
    rate_limit._hits.clear()
    client.post("/auth/phone", json={"phone": "0888777022"}, headers=headers)
    texts.clear()

    rate_limit._hits.clear()
    res = client.post("/auth/phone", json={"phone": phone}, headers=headers)
    assert res.status_code == 200 and res.json().get("already_verified") is True
    assert texts == [], "no SMS for a number that is already verified"
    assert _phone_state("phone-retype@example.com") == (phone, None, True)


def test_a_pending_number_verified_elsewhere_meanwhile_is_refused(texts):
    first = _account("phone-race-a@example.com")
    first_phone, _, _ = _phone_state("phone-race-a@example.com")
    rate_limit._hits.clear()
    client.post("/auth/phone", json={"phone": "0888777023"}, headers=first)
    first_code = texts[-1][1]

    second = _account("phone-race-b@example.com")
    rate_limit._hits.clear()
    client.post("/auth/phone", json={"phone": "0888777023"}, headers=second)
    rate_limit._hits.clear()
    assert client.post("/auth/verify-phone", json={"code": texts[-1][1]}, headers=second).status_code == 200

    rate_limit._hits.clear()
    assert client.post("/auth/verify-phone", json={"code": first_code}, headers=first).status_code == 400
    phone, _, verified = _phone_state("phone-race-a@example.com")
    assert (phone, verified) == (first_phone, True)



# ------------------------------------------------- роля, избрана веднъж (SEC-01)

def test_the_role_is_answered_once_and_then_stays():
    headers = _account("role-once@example.com")
    me = client.get("/auth/me", headers=headers).json()
    assert me["role"] == "student" and me["role_locked"] is False, "a password sign-up still has to answer"

    rate_limit._hits.clear()
    assert client.post("/auth/role", json={"role": "parent"}, headers=headers).status_code == 200
    assert client.get("/auth/me", headers=headers).json()["role_locked"] is True

    # An adult cannot turn into a "student" for Friends, nor anyone into a teacher.
    for other in ("student", "teacher"):
        rate_limit._hits.clear()
        res = client.post("/auth/role", json={"role": other}, headers=headers)
        assert res.status_code == 409 and "Help & contact" in res.json()["detail"]
    assert _find("role-once@example.com").role == "parent"

    # Repeating the answer (a second tab, a retry) is not an error.
    rate_limit._hits.clear()
    assert client.post("/auth/role", json={"role": "parent"}, headers=headers).status_code == 200


def test_answering_student_locks_the_role_too():
    """The default is "student", so answering it changes nothing but still counts."""
    headers = _account("role-student@example.com")
    rate_limit._hits.clear()
    assert client.post("/auth/role", json={"role": "student"}, headers=headers).status_code == 200
    rate_limit._hits.clear()
    assert client.post("/auth/role", json={"role": "teacher"}, headers=headers).status_code == 409
    assert _find("role-student@example.com").role == "student"


# ------------------------------------------------------ сесии (5)

def test_changing_the_password_ends_every_older_session(codes):
    headers = _account("session@example.com")
    assert client.get("/auth/me", headers=headers).status_code == 200

    codes.clear()
    rate_limit._hits.clear()
    client.post("/auth/forgot-password", json={"channel": "email", "contact": "session@example.com"})
    rate_limit._hits.clear()
    assert client.post("/auth/reset-password", json={
        "channel": "email", "contact": "session@example.com",
        "code": codes[-1], "new_password": "afterreset12",
    }).status_code == 200

    # старият токен е от преди смяната — вече не важи
    assert client.get("/auth/me", headers=headers).status_code == 401
    # а новият вход работи
    fresh = _login("session@example.com", "afterreset12")
    assert fresh.status_code == 200
    assert client.get("/auth/me",
                      headers={"Authorization": f"Bearer {fresh.json()['token']}"}).status_code == 200


def test_a_token_without_a_version_claim_is_rejected():
    # Токените отпреди промяната нямат "tv". Приемането им би означавало, че
    # смяната на паролата още цял месец не прекратява нищо.
    headers = _account("legacy-token@example.com")
    user = _find("legacy-token@example.com")
    legacy = jwt.encode(
        {"sub": user.id, "exp": datetime.now(timezone.utc) + timedelta(days=30)},
        security.JWT_SECRET, algorithm=security.JWT_ALGORITHM,
    )
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {legacy}"}).status_code == 401
    # а токенът от текущия вход си работи
    assert client.get("/auth/me", headers=headers).status_code == 200


def test_optional_authentication_also_honours_the_token_version():
    user = _find("legacy-token@example.com") or _find("session@example.com")
    stale = jwt.encode(
        {"sub": user.id, "tv": (user.token_version or 0) + 99,
         "exp": datetime.now(timezone.utc) + timedelta(days=30)},
        security.JWT_SECRET, algorithm=security.JWT_ALGORITHM,
    )
    assert auth.get_current_user_optional(f"Bearer {stale}", SessionLocal()) is None


# ------------------------------------------------ едновременна регистрация (6)

def test_a_simultaneous_duplicate_registration_does_not_crash_or_leak(monkeypatch):
    _register("race@example.com")
    # Симулираме прозореца между "провери" и "запиши": проверката не вижда реда,
    # който другият процес вече е записал. Досега това излизаше като 500.
    monkeypatch.setattr(auth, "_email_matches", lambda value: text("1 = 0"))
    res = _register("race@example.com")
    # 500 със стек беше дефектът. Сега отказът на базата се превежда — и понеже
    # сблъсъкът е по имейл, отговорът е същият неутрален 200 като горе, за да не
    # стане самата надпревара справка кой адрес съществува.
    assert res.status_code == 200, res.text

    db = SessionLocal()
    try:
        assert db.query(User).filter(func.lower(User.email) == "race@example.com").count() == 1
    finally:
        db.close()


def test_the_lock_does_not_reveal_which_addresses_exist(codes):
    """Заключването се брои по акаунт, тоест го има само за адрес с профил.

    Ако то се обявяваше навън с друг код на състоянието, петте грешни опита
    ставаха точно справката, която затворихме другаде: пращаш кодове към чужд
    адрес и по шестия отговор разбираш дали детето има профил в Climby. Затова
    двата случая — има акаунт и няма — трябва да си останат неразличими докрай.
    """
    _account("exists@example.com")
    codes.clear()

    def hammer(address):
        out = []
        for _ in range(auth.MAX_CODE_ATTEMPTS + 2):
            rate_limit._hits.clear()
            r = client.post("/auth/reset-password", json={
                "channel": "email", "contact": address,
                "code": "000000", "new_password": "guessedpass1",
            })
            out.append((r.status_code, r.json().get("detail")))
        return out

    assert hammer("exists@example.com") == hammer("nobody-here@example.com")

    # същото и при потвърждаването на имейл
    # тук нарочно НЕ потвърждаваме акаунта — това е случаят, който verify-email
    # обслужва, а и единственият, в който заключване изобщо може да се натрупа
    rate_limit._hits.clear()
    assert _register("unverified@example.com").status_code == 200
    codes.clear()

    def hammer_verify(address):
        out = []
        for _ in range(auth.MAX_CODE_ATTEMPTS + 2):
            rate_limit._hits.clear()
            r = client.post("/auth/verify-email", json={"password": "testpass123", "email": address, "code": "000000"})
            out.append((r.status_code, r.json().get("detail")))
        return out

    assert hammer_verify("unverified@example.com") == hammer_verify("nobody-here@example.com")


def _median_ms(call, n=5):
    xs = []
    for _ in range(n):
        rate_limit._hits.clear()
        t = time.perf_counter()
        call()
        xs.append((time.perf_counter() - t) * 1000)
    xs.sort()
    return xs[len(xs) // 2]


def test_reset_password_takes_similar_time_for_known_and_unknown_addresses(codes):
    """Същият пропуск като при входа, но една врата по-нататък.

    Кодовете на състоянието и текстовете бяха изравнени, а времето — не:
    несъществуващият адрес се връщаше, без изобщо да стигне до сравнение на код
    (~6 мс), докато съществуващият минаваше през bcrypt (~230 мс). Мълчаливият
    отговор пак казваше кое дете има профил, стига да го измериш.
    """
    _account("resettiming@example.com")
    codes.clear()
    rate_limit._hits.clear()
    client.post("/auth/forgot-password",
                json={"channel": "email", "contact": "resettiming@example.com"})

    def attempt(address):
        return lambda: client.post("/auth/reset-password", json={
            "channel": "email", "contact": address,
            "code": "000000", "new_password": "guessedpass1",
        })

    known = _median_ms(attempt("resettiming@example.com"))
    unknown = _median_ms(attempt("reset-nobody@example.com"))
    assert 0.4 < unknown / known < 2.5, f"known {known:.1f} ms vs unknown {unknown:.1f} ms"


def test_a_locked_account_takes_as_long_as_an_unknown_address():
    """Заключването беше изравнено по код и по текст, но не и по време.

    Заключеният акаунт излизаше веднага, без сравнение (~5 мс), а непознатият
    адрес плащаше пълно bcrypt (~230 мс) — тоест бързият отговор беше признакът,
    че този адрес съществува И вече е заключен. Разликата беше дори обърната
    спрямо първоначалната, но също толкова четима.
    """
    rate_limit._hits.clear()
    assert _register("lockedtiming@example.com").status_code == 200
    for _ in range(auth.MAX_CODE_ATTEMPTS + 1):
        rate_limit._hits.clear()
        client.post("/auth/verify-email",
                    json={"password": "testpass123", "email": "lockedtiming@example.com", "code": "111111"})

    def attempt(address):
        return lambda: client.post("/auth/verify-email",
                                   json={"password": "testpass123", "email": address, "code": "111111"})

    locked = _median_ms(attempt("lockedtiming@example.com"))
    unknown = _median_ms(attempt("locked-nobody@example.com"))
    assert 0.4 < unknown / locked < 2.5, f"locked {locked:.1f} ms vs unknown {unknown:.1f} ms"


# ------------------------------------- един брояч на грешните кодове (7)

def test_the_failed_code_counter_cannot_be_split_into_two_rows():
    """Два брояча за един акаунт и една цел значеха двоен таван на опитите.

    Броенето беше "виж, после добави", без нищо между двете. Две едновременни
    първи грешки правеха два реда, следващите опити се разпределяха между тях по
    волята на .first(), и петте опита ставаха пет по броя редове — тоест
    защитата срещу отгатване на кода за нова парола просто се умножаваше.
    """
    from models import CodeAttempt
    from sqlalchemy.exc import IntegrityError

    _register("counter-race@example.com")
    user = _find("counter-race@example.com")
    db = SessionLocal()
    row = auth._attempt_row(db, user, CodePurpose.reset_password)
    assert row is not None

    # базата вече отказва втори брояч за същата двойка
    other = SessionLocal()
    other.add(CodeAttempt(user_id=user.id, purpose=CodePurpose.reset_password,
                          failed_count=0))
    with pytest.raises(IntegrityError):
        other.commit()
    other.rollback()

    # а загубилият надпреварата не гърми — прочита реда на спечелилия
    again = auth._attempt_row(SessionLocal(), user, CodePurpose.reset_password)
    assert again.id == row.id
    assert db.query(CodeAttempt).filter(
        CodeAttempt.user_id == user.id,
        CodeAttempt.purpose == CodePurpose.reset_password,
    ).count() == 1


def test_register_does_not_reveal_which_addresses_exist():
    """Регистрацията беше последното място, което казваше кой адрес има профил.

    Останалите четири входа бяха изравнени, а тук се проверяваше направо и с
    думи: 400 "вече има акаунт" за зает адрес, 200 за свободен, при това без
    оглед на изписването. Пет заявки на час от адрес стигат, за да се проверят
    пет чужди деца — и толкова.
    """
    _register("taken@example.com")

    free = _register("brand-new@example.com")
    taken = _register("taken@example.com")
    assert (free.status_code, free.json()) == (taken.status_code, taken.json())

    # и заетият адрес наистина не е добил втори акаунт
    db = SessionLocal()
    try:
        assert db.query(User).filter(func.lower(User.email) == "taken@example.com").count() == 1
    finally:
        db.close()


def test_register_takes_similar_time_for_taken_and_free_addresses():
    """Еднакви думи не помагат, ако заетият адрес отговаря пет пъти по-бързо."""
    _register("timing-taken@example.com")

    def attempt(address):
        return lambda: _register(address)

    taken = _median_ms(attempt("timing-taken@example.com"), n=3)
    free = _median_ms(lambda: _register(f"free-{time.time_ns()}@example.com"), n=3)
    assert 0.4 < free / taken < 2.5, f"taken {taken:.1f} ms vs free {free:.1f} ms"


def test_a_code_never_appears_in_an_email_subject():
    """Темата се чете от заключен екран, без телефонът да се отключва.

    Кодът за нова парола сам по себе си стига за превземане на профил, така че в
    темата няма работа. Веднъж вече го сложих там заради удобство — този тест е,
    за да не се случи пак.
    """
    import email_service

    sent = []
    original = email_service.send_email
    email_service.send_email = lambda to, subject, html, text="": sent.append((subject, html, text))
    try:
        email_service.send_verification_email("kid@example.com", "A7K3Q")
        email_service.send_reset_email("kid@example.com", "M4P2R")
        email_service.send_account_exists_email("kid@example.com")
    finally:
        email_service.send_email = original

    assert sent, "нищо не се изпрати — тестът не проверява нищо"
    for subject, html, text in sent:
        assert "A7K3Q" not in subject and "M4P2R" not in subject, f"код в темата: {subject!r}"

    # и все пак кодът трябва да е В писмото, инак то е безполезно
    assert "A7K3Q" in sent[0][1] and "A7K3Q" in sent[0][2]
    assert "M4P2R" in sent[1][1] and "M4P2R" in sent[1][2]


def test_registering_over_an_unverified_account_replaces_its_password(codes):
    """Someone registers a child's address with their own password and never
    verifies. When the child signs up later and verifies, the account must
    open with the CHILD's password, not the stranger's."""
    email = "takeover-kid@example.com"
    assert _register(email, "stranger-pass-1").status_code == 200
    assert _register(email, "child-pass-2").status_code == 200
    assert client.post("/auth/verify-email", json={"password": "child-pass-2", "email": email, "code": codes[-1]}).status_code == 200
    assert _login(email, "stranger-pass-1").status_code == 401
    assert _login(email, "child-pass-2").status_code == 200



def test_a_late_registrant_cannot_activate_the_account_with_their_password(codes):
    """SEC-03, the other way round: the child signs up, a classmate registers
    the same address a minute later with their own password (allowed: the row
    is still unverified), and the child types the newest code from the inbox.
    That used to switch the account on with the CLASSMATE's password."""
    email = "takeover-late@example.com"
    assert _register(email, "child-pass-3").status_code == 200
    assert _register(email, "stranger-pass-4").status_code == 200
    rate_limit._hits.clear()
    res = client.post("/auth/verify-email", json={"email": email, "code": codes[-1], "password": "child-pass-3"})
    assert res.status_code == 400 and "password" in res.json()["detail"]
    assert not _find(email).is_email_verified
    # The child signs up again: their password is back, and the code works.
    assert _register(email, "child-pass-3").status_code == 200
    rate_limit._hits.clear()
    assert client.post("/auth/verify-email", json={"email": email, "code": codes[-1], "password": "child-pass-3"}).status_code == 200
    assert _login(email, "stranger-pass-4").status_code == 401
    assert _login(email, "child-pass-3").status_code == 200


def test_an_old_client_is_told_to_update_rather_than_given_a_422():
    rate_limit._hits.clear()
    res = client.post("/auth/verify-email", json={"email": "old-client@example.com", "code": "123456"})
    assert res.status_code == 400 and "update" in res.json()["detail"].lower()


def test_a_taken_username_is_refused_whether_or_not_the_address_has_an_account():
    """The username check used to run only for a free address, so the answer
    told which addresses had accounts."""
    _account("name-owner@example.com", username="taken.name")
    _account("name-other@example.com")
    taken = _register("name-other@example.com", username="taken.name")
    free = _register("name-free@example.com", username="taken.name")
    assert taken.status_code == free.status_code == 400


def test_names_that_sound_like_climby_cannot_be_registered():
    assert _register("reserved-name@example.com", username="Support").status_code == 422
    assert _register("reserved-name@example.com", username="moderator").status_code == 422


def test_resetting_by_email_verifies_the_address(codes):
    """The code came to the mailbox; that is the proof. The account used to be
    left unverified and login refused it right after a successful reset."""
    email = "reset-verifies@example.com"
    assert _register(email).status_code == 200
    assert client.post("/auth/forgot-password", json={"channel": "email", "contact": email}).status_code == 200
    res = client.post("/auth/reset-password", json={
        "channel": "email", "contact": email, "code": codes[-1], "new_password": "brand-new-pass-1"})
    assert res.status_code == 200, res.text
    assert _login(email, "brand-new-pass-1").status_code == 200


def test_a_password_everyone_knows_is_refused():
    """'12345678' and 'password1' pass the length rule and are the first
    guesses anyone would make."""
    for pw in ("12345678", "Password1", "qwertyuiop"):
        res = _register(f"common-{pw.lower()}@example.com", pw)
        assert res.status_code == 422, pw
        assert "commonly used" in res.json()["detail"]
    assert _register("uncommon-pass@example.com", "three-quiet-otters").status_code == 200


def test_the_username_check_says_taken_and_offers_free_ones():
    _account("name-check@example.com", username="mila.k")
    taken = client.get("/auth/username-check", params={"username": "Mila.K"}).json()
    assert taken["ok"] is False and taken["reason"] == "taken"
    assert taken["suggestions"] and all(s.startswith("mila.k") for s in taken["suggestions"])
    for idea in taken["suggestions"]:
        assert client.get("/auth/username-check", params={"username": idea}).json()["ok"] is True
    assert client.get("/auth/username-check", params={"username": "free.name77"}).json()["ok"] is True
    assert client.get("/auth/username-check", params={"username": "support"}).json()["reason"] == "taken"
    assert client.get("/auth/username-check", params={"username": "a b"}).json()["reason"] == "invalid"


def test_a_google_only_account_costs_the_same_bcrypt_round_at_login(monkeypatch):
    """SEC-14: no hash must not mean an instant answer, or timing tells which
    addresses sign in with Google."""
    db = SessionLocal()
    db.add(User(display_name="Gee", email="sec14-google@example.com", password_hash=None,
                is_email_verified=True, role="student"))
    db.commit()
    db.close()
    calls = []
    real = security.bcrypt.checkpw
    monkeypatch.setattr(security.bcrypt, "checkpw", lambda *a: calls.append(1) or real(*a))
    for who in ("sec14-google@example.com", "sec14-nobody@example.com"):
        calls.clear()
        res = client.post("/auth/login", json={"email": who, "password": "whatever123"})
        assert res.status_code == 401 and res.json()["detail"] == "Incorrect username or email, or password."
        assert calls == [1], who
    assert security.verify_password("x", None) is False and security.verify_password("x", "") is False


# ------------------------------------- wrong passwords in a row (SEC-05)

def _unblock_all():
    """Move every wait into the past, as if the seconds had gone by."""
    db = SessionLocal()
    db.query(LoginThrottle).update({LoginThrottle.blocked_until: datetime.now(timezone.utc) - timedelta(seconds=1)})
    db.commit()
    db.close()


def _try(identifier, password):
    rate_limit._hits.clear()       # the per-IP brake is not what is tested here
    return client.post("/auth/login", json={"identifier": identifier, "password": password})


def test_wrong_passwords_wait_longer_each_time_and_never_lock_out():
    _account("sec05-a@example.com", username="sec05_a")
    assert _try("sec05-a@example.com", "nope-nope-1").status_code == 401
    assert _try("sec05-a@example.com", "nope-nope-2").status_code == 401     # two are free
    assert _try("sec05-a@example.com", "nope-nope-3").status_code == 401     # this one starts a wait
    res = _try("sec05-a@example.com", "testpass123")                         # even the right one waits
    assert res.status_code == 429 and res.headers["retry-after"] == "1"
    # the username is the same account: no fresh count by switching
    assert _try("sec05_a", "testpass123").status_code == 429

    _unblock_all()
    assert _try("sec05_a", "nope-nope-4").status_code == 401
    assert _try("sec05_a", "x").json()["detail"] == "Too many wrong passwords. Try again in 2 s."
    _unblock_all()
    assert _try("sec05-a@example.com", "testpass123").status_code == 200    # and the slate is clean
    assert _try("sec05-a@example.com", "nope-nope-5").status_code == 401
    assert _try("sec05-a@example.com", "testpass123").status_code == 200


def test_the_wait_caps_at_thirty_seconds():
    _account("sec05-cap@example.com")
    for _ in range(12):
        _try("sec05-cap@example.com", "wrong-wrong")
        _unblock_all()
    _try("sec05-cap@example.com", "wrong-wrong")
    assert _try("sec05-cap@example.com", "x").headers["retry-after"] == "30"


def test_a_name_with_no_account_waits_exactly_the_same():
    """Otherwise the wait itself would say which addresses have an account."""
    _account("sec05-real@example.com")
    answers = {}
    for who in ("sec05-real@example.com", "sec05-ghost@example.com"):
        got = [_try(who, f"wrong-{i}").status_code for i in range(3)]
        late = _try(who, "wrong-late")
        answers[who] = (got, late.status_code, late.headers.get("retry-after"), late.json())
    assert answers["sec05-real@example.com"] == answers["sec05-ghost@example.com"]


def test_after_ten_wrong_passwords_the_right_one_also_needs_an_emailed_code(monkeypatch):
    sent = []
    monkeypatch.setattr(email_service, "send_sign_in_code_email", lambda to, code: sent.append((to, code)))
    _account("sec05-code@example.com")
    for i in range(10):
        _try("sec05-code@example.com", f"guess-{i}")
        _unblock_all()
    res = _try("sec05-code@example.com", "testpass123")
    assert res.status_code == 403 and res.json()["detail"] == {"needs": "email_code"}
    assert sent and sent[-1][0] == "sec05-code@example.com"
    # a wrong password still says only "wrong", never that a code is waiting
    _unblock_all()
    assert _try("sec05-code@example.com", "guess-x").status_code == 401
    _unblock_all()
    rate_limit._hits.clear()
    bad = client.post("/auth/login", json={"identifier": "sec05-code@example.com", "password": "testpass123", "code": "000000"})
    assert bad.status_code == 400
    rate_limit._hits.clear()
    ok = client.post("/auth/login", json={"identifier": "sec05-code@example.com", "password": "testpass123",
                                          "code": sent[-1][1]})
    assert ok.status_code == 200 and ok.json()["token"]
    # and the next sign-in is ordinary again
    assert _try("sec05-code@example.com", "testpass123").status_code == 200


def test_a_forgotten_password_can_be_reset_by_username(monkeypatch):
    """A student who forgot which address they used still knows their name.
    Typing it used to say "code sent" while nothing was sent. The code goes to
    the account's own email, whatever was typed."""
    sent = []
    monkeypatch.setattr(email_service, "send_reset_email", lambda to, code: sent.append((to, code)))
    _account("by-name@example.com", username="reset.by.name")
    rate_limit._hits.clear()
    assert client.post("/auth/forgot-password", json={"channel": "email", "contact": "@Reset.By.Name"}).status_code == 200
    assert sent and sent[-1][0] == "by-name@example.com"
    res = client.post("/auth/reset-password", json={
        "channel": "email", "contact": "reset.by.name", "code": sent[-1][1], "new_password": "brand-new-pass-2"})
    assert res.status_code == 200, res.text
    assert _login("by-name@example.com", "brand-new-pass-2").status_code == 200

    # an unknown name gets the same answer and no email
    before = len(sent)
    res = client.post("/auth/forgot-password", json={"channel": "email", "contact": "nobody.here"})
    assert res.status_code == 200 and len(sent) == before


# ---------------------------------------------------------------------------
# a stranger's wrong passwords, a whole class, and the stopwatch
# ---------------------------------------------------------------------------

def _from(address, identifier, password):
    rate_limit._hits.clear()
    return client.post("/auth/login", json={"identifier": identifier, "password": password},
                       headers={"X-Forwarded-For": address})


def test_a_strangers_wrong_passwords_do_not_keep_the_owner_out(monkeypatch):
    monkeypatch.setattr(rate_limit, "TRUSTED_PROXY_HOPS", 1)      # as behind Render
    _account("mira-lock@example.com", username="mira_lock")
    for i in range(3):
        assert _from("203.0.113.7", "mira_lock", f"guess-{i}").status_code == 401
    assert _from("203.0.113.7", "mira_lock", "guess-x").status_code == 429
    assert _from("198.51.100.4", "mira_lock", "testpass123").status_code == 200


def test_wrong_passwords_from_many_places_ask_the_right_one_for_a_code(monkeypatch):
    monkeypatch.setattr(rate_limit, "TRUSTED_PROXY_HOPS", 1)
    monkeypatch.setattr(auth, "SIGN_IN_CODE_AFTER_ANYWHERE", 5)
    monkeypatch.setattr(email_service, "send_sign_in_code_email", lambda to, code: None)
    _account("spread@example.com")
    for i in range(5):
        assert _from(f"203.0.113.{i + 20}", "spread@example.com", "guess").status_code == 401
    res = _from("198.51.100.5", "spread@example.com", "testpass123")
    assert res.status_code == 403 and res.json()["detail"] == {"needs": "email_code"}


def test_a_whole_class_can_confirm_its_email_from_one_address():
    rate_limit._hits.clear()
    codes = {client.post("/auth/verify-email", json={
        "email": f"class-{i}@example.com", "code": "123456", "password": "testpass123"}).status_code for i in range(40)}
    assert codes == {400}


def test_no_code_is_hashed_before_the_reply(monkeypatch):
    """The slow hash ran only for an address with an account, so the time of the
    reply said which addresses have one. Now it runs after the reply."""
    _account("timing@example.com")
    later = []
    monkeypatch.setattr(auth, "_send_code_later", lambda *a: later.append(a[1]))
    monkeypatch.setattr(security, "hash_code", lambda code: pytest.fail("hashed before the reply"))
    rate_limit._hits.clear()
    assert client.post("/auth/forgot-password", json={"channel": "email", "contact": "timing@example.com"}).status_code == 200
    db = SessionLocal()
    db.query(User).filter(User.email == "timing@example.com").update({User.is_email_verified: False})
    db.commit(); db.close()
    assert client.post("/auth/resend-code", json={"email": "timing@example.com"}).status_code == 200
    assert len(later) == 2
