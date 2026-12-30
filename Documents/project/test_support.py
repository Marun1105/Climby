# test_support.py — Help & contact: one-tap "Report a problem" (GAP-01).
#
# Run:  python -m pytest test_support.py -q
import base64
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

_tmp_db = os.path.join(tempfile.mkdtemp(), "support.db")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp_db}"
os.environ["JWT_SECRET"] = "test-secret"
os.environ["TRUSTED_PROXY_HOPS"] = "0"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import email_service  # noqa: E402
import rate_limit  # noqa: E402
import server  # noqa: E402
import support  # noqa: E402
from db import SessionLocal  # noqa: E402
from models import ProblemReport, User  # noqa: E402

client = TestClient(server.app)
PW = "testpass123"
TAP = {"screen": "checklist", "app_version": "1.4.0", "platform": "Windows, desktop app", "lang": "bg"}


@pytest.fixture(autouse=True)
def _fresh_limits():
    rate_limit._hits.clear()


@pytest.fixture
def mail(monkeypatch):
    sent = []
    monkeypatch.setenv("SUPPORT_INBOX", "inbox@example.com")
    # only what reaches the support inbox (sign-up sends its own code email)
    monkeypatch.setattr(email_service, "send_email",
                        lambda to, subject, html, text="", attachments=None: to == "inbox@example.com" and sent.append((to, subject, text)))
    return sent


def _login(email):
    client.post("/auth/register", json={"accept_terms": True, "display_name": "Kid", "email": email, "password": PW})
    db = SessionLocal()
    user = db.query(User).filter(User.email == email).first()
    user.is_email_verified = True
    db.commit()
    uid = user.id
    db.close()
    res = client.post("/auth/login", json={"email": email, "password": PW})
    return uid, {"Authorization": f"Bearer {res.json()['token']}"}


def _report(report_id):
    db = SessionLocal()
    try:
        return db.get(ProblemReport, report_id)
    finally:
        db.close()


def test_one_tap_files_the_report_with_its_details_and_tells_the_inbox(mail):
    uid, h = _login("tap@example.com")
    res = client.post("/support/problem", json=TAP, headers=h)
    assert res.status_code == 201
    report = _report(res.json()["id"])
    assert (report.user_id, report.screen, report.platform, report.note) == (uid, "checklist", "Windows, desktop app", None)
    assert len(mail) == 1 and mail[0][0] == "inbox@example.com"
    assert "Homework" in mail[0][1] and "checklist" not in mail[0][1] + mail[0][2]
    assert "1.4.0 on Windows, desktop app" in mail[0][2]
    assert "tap@example.com" not in mail[0][2], "the inbox gets the account id, not the child's address"


def test_a_guest_can_report_and_add_a_note_to_their_own_report(mail):
    rid = client.post("/support/problem", json=TAP).json()["id"]
    assert _report(rid).user_id is None
    res = client.patch(f"/support/problem/{rid}", json={"note": "  The button does nothing  "})
    assert res.status_code == 200
    assert _report(rid).note == "The button does nothing"
    assert "The button does nothing" in mail[-1][2]


def test_nobody_else_can_write_on_a_report():
    _, mine = _login("mine@example.com")
    _, other = _login("other@example.com")
    rid = client.post("/support/problem", json=TAP, headers=mine).json()["id"]
    assert client.patch(f"/support/problem/{rid}", json={"note": "x"}, headers=other).status_code == 404
    assert client.patch(f"/support/problem/{rid}", json={"note": "x"}).status_code == 404, "nor a guest"
    assert client.patch("/support/problem/no-such-report", json={"note": "x"}, headers=mine).status_code == 404


def test_the_email_calls_every_screen_by_its_name_in_the_menu(mail):
    client.post("/support/problem", json={**TAP, "screen": "crew"})
    assert mail[0][1].startswith("Climby problem report: Friends")
    assert "Screen: Friends" in mail[0][2] and "crew" not in mail[0][2].lower()
    page = (Path(__file__).resolve().parent / "frontend" / "index.html").read_text(encoding="utf-8")
    assert set(re.findall(r'id="view-([a-z]+)"', page)) <= set(support.SCREEN_NAMES)


def test_words_written_first_travel_in_the_same_report(mail):
    """The report window has its box before the button: one report, one email."""
    res = client.post("/support/problem", json={**TAP, "note": "  The timer <b>stops</b>  "})
    assert res.status_code == 201 and _report(res.json()["id"]).note == "The timer <b>stops</b>"
    assert len(mail) == 1 and "The timer <b>stops</b>" in mail[0][2] and "second email" not in mail[0][2]
    empty = client.post("/support/problem", json={**TAP, "note": "   "})
    assert _report(empty.json()["id"]).note is None and "second email" in mail[1][2]
    assert client.post("/support/problem", json={**TAP, "note": "x" * 2001}).status_code == 422


FORM = {**TAP, "kind": "wrong_answer", "note": "It said 7x8 is 54", "expected": "56 <b>", "frequency": "always"}


