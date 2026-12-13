# test_public_text.py — what Climby says about itself in public must match the code.
#
# The policy, both READMEs, the store listing, the public site and the app's own
# strings are read by parents, schools and store reviewers. A sentence that
# promises something the code does not do (or admits to something the law
# forbids) is a bug like any other, so the phrases that were wrong once are
# kept out here for good.
import re
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parent
PUBLIC = [
    PROJECT.parent.parent / "README.md",
    PROJECT / "README.md",
    PROJECT / "docs" / "store-listing.md",
    PROJECT / "frontend" / "i18n.js",
    PROJECT / "frontend" / "index.html",
    *sorted((PROJECT / "site").glob("*.html")),
    PROJECT / "email_service.py",          # every email's footer
]

# phrase (a regex, case-insensitive) -> why it is banned
BANNED = {
    # EU AI Act Art. 5(1)(f): inferring attention or emotion from a camera in
    # education is a prohibited practice. The camera only sees whether someone
    # is at the desk (PRI-07).
    r"counts attention": "the camera checks presence only, never attention",
    # Climby is never tied to mountains or climbing; the tagline is gone.
    r"climb your way": "the tagline is \"Your way\" now, never the climbing one",
    # PRI-05: claims that drifted away from the code.
    r"aged 12 to 18": "Climby is for grades 1 to 12",
    r"Haiku 4\.5 tutors": "Sonnet 5.5 tutors (TUTOR_MODEL); Haiku only plans and splits tasks",
    r"must provide and verify a phone|need a phone number|verify both email and SMS": "a phone is optional; only the email is confirmed to sign up",
    r"SMS verification text required": "Twilio sends codes only when a phone is added, and for resets",
    r"Neither uploads anything": "a textbook photo is sent to the AI to answer the question",
    r"before (every|each) (Focus )?session|Required face check before": "the face check runs only when the camera is on",
    r"\(НВО, матура\) from past years|НВО и матура от предишни": "only the grade-7 НВО maths papers exist (2016–2026)",
}


@pytest.mark.parametrize("path", [p for p in PUBLIC if p.exists()], ids=lambda p: str(p.relative_to(PROJECT.parent.parent)))
def test_public_text_avoids_claims_the_code_does_not_make(path):
    text = path.read_text(encoding="utf-8")
    found = [f"{pattern!r}: {why}" for pattern, why in BANNED.items() if re.search(pattern, text, re.IGNORECASE)]
    assert not found, found


def test_every_public_file_is_where_this_test_expects_it():
    missing = [str(p) for p in PUBLIC if not p.exists()]
    assert not missing, missing
