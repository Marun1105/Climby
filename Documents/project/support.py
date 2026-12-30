# support.py: Help & contact, "Report a problem" (GAP-01).
#
# The app sends the kind of problem, a few words, the screen, the app version
# and the kind of device, and from the desktop app a picture of the window.
# Apps up to 1.2.0 file a report with one tap and may add the note afterwards,
# so all of that is optional here and the PATCH stays.
#
# Reports are kept for the dev console (solutions, Design 3). If SUPPORT_INBOX
# is set, each one is also emailed there so nothing waits for the console.
# The picture is only ever in that email: it is not stored and not logged.
import base64
import binascii
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

import email_design
import email_service
import rate_limit
from auth import get_current_user_optional
from db import get_db
from models import ProblemReport, User

router = APIRouter(prefix="/support", tags=["support"])

# A note can be added for this long after the tap. Later than that it is a
# new report, and a new report is one tap away.
NOTE_WINDOW = timedelta(hours=1)
MAX_NOTE = 2000
MAX_EXPECTED = 1000
MAX_PICTURE = 1_500_000      # bytes, decoded
_JPEG = "data:image/jpeg;base64,"

# What the form offers, and how the email says it.
KINDS = {
    "broken": "something doesn’t work", "wrong_answer": "wrong answer from ClimbAI",
    "looks_wrong": "something looks wrong", "slow": "slow or freezing",
    "account": "account or signing in", "other": "something else",
}
FREQUENCIES = {"once": "Just once", "sometimes": "Sometimes", "always": "Every time"}

_SHORT = re.compile(r"^[\w .,:/()+-]*$")


def _clean(value: str) -> str:
    value = (value or "").strip()
    if not _SHORT.match(value):
        raise ValueError("Unexpected characters.")
    return value