def test_the_whole_form_is_kept_and_emailed(mail):
    res = client.post("/support/problem", json=FORM)
    assert res.status_code == 201
    report = _report(res.json()["id"])
    assert (report.kind, report.note, report.expected, report.frequency) == \
        ("wrong_answer", "It said 7x8 is 54", "56 <b>", "always")
    _, subject, text = mail[0]
    assert subject.startswith("Climby problem report: Homework, wrong answer from ClimbAI")
    for line in ("It said 7x8 is 54", "Kind: Wrong answer from ClimbAI", "Expected: 56 <b>", "How often: Every time"):
        assert line in text


def test_the_email_leaves_out_what_was_not_answered(mail):
    client.post("/support/problem", json={**TAP, "kind": "slow", "note": "Loads forever", "expected": "  "})
    assert "Kind: Slow or freezing" in mail[0][2]
    assert "Expected" not in mail[0][2] and "How often" not in mail[0][2]


@pytest.mark.parametrize("field,value", [("kind", "made-up"), ("frequency", "daily"), ("expected", "x" * 1001)])
def test_the_form_takes_only_its_own_answers(field, value):
    assert client.post("/support/problem", json={**FORM, field: value}).status_code == 422


def test_the_page_and_the_server_offer_the_same_kinds():
    page = (Path(__file__).resolve().parent / "frontend" / "index.html").read_text(encoding="utf-8")
    assert re.findall(r'data-kind="([a-z_]+)"', page) == list(support.KINDS)


JPEG = b"\xff\xd8\xff\xe0 the screen \xff\xd9"


def _picture(raw):
    return "data:image/jpeg;base64," + base64.b64encode(raw).decode()


def test_the_picture_is_in_the_email_and_nowhere_else(monkeypatch, caplog):
    calls = []
    monkeypatch.setenv("SUPPORT_INBOX", "inbox@example.com")
    monkeypatch.setattr(email_service, "RESEND_API_KEY", "key")
    monkeypatch.setattr(email_service.resend.Emails, "send", lambda payload: calls.append(payload))
    _, h = _login("picture@example.com")
    calls.clear()
    res = client.post("/support/problem", json={**FORM, "picture": _picture(JPEG)}, headers=h)
    assert res.status_code == 201
    (mail,), encoded = calls, base64.b64encode(JPEG).decode()
    assert mail["attachments"] == [{"filename": "screen.jpg", "content": encoded, "content_type": "image/jpeg", "content_id": "screen"}]
    assert 'src="cid:screen"' in mail["html"] and "picture of the screen is attached" in mail["text"]
    report = _report(res.json()["id"])
    assert all(encoded not in str(getattr(report, c.key)) for c in ProblemReport.__table__.columns)
    assert encoded not in caplog.text and encoded not in client.get("/account/export", headers=h).text
    client.post("/support/problem", json=FORM, headers=h)
    assert "attachments" not in calls[-1] and "cid:" not in calls[-1]["html"]


@pytest.mark.parametrize("picture", [
    "data:image/jpeg;base64,@@@", "data:image/png;base64,iVBORw0KGgo=", _picture(b"<svg onload=x>"), "",
    _picture(b"\xff\xd8\xff" + b"x" * support.MAX_PICTURE + b"\xff\xd9"),
])
def test_only_a_jpeg_of_a_sensible_size_is_taken(picture):
    res = client.post("/support/problem", json={**FORM, "picture": picture})
    assert res.status_code == 422
    assert len(res.text) < 1000, "the picture does not come back in the error"


def test_a_report_without_a_screen_still_reads_well(mail):
    client.post("/support/problem", json={**TAP, "screen": "unknown"})
    assert "Screen: an unknown screen" in mail[0][2]
    assert support.screen_name(None) == support.screen_name("") == "an unknown screen"


def test_the_note_window_closes_after_an_hour():
    _, h = _login("late@example.com")
    rid = client.post("/support/problem", json=TAP, headers=h).json()["id"]
    db = SessionLocal()
    db.get(ProblemReport, rid).created_at = datetime.now(timezone.utc) - timedelta(hours=2)
    db.commit()
    db.close()
    assert client.patch(f"/support/problem/{rid}", json={"note": "x"}, headers=h).status_code == 409


def test_without_an_inbox_nothing_is_emailed(monkeypatch):
    monkeypatch.delenv("SUPPORT_INBOX", raising=False)
    sent = []
    monkeypatch.setattr(email_service, "send_email", lambda *a, **k: sent.append(a))
    assert client.post("/support/problem", json=TAP).status_code == 201
    assert sent == []


@pytest.mark.parametrize("field,value", [
    ("screen", ""), ("screen", "x" * 41), ("platform", "<script>"), ("app_version", "1.0\nBcc: x"),
])
def test_the_details_are_short_plain_labels(field, value):
    assert client.post("/support/problem", json={**TAP, field: value}).status_code == 422


def test_notes_are_capped():
    rid = client.post("/support/problem", json=TAP).json()["id"]
    assert client.patch(f"/support/problem/{rid}", json={"note": "x" * 2001}).status_code == 422
    assert client.patch(f"/support/problem/{rid}", json={"note": ""}).status_code == 422


def test_reports_are_rate_limited():
    codes = [client.post("/support/problem", json=TAP).status_code for _ in range(11)]
    assert codes[:10] == [201] * 10 and codes[10] == 429
