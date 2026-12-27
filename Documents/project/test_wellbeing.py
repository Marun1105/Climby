# -*- coding: utf-8 -*-
# test_wellbeing.py — what ClimbAI does when a student writes that they are in
# trouble. The model's own words cannot be tested here; everything around them
# can: that it is told what to do, that the app is told to show the helpline,
# and that nothing about it is kept or counted.
#
# Run:  python -m pytest test_wellbeing.py -q
import os
import tempfile

_tmp_db = os.path.join(tempfile.mkdtemp(), "wellbeing.db")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp_db}"
os.environ["JWT_SECRET"] = "test-secret"
os.environ["TRUSTED_PROXY_HOPS"] = "0"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import rate_limit  # noqa: E402
import server  # noqa: E402
from conftest import student_headers  # noqa: E402
from db import SessionLocal  # noqa: E402
from models import ScanHistory, User  # noqa: E402

client = TestClient(server.app)
HELP = "```climby-help\n```\n"


class _Text:
    type = "text"

    def __init__(self, text):
        self.text = text


class _Resp:
    def __init__(self, text, stop="end_turn"):
        self.content = [_Text(text)] if text else []
        self.stop_reason = stop


def _answers(monkeypatch, text, stop="end_turn"):
    seen = {}

    def create(**kw):
        seen.update(kw)
        return _Resp(text, stop)

    monkeypatch.setattr(server.client.beta.messages, "create", create)
    return seen


def _ask(email, **body):
    rate_limit._hits.clear()
    headers = student_headers(email)
    return client.post("/ask", headers=headers, json={
        "images": [], "question": "q", "lang": "en", "surface": "chat", **body})


def _kept(email):
    with SessionLocal() as db:
        uid = db.query(User.id).filter(User.email == email).scalar()
        return db.query(ScanHistory).filter(ScanHistory.user_id == uid).count()


@pytest.mark.parametrize("surface", ["chat", "tutor"])
@pytest.mark.parametrize("mode", ["hints", "full"])
@pytest.mark.parametrize("lang", ["en", "bg"])
def test_the_rule_is_there_on_every_screen_in_every_mode(monkeypatch, surface, mode, lang):
    seen = _answers(monkeypatch, "ok")
    assert _ask("rule@example.com", surface=surface, mode=mode, lang=lang).status_code == 200
    fixed = seen["system"][0]["text"]
    assert server.WELLBEING[lang] in fixed, "the rule belongs in the part that is always sent, and cached"


@pytest.mark.parametrize("lang", ["en", "bg"])
def test_what_the_rule_has_to_say(lang):
    rule = server.WELLBEING[lang]
    # The number is in the reply itself: copies installed before the card
    # exist show only the words.
    assert "116 111" in rule and "112" in rule
    assert "```climby-help\n```" in rule
    trusted, not_parents, honest = {
        "en": ("an adult you trust", 'not "your parents"', "nobody has\n  been told"),
        "bg": ("на когото имаш доверие", "а не\n  „родителите ти“", "на никого\n  не е казано"),
    }[lang]
    assert trusted in rule and not_parents in rule and honest in rule


def test_the_app_is_told_and_the_block_is_not_shown(monkeypatch):
    _answers(monkeypatch, HELP + "I'm glad you wrote this. Call 116 111.")
    data = _ask("told@example.com").json()
    assert data["help"] is True
    assert data["answer"] == "I'm glad you wrote this. Call 116 111."


def test_an_ordinary_answer_shows_no_helpline(monkeypatch):
    _answers(monkeypatch, "Find a common denominator first.")
    assert _ask("ordinary@example.com").json()["help"] is False
    assert _kept("ordinary@example.com") == 1


def test_nothing_else_rides_along(monkeypatch):
    _answers(monkeypatch, HELP + "Call 116 111.\n\n"
             '```climby-task\n[{"text": "Maths p. 5"}]\n```\n'
             '```climby-timer\n{"minutes": 25}\n```\n'
             '```climby-solved\n{}\n```')
    data = _ask("alone@example.com", context=True).json()
    assert data["help"] is True and data["answer"] == "Call 116 111."
    assert data["suggestions"] == [] and data["plan"] == []
    assert data["quiz"] is None and data["timer"] is None and data["solved"] is False


def test_it_is_not_kept_in_the_account(monkeypatch):
    """Done & dusted may be open on a computer the whole family uses, and a
    kept question comes back as context the next time they ask about maths."""
    _answers(monkeypatch, HELP + "Call 116 111.")
    assert _ask("private@example.com").status_code == 200
    assert _kept("private@example.com") == 0


def test_the_rest_of_that_conversation_is_not_kept_either(monkeypatch):
    """The card says so. The next message ("I told my teacher what he does")
    may well get an ordinary reply without the mark."""
    _answers(monkeypatch, "That was brave. How did it go?")
    assert _ask("after@example.com", private=True).json()["help"] is False
    assert _kept("after@example.com") == 0


@pytest.mark.parametrize("lang", ["en", "bg"])
@pytest.mark.parametrize("answer", ["```climby-help\n```", "```climby-help\nI'm glad you wrote this."])
def test_the_mark_alone_still_says_where_to_turn(monkeypatch, answer, lang):
    _answers(monkeypatch, answer)
    data = _ask("alone2@example.com", lang=lang).json()
    assert data["help"] is True and data["answer"] == server.HELP_MESSAGE[lang]
    assert "116 111" in data["answer"] and "112" in data["answer"]


@pytest.mark.parametrize("lang", ["en", "bg"])
def test_a_refusal_names_the_helpline_and_is_not_asked_again(monkeypatch, lang):
    """The model's own safety check can stop a message like this. 502 made the
    app send it again and then say "try again in a moment"."""
    _answers(monkeypatch, "", stop="refusal")
    res = _ask("refused@example.com", lang=lang)
    assert res.status_code == 422
    assert "116 111" in res.json()["detail"]