class ProblemIn(BaseModel):
    screen: str = Field(min_length=1, max_length=40)
    app_version: str = Field(min_length=1, max_length=40)
    platform: str = Field(min_length=1, max_length=60)
    lang: Optional[str] = Field(default=None, max_length=5)
    kind: Optional[Literal["broken", "wrong_answer", "looks_wrong", "slow", "account", "other"]] = None
    note: Optional[str] = Field(default=None, max_length=MAX_NOTE)
    expected: Optional[str] = Field(default=None, max_length=MAX_EXPECTED)
    frequency: Optional[Literal["once", "sometimes", "always"]] = None

    picture: Optional[str] = Field(default=None, max_length=len(_JPEG) + MAX_PICTURE * 4 // 3 + 4)

    @field_validator("picture")
    @classmethod
    def _a_jpeg(cls, value):
        """Back to bare base64, and only if it really is a JPEG."""
        if value is None:
            return None
        try:
            raw = base64.b64decode(value.removeprefix(_JPEG), validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("That picture could not be read.") from None
        if not (raw.startswith(b"\xff\xd8\xff") and raw.endswith(b"\xff\xd9")):
            raise ValueError("That picture could not be read.")
        return base64.b64encode(raw).decode()

    @field_validator("screen", "app_version", "platform", "lang")
    @classmethod
    def _short(cls, value):
        return value if value is None else _clean(value)


class ProblemNoteIn(BaseModel):
    note: str = Field(min_length=1, max_length=MAX_NOTE)


# The app sends the view's internal name; people read the name in the menu.
SCREEN_NAMES = {
    "home": "Home", "tutor": "ClimbAI", "checklist": "Homework", "focus": "Focus mode",
    "history": "Done & dusted", "crew": "Friends", "week": "This week", "myclasses": "My classes",
    "settings": "Settings", "sign-in": "the sign-in screen", "other": "another place",
    # where a person was reported from
    "crew-card": "their card in Friends", "crew-request": "a friend request", "messages": "the chat",
}
LANGUAGES = {"en": "English", "bg": "Bulgarian"}


def screen_name(view: Optional[str]) -> str:
    if view in (None, "", "unknown"):
        return "an unknown screen"
    return SCREEN_NAMES.get(view, view)


def _notify(report_id: str, subject: str, picture: Optional[str] = None, **parts) -> None:
    """Email the developer. `parts` are those of email_design.report, and
    `picture` is a JPEG in base64."""
    inbox = os.environ.get("SUPPORT_INBOX", "").strip()
    if not inbox:
        return
    if not picture:
        page, text = email_design.report(**parts)
        email_service.send_email(inbox, f"{subject} [{report_id[:8]}]", page, text)
        return
    page, text = email_design.report(**parts, picture="cid:screen")
    email_service.send_email(inbox, f"{subject} [{report_id[:8]}]", page, text, attachments=[
        {"filename": "screen.jpg", "content": picture, "content_type": "image/jpeg", "content_id": "screen"}])


def _who(user: Optional[User]) -> list:
    if user is None:
        return [("From", "a guest, not signed in")]
    return [("From", f"@{user.username or '-'} ({user.role})"), ("Account", user.id)]


def _answers(report: ProblemReport) -> list:
    """The form's other answers, only those that were given."""
    kind = KINDS.get(report.kind, "")
    rows = [("Kind", kind[:1].upper() + kind[1:]), ("Expected", report.expected),
            ("How often", FREQUENCIES.get(report.frequency))]
    return [(label, value) for label, value in rows if value]


@router.post("/problem", status_code=201)
def report_problem(body: ProblemIn, request: Request, background: BackgroundTasks,
                   user: Optional[User] = Depends(get_current_user_optional),
                   db: Session = Depends(get_db)):
    rate_limit.enforce(request, "support-problem", max_calls=10, window_seconds=3600,
                       message="Thanks, we already have several reports from you. Please try again later.",
                       user=user)
    report = ProblemReport(user_id=user.id if user else None, screen=body.screen,
                           app_version=body.app_version, platform=body.platform, lang=body.lang,
                           kind=body.kind, note=(body.note or "").strip() or None,
                           expected=(body.expected or "").strip() or None, frequency=body.frequency)
    db.add(report)
    db.commit()
    screen = screen_name(report.screen)
    background.add_task(
        _notify, report.id, f"Climby problem report: {screen}" + (f", {KINDS[report.kind]}" if report.kind else ""),
        title=f"A problem in {screen}",
        intro="Someone wrote what went wrong:" if report.note else
              "Someone sent a report without words. If they add what happened, it comes in a second email.",
        facts=[*_answers(report), *_who(user), ("Screen", screen), ("App", f"{report.app_version} on {report.platform}"),
               ("Language", LANGUAGES.get(report.lang, report.lang or "-"))],
        note=report.note or "", picture=body.picture)
    return {"id": report.id}


@router.patch("/problem/{report_id}")
def add_problem_note(report_id: str, body: ProblemNoteIn, request: Request, background: BackgroundTasks,
                     user: Optional[User] = Depends(get_current_user_optional),
                     db: Session = Depends(get_db)):
    rate_limit.enforce(request, "support-note", max_calls=20, window_seconds=3600,
                       message="Too many messages in a short time. Please wait a moment.", user=user)
    report = db.get(ProblemReport, report_id)
    # Someone else's report, or a guest's seen from an account, reads as absent.
    if report is None or report.user_id != (user.id if user else None):
        raise HTTPException(404, "That report was not found.")
    created = report.created_at if report.created_at.tzinfo else report.created_at.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) - created > NOTE_WINDOW:
        raise HTTPException(409, "That report is closed. Please send a new one.")
    report.note = body.note.strip()
    db.commit()
    screen = screen_name(report.screen)
    background.add_task(
        _notify, report.id, "Climby problem report: more detail",
        title=f"What happened in {screen}", intro="They added this to the report they sent.",
        facts=[*_who(user), ("Screen", screen)], note=report.note)
    return {"ok": True}
