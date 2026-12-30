# retention.py — what is deleted on its own, and when (PRI-06, Design 8).
#
#   question and answer history ............ 12 months after it was asked
#   sign-ups whose email was never confirmed  7 days (they cannot sign in)
#   codes, invites, sign-in handoffs ........ 1 day after they expired
#   failed-code counters .................... 1 day after the last one
#   failed-login counters ................... 30 days after the last one
#   copies of flagged chats ................. 90 days after they were made
#
# Page text read from photos (30 days), guests' page text (24 hours), unused
# parent links (7 days) and phone photos (10 minutes) already have their own
# sweeps next to the code that makes them.
#
# The sweep runs once a day per server process, started by whatever request
# comes first after that: Render sleeps a free service, so a timer would not
# fire, and the keep-awake ping is a request like any other. It runs in its
# own thread with its own database session, so no request waits for it, and
# a failure is logged and tried again on the next day.
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

log = logging.getLogger("climby.retention")

HISTORY_DAYS = 365
UNVERIFIED_DAYS = 7
SPENT_CODE_DAYS = 1
LOGIN_COUNTER_DAYS = 30
FLAG_DAYS = 90
EVERY_SECONDS = 24 * 3600

_lock = threading.Lock()
_last_started = 0.0


def sweep(db, now: datetime | None = None) -> dict:
    """Delete what has outlived its use. Returns how many rows of each went."""
    from account import erase_user
    from models import (CodeAttempt, FamilyInvite, KeptReport, LoginThrottle, MessageFlag, ScanHistory,
                        SignInHandoff, User, VerificationCode)
    now = now or datetime.now(timezone.utc)
    gone = {}

    gone["history"] = db.query(ScanHistory).filter(
        ScanHistory.created_at < now - timedelta(days=HISTORY_DAYS)
    ).delete(synchronize_session=False)

    # Never confirmed: the person cannot sign in, so cannot delete it either,
    # and it still holds a child's name and email. Google sign-ins arrive
    # confirmed and are never matched here.
    stale = [uid for (uid,) in db.query(User.id).filter(
        User.is_email_verified.is_(False),
        User.created_at < now - timedelta(days=UNVERIFIED_DAYS))]
    for uid in stale:
        erase_user(db, uid)
    gone["unverified_accounts"] = len(stale)

    spent = now - timedelta(days=SPENT_CODE_DAYS)
    gone["codes"] = db.query(VerificationCode).filter(
        VerificationCode.expires_at < spent).delete(synchronize_session=False)
    gone["family_invites"] = db.query(FamilyInvite).filter(
        FamilyInvite.expires_at < spent).delete(synchronize_session=False)
    gone["sign_in_handoffs"] = db.query(SignInHandoff).filter(
        SignInHandoff.expires_at < spent).delete(synchronize_session=False)
    gone["code_counters"] = db.query(CodeAttempt).filter(
        CodeAttempt.updated_at < spent,
        (CodeAttempt.locked_until.is_(None)) | (CodeAttempt.locked_until < now),
    ).delete(synchronize_session=False)
    gone["login_counters"] = db.query(LoginThrottle).filter(
        LoginThrottle.updated_at < now - timedelta(days=LOGIN_COUNTER_DAYS),
        (LoginThrottle.blocked_until.is_(None)) | (LoginThrottle.blocked_until < now),
    ).delete(synchronize_session=False)
    gone["message_flags"] = db.query(MessageFlag).filter(
        MessageFlag.created_at < now - timedelta(days=FLAG_DAYS)).delete(synchronize_session=False)
    gone["kept_reports"] = db.query(KeptReport).filter(
        KeptReport.created_at < now - timedelta(days=FLAG_DAYS)).delete(synchronize_session=False)

    db.commit()
    return gone


def _run() -> None:
    from db import SessionLocal
    try:
        with SessionLocal() as db:
            gone = sweep(db)
        if any(gone.values()):
            log.info("retention sweep: %s", gone)
    except Exception:
        log.exception("retention sweep failed; trying again tomorrow")


def due() -> bool:
    """Start today's sweep if this process has not started one in 24 hours."""
    global _last_started
    now = time.time()
    if now - _last_started < EVERY_SECONDS:
        return False
    with _lock:
        if now - _last_started < EVERY_SECONDS:
            return False
        _last_started = now
    threading.Thread(target=_run, name="retention-sweep", daemon=True).start()
    return True


class SweepDailyMiddleware:
    """Costs one clock comparison per request; starts the sweep when due."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            due()
        await self.app(scope, receive, send)
