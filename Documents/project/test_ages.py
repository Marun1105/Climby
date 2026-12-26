# test_ages.py — the age on the account, and a parent's yes below 14 (PRI-03).
#
# Run:  python -m pytest test_ages.py -q
import os
import tempfile
from datetime import date

_tmp_db = os.path.join(tempfile.mkdtemp(), "ages.db")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_tmp_db}")
os.environ.setdefault("JWT_SECRET", "test-secret")
os.environ.setdefault("TRUSTED_PROXY_HOPS", "0")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import email_service  # noqa: E402
import rate_limit  # noqa: E402
import server  # noqa: E402
from conftest import phone_for_test_account  # noqa: E402
from db import SessionLocal  # noqa: E402
from models import ParentCheck, SafetySignal, User  # noqa: E402

client = TestClient(server.app)


@pytest.fixture(autouse=True)
def mail(monkeypatch):
    """The parent emails, captured: (to, lang, child, link, purpose)."""
    sent = {"ask": [], "ok": []}
    monkeypatch.setattr(email_service, "send_parent_check_email", lambda *a: sent["ask"].append(a))
    monkeypatch.setattr(email_service, "send_parent_allowed_email", lambda *a: sent["ok"].append(a))
    rate_limit._hits.clear()
    return sent


@pytest.fixture
def tutor(monkeypatch):
    """The tutor's model call, answered here instead of by Anthropic."""
    class _Block:
        type = "text"
        text = "Let's look at it together."

    class _Resp:
        content = [_Block()]
        usage = None
        stop_reason = "end_turn"

    monkeypatch.setattr(server.client.beta.messages, "create", lambda **kw: _Resp())


def _year(age):
    return date.today().year - age      # born in January: the same age all year


