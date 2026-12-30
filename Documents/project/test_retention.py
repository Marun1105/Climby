# test_retention.py — what is deleted on its own, and when (PRI-06).
import os
import tempfile
from datetime import datetime, timedelta, timezone

_tmp_db = os.path.join(tempfile.mkdtemp(), "retention.db")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp_db}"
os.environ.setdefault("JWT_SECRET", "test-secret-test-secret-test-secret")

import server  # noqa: E402,F401  (creates the tables)
import retention  # noqa: E402
import security  # noqa: E402
from db import SessionLocal  # noqa: E402
from models import (CodeAttempt, CodePurpose, FamilyInvite, LoginThrottle,  # noqa: E402
                    ScanHistory, SignInHandoff, Task, User, VerificationCode)

NOW = datetime.now(timezone.utc)


def _user(db, email, verified=True, age_days=0):
    user = User(display_name="R", email=email, role="student",
                is_email_verified=verified, created_at=NOW - timedelta(days=age_days))
    db.add(user)
    db.flush()
    return user


def test_history_older_than_twelve_months_goes():
    with SessionLocal() as db:
        u = _user(db, "hist@example.com")
        for days in (10, 364, 366, 800):
            db.add(ScanHistory(user_id=u.id, question=f"q{days}", answer="a",
                               created_at=NOW - timedelta(days=days)))
        db.commit()
        gone = retention.sweep(db, NOW)
        left = sorted(q for (q,) in db.query(ScanHistory.question).filter(ScanHistory.user_id == u.id))
    assert gone["history"] == 2
    assert left == ["q10", "q364"]


def test_a_sign_up_never_confirmed_goes_after_seven_days_with_everything_it_had():
    with SessionLocal() as db:
        old = _user(db, "never-confirmed@example.com", verified=False, age_days=8)
        new = _user(db, "pending@example.com", verified=False, age_days=2)
        kept = _user(db, "real@example.com", verified=True, age_days=400)
        db.add(Task(user_id=old.id, text="orphan"))
        db.add(VerificationCode(user_id=old.id, purpose=CodePurpose.verify_email,
                                code_hash="x", expires_at=NOW + timedelta(minutes=5)))
        db.commit()
        old_id, new_id, kept_id = old.id, new.id, kept.id
        gone = retention.sweep(db, NOW)
        ids = {i for (i,) in db.query(User.id)}
        assert old_id not in ids and new_id in ids and kept_id in ids
        assert db.query(Task).filter(Task.user_id == old_id).count() == 0
        assert db.query(VerificationCode).filter(VerificationCode.user_id == old_id).count() == 0
    assert gone["unverified_accounts"] >= 1


def test_spent_codes_invites_and_handoffs_go_a_day_after_expiry():
    with SessionLocal() as db:
        u = _user(db, "codes@example.com")
        for hours in (-1, 23, 25):   # negative: not expired yet
            ago = NOW - timedelta(hours=hours)
            db.add(VerificationCode(user_id=u.id, purpose=CodePurpose.verify_email,
                                    code_hash=f"h{hours}", expires_at=ago))
            db.add(FamilyInvite(student_user_id=u.id, code=f"INV{hours}", expires_at=ago))
            db.add(SignInHandoff(code_hash=f"c{hours}", user_id=u.id, nonce="n", expires_at=ago))
        db.commit()
        retention.sweep(db, NOW)
        assert db.query(VerificationCode).filter(VerificationCode.user_id == u.id).count() == 2
        assert db.query(FamilyInvite).filter(FamilyInvite.student_user_id == u.id).count() == 2
        assert db.query(SignInHandoff).filter(SignInHandoff.user_id == u.id).count() == 2


def test_counters_go_but_never_while_they_still_block():
    with SessionLocal() as db:
        u = _user(db, "count@example.com")
        db.add(CodeAttempt(user_id=u.id, purpose=CodePurpose.reset_password, updated_at=NOW - timedelta(days=2)))
        db.add(LoginThrottle(key="old", failures=3, updated_at=NOW - timedelta(days=31)))
        db.add(LoginThrottle(key="recent", failures=3, updated_at=NOW - timedelta(days=5)))
        db.add(LoginThrottle(key="still-blocked", failures=12, updated_at=NOW - timedelta(days=31),
                             blocked_until=NOW + timedelta(minutes=5)))
        db.commit()
        retention.sweep(db, NOW)
        assert db.query(CodeAttempt).filter(CodeAttempt.user_id == u.id).count() == 0
        keys = {k for (k,) in db.query(LoginThrottle.key)}
        assert "old" not in keys and {"recent", "still-blocked"} <= keys


def test_the_sweep_starts_once_a_day_and_never_in_the_request(monkeypatch):
    started = []
    monkeypatch.setattr(retention, "_last_started", 0.0)
    monkeypatch.setattr(retention.threading, "Thread",
                        lambda target, **kw: type("T", (), {"start": lambda self: started.append(target)})())
    assert retention.due() is True
    assert retention.due() is False
    assert started == [retention._run]
    monkeypatch.setattr(retention, "_last_started", retention._last_started - retention.EVERY_SECONDS)
    assert retention.due() is True


def test_a_failing_sweep_is_logged_not_raised(monkeypatch, caplog):
    def broken(db, now=None):
        raise RuntimeError("database down")
    monkeypatch.setattr(retention, "sweep", broken)
    with caplog.at_level("ERROR", logger="climby.retention"):
        retention._run()
    assert "retention sweep failed" in caplog.text
