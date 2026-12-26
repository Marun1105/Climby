# ages.py — a student's age, and a parent's yes below 14 (PRI-03).
#
# Under 14, the law here (GDPR Art. 8 as Bulgaria set it) wants a parent to
# agree before a child's data is processed for an online service, and the AI
# tutor is exactly that. Until now the only agreement was a sentence beside the
# Terms checkbox, ticked by the child.
#
# Now every student account holds a month and year of birth. Below 14 the app
# shows "Ask a parent to finish this" and sends the same email-plus-code check
# Friends uses (parent_check.py, purpose "account"). Until the parent says yes,
# the server refuses every AI call for that student, so the screen is not the
# only thing standing in the way. A student whose age is not known yet is
# refused too; otherwise not answering would be the way round.
#
# What it proves and what it does not is written at the top of parent_check.py.
from datetime import date
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

import holds
from models import ParentCheck, User

CONSENT_UNDER = 14
OLDEST_YEARS = 100        # a birth year further back than this is a typo
YOUNGEST_YEARS = 4        # nobody younger reads the app on their own


def age_from(year: int, month: int, today: Optional[date] = None) -> int:
    today = today or holds.local_date()
    return today.year - year - (1 if today.month < month else 0)


def account_age(user: User) -> Optional[int]:
    if not user.birth_year or not user.birth_month:
        return None
    return age_from(user.birth_year, user.birth_month)


def parent_said_yes(db: Session, user_id: str, purpose: str = "account") -> bool:
    return db.query(ParentCheck.id).filter(
        ParentCheck.student_id == user_id, ParentCheck.purpose == purpose,
        ParentCheck.confirmed_at.isnot(None), ParentCheck.withdrawn_at.is_(None)).first() is not None


def status(db: Session, user: User) -> str:
    """"ok", "needs_birth" or "needs_parent". Parents and teachers are adults
    by their role and are never asked."""
    if (user.role or "student") != "student":
        return "ok"
    age = account_age(user)
    if age is None:
        return "needs_birth"
    if age >= CONSENT_UNDER or parent_said_yes(db, user.id):
        return "ok"
    return "needs_parent"


REFUSED = {
    "needs_birth": "Tell Climby your month and year of birth first.",
    "needs_parent": "A parent needs to allow Climby first. Ask them to open the email we sent.",
}


SIGN_IN = "Sign in to use ClimbAI."


def require_ok(db: Session, user: Optional[User]) -> None:
    """For every route that sends a student's words or pages to the AI.

    Guests get no AI at all (decision 8): the app shows them one "Sign in or
    sign up" button, and this is the lock behind it. It also closes the way
    round the parent's yes: signing out and asking as a guest.
    """
    if user is None:
        raise HTTPException(401, SIGN_IN)
    state = status(db, user)
    if state != "ok":
        raise HTTPException(403, REFUSED[state])
