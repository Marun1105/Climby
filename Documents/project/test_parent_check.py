# test_parent_check.py — a parent allows Friends by email link plus code (PRI-01, decision 1).
#
# Run:  python -m pytest test_parent_check.py -q
import os
import tempfile
from datetime import date

_tmp_db = os.path.join(tempfile.mkdtemp(), "parent_check.db")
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
from models import ParentCheck, User  # noqa: E402

client = TestClient(server.app)


@pytest.fixture(autouse=True)
def mail(monkeypatch):
    """The two parent emails, captured instead of sent: (to, lang, child, link)."""
    sent = {"ask": [], "ok": []}
    monkeypatch.setattr(email_service, "send_parent_check_email", lambda *a: sent["ask"].append(a[:4]))
    monkeypatch.setattr(email_service, "send_parent_allowed_email", lambda *a: sent["ok"].append(a[:4]))
    rate_limit._hits.clear()
    return sent


def _child(email, age=11, name=None, role="student"):
    rate_limit._hits.clear()
    client.post("/auth/register", json={"accept_terms": True, "display_name": name or email.split("@")[0].title(),
                                        "email": email, "phone": phone_for_test_account(email), "password": "testpass123"})
    db = SessionLocal()
    user = db.query(User).filter(User.email == email).first()
    user.is_email_verified = True
    user.role = role
    db.commit()
    db.close()
    h = {"Authorization": f"Bearer {client.post('/auth/login', json={'email': email, 'password': 'testpass123'}).json()['token']}"}
    if role == "student":
        username = email.split("@")[0].replace("-", ".")
        assert client.post("/crew/profile", json={"birth_year": date.today().year - age, "birth_month": 1,
                                                  "username": username}, headers=h).status_code == 200
    return h


def _path(link):
    return link.split("testserver", 1)[1]


def _ask(h, mail, email="parent@example.com", lang="en"):
    res = client.post("/parent-check", json={"email": email, "lang": lang}, headers=h)
    assert res.status_code == 201, res.text
    return res.json(), _path(mail["ask"][-1][3])


def test_a_parent_allows_friends_with_the_link_and_the_code(mail):
    h = _child("pc-allow@example.com", name="Мира <b>")
    gate = client.get("/crew", headers=h).json()
    assert gate["needs"] == "parent" and gate["check"] == {"status": "none"}

    state, page = _ask(h, mail)
    assert state["status"] == "pending" and len(state["code"]) == 4 and state["code"].isdigit()
    assert state["email"] == "p***@example.com"
    to, lang, child, link = mail["ask"][0]
    assert (to, lang, child) == ("parent@example.com", "en", "Мира <b>")
    # the child's screen can show the code again after a reload
    assert client.get("/crew", headers=h).json()["check"]["code"] == state["code"]

    res = client.get(page)
    assert res.status_code == 200
    assert "Мира &lt;b&gt;" in res.text and "<b>" not in res.text.split("<h1>", 1)[1].split("</h1>", 1)[0]
    assert "frame-ancestors 'none'" in res.headers["content-security-policy"]
    assert res.headers["referrer-policy"] == "no-referrer"

    res = client.post(page, data={"code": state["code"]})
    assert res.status_code == 200 and "Friends is open" in res.text
    assert client.get("/crew", headers=h).json()["needs"] is None
    assert client.get("/parent-check", headers=h).json() == {"status": "allowed"}
    assert mail["ok"] and mail["ok"][0][0] == "parent@example.com" and "/parent-check/off/" in mail["ok"][0][3]
    # the link now only says it is done
    assert "Friends is open" in client.get(page).text


def test_opening_the_link_changes_nothing_and_wrong_codes_burn_it(mail):
    h = _child("pc-wrong@example.com")
    state, page = _ask(h, mail)
    for _ in range(3):
        client.get(page)                      # a mail scanner opening the link
    db = SessionLocal()
    assert db.query(ParentCheck).filter(ParentCheck.code == state["code"]).one().attempts == 0
    db.close()

    wrong = "0000" if state["code"] != "0000" else "1111"
    res = client.post(page, data={"code": wrong})
    assert res.status_code == 400 and "4 tries left" in res.text and 'aria-invalid="true"' in res.text
    for _ in range(4):
        res = client.post(page, data={"code": wrong})
    assert res.status_code == 410
    # the right code is too late now, and the child's screen offers a new link
    assert client.post(page, data={"code": state["code"]}).status_code == 410
    assert client.get("/crew", headers=h).json()["check"] == {"status": "none"}
    assert client.get("/crew", headers=h).json()["needs"] == "parent"