def _account(email, role="student", grade=None):
    rate_limit._hits.clear()
    client.post("/auth/register", json={"accept_terms": True, "display_name": email.split("@")[0].title(),
                                        "email": email, "phone": phone_for_test_account(email),
                                        "password": "testpass123"})
    db = SessionLocal()
    user = db.query(User).filter(User.email == email).first()
    user.is_email_verified = True
    user.role = role
    user.grade = grade
    db.commit()
    db.close()
    token = client.post("/auth/login", json={"email": email, "password": "testpass123"}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def _ask_tutor(h):
    rate_limit._hits.clear()
    return client.post("/ask", json={"images": [], "question": "What is 7 x 8?", "lang": "en",
                                     "surface": "chat"}, headers=h)


def _birth(h, age, **extra):
    return client.post("/account/birth", json={"birth_year": _year(age), "birth_month": 1, **extra}, headers=h)


def test_a_student_with_no_age_gets_no_tutor_until_asked(tutor):
    """Not answering must not be the way round the parent's yes."""
    h = _account("age-none@example.com")
    assert client.get("/account/age", headers=h).json()["status"] == "needs_birth"
    assert _ask_tutor(h).status_code == 403
    assert client.post("/plan/split", json={"text": "Read chapter 4", "lang": "en"}, headers=h).status_code == 403
    assert _birth(h, 15).json()["status"] == "ok"
    assert _ask_tutor(h).status_code == 200


def test_parents_and_teachers_are_never_asked(tutor):
    for role in ("parent", "teacher"):
        h = _account(f"age-{role}@example.com", role=role)
        assert client.get("/account/age", headers=h).json()["status"] == "ok"
        assert _birth(h, 40).status_code == 403
        assert _ask_tutor(h).status_code == 200


def test_under_14_the_tutor_waits_for_a_parent(mail, tutor):
    h = _account("age-young@example.com")
    state = _birth(h, 11).json()
    assert state["status"] == "needs_parent" and state["check"] == {"status": "none"}
    assert _ask_tutor(h).status_code == 403

    asked = client.post("/parent-check?purpose=account", json={"email": "mum@example.com", "lang": "en"}, headers=h)
    assert asked.status_code == 201 and asked.json()["status"] == "pending"
    code = asked.json()["code"]
    to, lang, child, link, purpose = mail["ask"][-1]
    assert (to, purpose) == ("mum@example.com", "account")
    path = link.split("testserver", 1)[1]
    page = client.get(path)
    # the parent reads about the account and the AI, not about Friends
    assert "asks to use Climby" in page.text and "Anthropic" in page.text and "Allow Climby" in page.text
    assert client.get("/account/age", headers=h).json()["check"]["code"] == code

    assert client.post(path, data={"code": code}).status_code == 200
    assert client.get("/account/age", headers=h).json()["status"] == "ok"
    assert _ask_tutor(h).status_code == 200
    assert mail["ok"][-1][4] == "account"

    # Friends is a separate yes: the account's does not open it
    db = SessionLocal()
    assert db.query(ParentCheck).filter(ParentCheck.purpose == "friends").count() == 0
    db.close()
    # ...but the child isn't asked for the same address again: Friends offers it
    assert client.post("/crew/profile", json={"username": "age.young"}, headers=h).status_code == 200
    assert client.get("/parent-check", headers=h).json() == {"status": "none", "known_email": "mum@example.com"}

    # and the parent can take it back
    off = mail["ok"][-1][3].split("testserver", 1)[1]
    assert "Withdraw permission" in client.get(off).text
    assert client.post(off).status_code == 200
    assert client.get("/account/age", headers=h).json()["status"] == "needs_parent"
    assert _ask_tutor(h).status_code == 403


def test_a_friends_yes_does_not_open_the_account(mail):
    """Two purposes, two separate yeses and two separate daily caps."""
    h = _account("age-friends@example.com")
    _birth(h, 11)
    assert client.post("/crew/profile", json={"username": "age.friends"}, headers=h).status_code == 200
    friends = client.post("/parent-check", json={"email": "dad@example.com", "lang": "en"}, headers=h).json()
    link = mail["ask"][-1][3].split("testserver", 1)[1]
    assert mail["ask"][-1][4] == "friends"
    assert client.post(link, data={"code": friends["code"]}).status_code == 200
    assert client.get("/account/age", headers=h).json()["status"] == "needs_parent"
    # the account's link is its own, and does not retire the Friends yes
    assert client.post("/parent-check?purpose=account", json={"email": "dad@example.com"},
                       headers=h).status_code == 201
    assert client.get("/crew", headers=h).json().get("needs") != "parent"


def test_the_account_check_is_only_for_young_students(mail):
    old = _account("age-older@example.com")
    _birth(old, 15)
    assert client.post("/parent-check?purpose=account", json={"email": "p@example.com"},
                       headers=old).status_code == 409
    unknown = _account("age-unknown@example.com")
    assert client.post("/parent-check?purpose=account", json={"email": "p@example.com"},
                       headers=unknown).status_code == 403
    assert client.post("/parent-check?purpose=other", json={"email": "p@example.com"},
                       headers=unknown).status_code == 422


def test_the_age_is_set_once():
    h = _account("age-once@example.com")
    assert _birth(h, 11).status_code == 200
    assert _birth(h, 11).status_code == 200          # the same answer again is fine
    assert _birth(h, 16).status_code == 409           # a different one is not
    assert client.get("/account/age", headers=h).json()["age"] == 11


def test_an_age_that_does_not_fit_the_grade_is_asked_again_and_noted():
    h = _account("age-gap@example.com", grade=2)
    first = _birth(h, 15)
    assert first.status_code == 409 and first.json()["detail"]["needs"] == "confirm"
    assert client.get("/account/age", headers=h).json()["status"] == "needs_birth"
    assert _birth(h, 15, confirm=True).json()["status"] == "ok"
    db = SessionLocal()
    uid = db.query(User).filter(User.email == "age-gap@example.com").first().id
    assert db.query(SafetySignal).filter(SafetySignal.user_id == uid,
                                         SafetySignal.kind == "age_grade_mismatch").count() == 1
    db.close()


def test_an_implausible_year_is_refused():
    h = _account("age-typo@example.com")
    assert _birth(h, 2).status_code == 400
    assert _birth(h, 120).status_code in (400, 422)


def test_friends_reuses_the_age_on_the_account():
    h = _account("age-reuse@example.com")
    _birth(h, 15)
    assert client.post("/crew/profile", json={"username": "age.reuse"}, headers=h).status_code == 200
    db = SessionLocal()
    uid = db.query(User).filter(User.email == "age-reuse@example.com").first().id
    from models import SocialProfile
    assert db.get(SocialProfile, uid).birth_year == _year(15)
    db.close()


def test_a_friends_birth_date_fills_in_an_account_that_had_none():
    """An app from before PRI-03 sends the age with the Friends setup."""
    h = _account("age-legacy@example.com")
    assert client.post("/crew/profile", json={"username": "age.legacy", "birth_year": _year(15),
                                              "birth_month": 1}, headers=h).status_code == 200
    assert client.get("/account/age", headers=h).json() == {"status": "ok", "age": 15}


def test_the_data_download_holds_the_age_and_the_parents_answer(mail):
    h = _account("age-export@example.com")
    _birth(h, 11)
    asked = client.post("/parent-check?purpose=account", json={"email": "gran@example.com", "lang": "en"},
                        headers=h).json()
    client.post(mail["ask"][-1][3].split("testserver", 1)[1], data={"code": asked["code"]})
    account = client.get("/account/export", headers=h).json()["account"]
    assert account["birth"] == f"{_year(11)}-01"
    [record] = account["parent_permission"]
    assert record["email"] == "gran@example.com" and record["allowed_at"] and record["withdrawn_at"] is None
