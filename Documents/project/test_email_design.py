# test_email_design.py — every email looks like Climby, reads the same as plain
# text, and never carries a student's text as HTML.
#
# Run:  python -m pytest test_email_design.py -q
import html
import re
from pathlib import Path

import pytest

import email_design
import email_service

EVIL = '<img src=x onerror=alert(1)> & "you"'
REPORT = {
    "title": f"Title {EVIL}", "intro": f"Intro {EVIL}",
    "facts": [("From", f"@kid {EVIL}"), ("Account", "3f0c-77")],
    "note": f"Line one {EVIL}\nLine two",
    "chat": [{"by": f"@a {EVIL}", "text": "hi", "at": "2026-12-27T18:31:02+00:00"},
             {"by": "@b", "text": f"bad {EVIL}", "at": "2026-12-27T18:32:09+00:00", "held": True}],
    "footer": "Times are in UTC.",
}


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(email_service, "send_email", lambda to, subject, page, text="": out.append((subject, page, text)))
    return out


def _send_all():
    email_service.send_verification_email("k@example.com", "482915")
    email_service.send_reset_email("k@example.com", "482915")
    email_service.send_sign_in_code_email("k@example.com", "482915")
    email_service.send_account_exists_email("k@example.com")
    for lang in ("bg", "en"):
        for purpose in ("friends", "account", "messages"):
            email_service.send_parent_check_email("p@example.com", lang, "Ani", "https://x.test/a", purpose)
            email_service.send_parent_allowed_email("p@example.com", lang, "Ani", "https://x.test/b", purpose)


def _read(page):
    """What a person reads: no tags, no hidden preview line."""
    page = re.sub(r'<div style="display:none.*?</div>|<head>.*?</head>', "", page, flags=re.DOTALL)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


def test_every_email_wears_the_same_design_and_its_picture_exists(sent):
    _send_all()
    assert len(sent) == 16
    picture = re.search(r'<img src="([^"]+)"', sent[0][1]).group(1)
    assert picture.startswith(email_design.SITE + "/")
    assert (Path(__file__).resolve().parent / "site" / picture.rsplit("/", 1)[1]).is_file()
    for _, page, text in sent:
        assert page.startswith("<!doctype html>") and picture in page and 'alt="Climby"' in page and text


def test_what_a_student_types_is_never_html():
    page, text = email_design.report(**REPORT)
    assert "<img src=x" not in page and page.count("&lt;img src=x") >= 6
    assert EVIL in text, "plain text needs no escaping"


def test_a_report_says_the_same_in_both_versions():
    page, text = email_design.report(**REPORT)
    read = _read(page)
    for part in ("Title", "Intro", "From", "@kid", "Account", "3f0c-77", "Line one", "Line two", "@a", "hi",
                 "2026-12-27 18:31", "@b", "bad", "2026-12-27 18:32", "Times are in UTC."):
        assert part in read and part in text, part
    assert "Not delivered" in read and "(NOT DELIVERED): bad" in text, "in words, not only in colour"


def test_the_code_stays_out_of_the_inbox_preview(sent):
    _send_all()
    for _, page, text in sent[:3]:
        assert "482915" in page and "482915" in text
        body = html.unescape(re.sub(r"<[^>]+>", "", page[page.index("<body"):]))
        assert body.index("482915") > 250, "a lock screen shows the first words of the message"