def test_a_new_link_retires_the_last_one_and_there_are_five_a_day(mail):
    h = _child("pc-again@example.com")
    _, first = _ask(h, mail, "typo@exmaple.com")
    state, second = _ask(h, mail, "parent2@example.com", lang="bg")
    assert client.get(first).status_code == 410
    page = client.get(second)
    assert page.status_code == 200 and 'lang="bg"' in page.text and "Разреши Приятели" in page.text
    assert state["email"] == "p***@example.com"

    for i in range(3):
        _ask(h, mail, f"p{i}@example.com")
    res = client.post("/parent-check", json={"email": "p9@example.com"}, headers=h)
    assert res.status_code == 429

    assert client.delete("/parent-check", headers=h).json() == {"status": "none"}


def test_only_a_child_under_fourteen_asks_and_never_with_their_own_address(mail):
    h = _child("pc-self@example.com")
    res = client.post("/parent-check", json={"email": "PC-Self@example.com"}, headers=h)
    assert res.status_code == 400 and "not your own" in res.text
    assert client.post("/parent-check", json={"email": "parent@example.com"},
                       headers=_child("pc-old@example.com", age=15)).status_code == 409
    assert client.post("/parent-check", json={"email": "kid@example.com"},
                       headers=_child("pc-dad@example.com", role="parent")).status_code == 403
    assert not mail["ask"]


def test_the_parent_can_switch_it_off_from_the_email(mail):
    h = _child("pc-off@example.com")
    state, page = _ask(h, mail)
    client.post(page, data={"code": state["code"]})
    off = _path(mail["ok"][0][3])

    res = client.get(off)                     # opening it asks, it does not act
    assert res.status_code == 200 and "Switch off Friends" in res.text
    assert client.get("/crew", headers=h).json()["needs"] is None

    res = client.post(off)
    assert res.status_code == 200 and "switched off" in res.text
    assert client.get("/crew", headers=h).json()["needs"] == "parent"
    assert client.post(off).status_code == 410
    # a new yes is possible afterwards
    state, page = _ask(h, mail)
    client.post(page, data={"code": state["code"]})
    assert client.get("/crew", headers=h).json()["needs"] is None


def test_the_export_lists_the_check_and_deletion_removes_it(mail):
    h = _child("pc-data@example.com")
    state, page = _ask(h, mail)
    client.post(page, data={"code": state["code"]})
    export = client.get("/account/export", headers=h).json()
    checks = next(v for k, v in _walk(export) if k == "parent_checks")
    assert checks[0]["email"] == "parent@example.com" and checks[0]["allowed_at"]

    db = SessionLocal()
    uid = db.query(User).filter(User.email == "pc-data@example.com").one().id
    db.close()
    rate_limit._hits.clear()
    assert client.request("DELETE", "/account", json={"password": "testpass123"}, headers=h).status_code == 200
    db = SessionLocal()
    assert db.query(ParentCheck).filter(ParentCheck.student_id == uid).count() == 0
    db.close()


def _walk(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k, v
            yield from _walk(v)


def test_the_parent_email_escapes_the_name_and_speaks_the_childs_language(monkeypatch):
    out = []
    monkeypatch.setattr(email_service, "send_email", lambda *a: out.append(a))
    email_service._parent_mail("p@example.com", "bg", 'Ани"><img src=x>', "https://x.test/parent-check/abc?a=1&b=2", "ask")
    to, subject, page, text = out[0]
    assert to == "p@example.com" and subject.startswith('Ани"><img src=x>')   # a subject is plain text
    assert "<img src=x>" not in page and "Ани&quot;&gt;&lt;img" in page
    assert 'lang="bg"' in page and "Прегледай и разреши" in page
    assert 'href="https://x.test/parent-check/abc?a=1&amp;b=2"' in page
    assert "https://x.test/parent-check/abc?a=1&b=2" in text
    assert "48" in page and "climb your way" not in page.lower()
