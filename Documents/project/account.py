# account.py — the account itself: change the password, take your data, leave.
#
# auth.py gets you in. This is what you can do about the account once you are:
# the three things a person is entitled to ask of an app that holds their data,
# and that a children's app in particular has to be able to answer without a
# human running a database query. Until now the only answer to "delete my
# child's account" was exactly that.
#
# Deletion is immediate and nothing is soft-deleted. One exception, written in the
# privacy policy: reports and flags about the account stay 90 days without its
# name (_keep_reports_about), so deleting it is not a way to erase them.
import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

import ages
import crew
import rate_limit
import security
import support
from auth import get_current_user
from db import get_db
from models import (
    Block, ClassroomMember, Classroom, CodeAttempt, FamilyInvite, FamilyLink, FocusSession,
    FriendMessage, FriendRequest, Friendship, HoldEntry, KeptReport, LoginThrottle, MessageFlag, OAuthIdentity,
    PairRequest, PairedDevice, ParentCheck, PhonePhoto, ProblemBrief, ProblemReport, SafetySignal,
    ScanHistory, SignInHandoff, SocialProfile, Task, User, UserReport, VerificationCode,
)
from schemas import ProfileUpdate, UserOut

router = APIRouter(prefix="/account", tags=["account"])


# ---------------------------------------------------------------------------
# password
# ---------------------------------------------------------------------------

class PasswordChange(BaseModel):
    # Optional only so a Google-only account gets a clear answer rather than a
    # 422; such an account sets its first password with an emailed code.
    current_password: Optional[str] = Field(default=None, max_length=200)
    new_password: str = Field(min_length=8, max_length=200)

    @field_validator("new_password")
    @classmethod
    def _not_common(cls, v):
        if security.is_common_password(v):
            raise ValueError(security.COMMON_PASSWORD_MESSAGE)
        return v


class PasswordChanged(BaseModel):
    token: str
    user: UserOut


@router.post("/password", response_model=PasswordChanged)
def change_password(
    body: PasswordChange,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rate_limit.enforce(request, "password-change", max_calls=10, window_seconds=3600,
                       message="Too many attempts. Please wait a moment and try again.", user=user)
    if not user.password_hash:
        # A first password needs the emailed code (SEC-11): /auth/set-password,
        # or the "Change password" card, which goes through the reset code.
        raise HTTPException(400, "This account has no password yet. "
                                 "Set one with the code we email you.")
    if not body.current_password or not security.verify_password(body.current_password, user.password_hash):
        # The same words as a wrong sign-in: nothing here should read
        # differently to someone holding a stolen session.
        raise HTTPException(400, "Incorrect email or password.")
    user.password_hash = security.hash_password(body.new_password)
    # Every other session is ended. Whoever else held a token — a shared
    # tablet, a stolen one — is out; this one continues with a fresh token.
    user.token_version = int(user.token_version or 0) + 1
    db.commit()
    db.refresh(user)
    return PasswordChanged(
        token=security.create_access_token(user.id, user.token_version),
        user=UserOut.model_validate(user),
    )


# ---------------------------------------------------------------------------
# profile
# ---------------------------------------------------------------------------

@router.patch("/profile", response_model=UserOut)
def update_profile(
    body: ProfileUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Grade, town, how they heard of Climby. Asked once after the first
    sign-in; changeable from Settings, with the name and the phone. A field
    left out is left alone."""
    changed = body.model_dump(exclude_unset=True)
    if "display_name" in changed and changed["display_name"] is None:
        del changed["display_name"]                     # a name is never removed
    if "phone" in changed:
        from auth import normalize_phone
        phone = normalize_phone(changed.pop("phone")) if body.phone else None
        if phone != user.phone:
            # A changed number is a new, unconfirmed one: it no longer resets
            # the password by SMS until it is confirmed (SMS is not set up).
            user.phone = phone
            user.pending_phone = None
            user.is_phone_verified = False
    for field, value in changed.items():
        setattr(user, field, value)
    db.commit()
    db.refresh(user)
    return UserOut.model_validate(user)


@router.post("/onboarded", response_model=UserOut)
def mark_onboarded(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The first-sign-in questions are done (answered or skipped). Idempotent."""
    if user.onboarded_at is None:
        user.onboarded_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(user)
    return UserOut.model_validate(user)


# ---------------------------------------------------------------------------
# age (PRI-03)
# ---------------------------------------------------------------------------

class BirthIn(BaseModel):
    birth_year: int = Field(ge=1900, le=2100)
    birth_month: int = Field(ge=1, le=12)
    # Sent the second time, after "Is that right?" for an age that does not fit
    # the grade. Some students really are older or younger than their class.
    confirm: bool = False


def _age_state(db: Session, user: User) -> dict:
    import parent_check
    state = ages.status(db, user)
    out = {"status": state, "age": ages.account_age(user)}
    if state == "needs_parent":
        out["check"] = parent_check.status_for(db, user.id, "account")
    return out


@router.get("/age")
def age_state(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """What the app must ask before ClimbAI opens: nothing, the birth month and
    year, or a parent's yes."""
    return _age_state(db, user)


@router.post("/birth")
def set_birth(body: BirthIn, request: Request,
              user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rate_limit.enforce(request, "account-birth", max_calls=20, window_seconds=3600,
                       message="Too many attempts. Please wait a moment and try again.", user=user)
    if (user.role or "student") != "student":
        raise HTTPException(403, "Only student accounts are asked for this.")
    if user.birth_year:
        if (user.birth_year, user.birth_month) == (body.birth_year, body.birth_month):
            return _age_state(db, user)
        # Set once. Otherwise "under 14" is one edit away from meaning nothing.
        raise HTTPException(409, "Your date of birth is already set. To correct it, "
                                 "write to us from Settings › Help & contact.")
    age = ages.age_from(body.birth_year, body.birth_month)
    if not ages.YOUNGEST_YEARS <= age <= ages.OLDEST_YEARS:
        raise HTTPException(400, "Check the year of birth.")
    # Grade 1 starts the year a child turns 7. Three years off is asked again,
    # not refused, and recorded for the console's Signals screen.
    if user.grade and abs(age - (user.grade + 6)) >= crew.BIG_GAP:
        if not body.confirm:
            return JSONResponse({"detail": {"needs": "confirm", "age": age, "grade": user.grade}},
                                status_code=409)
        crew._signal(db, user.id, "age_grade_mismatch", age=age, grade=user.grade)
    user.birth_year, user.birth_month = body.birth_year, body.birth_month
    db.commit()
    db.refresh(user)
    return _age_state(db, user)


# ---------------------------------------------------------------------------
# export
# ---------------------------------------------------------------------------

def _iso(dt) -> Optional[str]:
    if dt is None:
        return None
    if isinstance(dt, datetime) and dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


@router.get("/export")
def export_data(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Everything stored about this account, as one JSON file.

    Plain, readable, and complete: a person should be able to open it and see
    exactly what the privacy policy said would be there — and nothing that it
    said would not, which is why photos and other people's names are absent
    except where the person themselves made the link.
    """
    rate_limit.enforce(request, "export", max_calls=6, window_seconds=3600,
                       message="Too many exports in a short time. Please wait a moment.", user=user)

    tasks = db.query(Task).filter(Task.user_id == user.id).order_by(Task.created_at).all()
    scans = db.query(ScanHistory).filter(ScanHistory.user_id == user.id).order_by(ScanHistory.created_at).all()
    sessions = db.query(FocusSession).filter(FocusSession.user_id == user.id).order_by(FocusSession.created_at).all()
    briefs = db.query(ProblemBrief).filter(ProblemBrief.user_id == user.id).order_by(ProblemBrief.created_at).all()
    parents = (db.query(User.display_name, FamilyLink.created_at)
               .join(FamilyLink, FamilyLink.parent_user_id == User.id)
               .filter(FamilyLink.student_user_id == user.id).all())
    students = (db.query(User.display_name, FamilyLink.created_at)
                .join(FamilyLink, FamilyLink.student_user_id == User.id)
                .filter(FamilyLink.parent_user_id == user.id).all())
    classes_in = (db.query(Classroom.name, ClassroomMember.created_at)
                  .join(ClassroomMember, ClassroomMember.classroom_id == Classroom.id)
                  .filter(ClassroomMember.student_user_id == user.id).all())
    classes_own = db.query(Classroom).filter(Classroom.teacher_user_id == user.id).all()
    devices = db.query(PairedDevice).filter(PairedDevice.user_id == user.id).all()
    identities = db.query(OAuthIdentity).filter(OAuthIdentity.user_id == user.id).all()
    problems = db.query(ProblemReport).filter(ProblemReport.user_id == user.id).order_by(ProblemReport.created_at).all()

    data = {
        "exported_at": _iso(datetime.now(timezone.utc)),
        "account": {
            "display_name": user.display_name,
            "username": user.username,
            "email": user.email,
            "phone": user.phone,
            "pending_phone": user.pending_phone,
            "role": user.role,
            "role_chosen_at": _iso(user.role_chosen_at),
            "grade": user.grade,
            "birth": f"{user.birth_year}-{user.birth_month:02d}" if user.birth_year and user.birth_month else None,
            # PRI-03: the parents asked to allow Climby itself, and what they said
            "parent_permission": [{"email": c.parent_email, "sent_at": _iso(c.created_at),
                                   "allowed_at": _iso(c.confirmed_at), "withdrawn_at": _iso(c.withdrawn_at)}
                                  for c in db.query(ParentCheck).filter(ParentCheck.student_id == user.id,
                                                                        ParentCheck.purpose == "account")
                                  .order_by(ParentCheck.created_at)],
            "city": user.city,
            "country": user.country,
            "school": user.school,
            "heard_from": user.heard_from,
            "email_verified": bool(user.is_email_verified),
            "phone_verified": bool(user.is_phone_verified),
            "created_at": _iso(user.created_at),
            "terms_accepted_at": _iso(user.terms_accepted_at),
            "sign_in_providers": ["password"] * bool(user.password_hash) + [i.provider for i in identities],
        },
        "tasks": [{
            "text": t.text, "subject": t.subject, "deadline": t.deadline.isoformat() if t.deadline else None,
            "done": bool(t.done), "created_at": _iso(t.created_at), "completed_at": _iso(t.completed_at),
        } for t in tasks],
        "questions": [{
            "question": s.question, "answer": s.answer, "lang": s.lang, "asked_at": _iso(s.created_at),
            "solved_unaided": bool(s.solved_unaided),
        } for s in scans],
        "photographed_pages": [{
            "subject": b.subject, "what_was_read": b.read_text, "worked_solution": b.solution_text,
            "at": _iso(b.created_at),
        } for b in briefs],
        "study_sessions": [{
            "duration_seconds": s.duration_seconds, "at_desk_pct": s.presence_pct, "at": _iso(s.created_at),
        } for s in sessions],
        "rope_team": {
            "parents_with_access": [{"name": n, "since": _iso(at)} for n, at in parents],
            "students_i_see": [{"name": n, "since": _iso(at)} for n, at in students],
        },
        "classes": {
            "member_of": [{"name": n, "since": _iso(at)} for n, at in classes_in],
            "teaching": [{"name": c.name, "created_at": _iso(c.created_at)} for c in classes_own],
        },
        "linked_phones": [{"name": d.name, "since": _iso(d.created_at)} for d in devices],
        "problem_reports": [{
            "screen": support.screen_name(p.screen), "app_version": p.app_version, "device": p.platform,
            "kind": support.KINDS.get(p.kind), "note": p.note, "should_have_happened": p.expected,
            "how_often": support.FREQUENCIES.get(p.frequency), "at": _iso(p.created_at),
        } for p in problems],
        "friends": _friends_export(db, user),
    }
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return JSONResponse(data, headers={
        "Content-Disposition": f'attachment; filename="climby-export-{stamp}.json"',
        "Cache-Control": "no-store",
    })


def _friends_export(db: Session, user: User) -> dict:
    """Friends: the profile, friends by name, requests, blocks, every point earned."""
    profile = db.get(SocialProfile, user.id)
    if profile is None:
        return {"set_up": False}

    def names(ids):
        ids = list(ids)
        return [u.display_name for u in db.query(User).filter(User.id.in_(ids))] if ids else []

    friends = [b if a == user.id else a for a, b in db.query(Friendship.user_a, Friendship.user_b).filter(
        (Friendship.user_a == user.id) | (Friendship.user_b == user.id))]
    entries = db.query(HoldEntry).filter(HoldEntry.user_id == user.id).order_by(HoldEntry.created_at).all()
    return {
        "set_up": True,
        "birth": f"{profile.birth_year}-{profile.birth_month:02d}",
        "photo": profile.avatar,
        "photo_shown_to_friends": bool(profile.share_photo),
        "parent_approved_at": _iso(profile.parent_approved_at),
        "friends": names(friends),
        "requests_sent_to": names(r.to_user_id for r in db.query(FriendRequest).filter(FriendRequest.from_user_id == user.id)),
        "requests_from": names(r.from_user_id for r in db.query(FriendRequest).filter(FriendRequest.to_user_id == user.id)),
        "blocked": names(b.blocked_id for b in db.query(Block).filter(Block.blocker_id == user.id)),
        "points": [{"amount": e.amount, "for": e.reason, "at": _iso(e.created_at)} for e in entries],
        # Reports you made. Reports about you are not listed: they would say who made them.
        "reports_made": [{"about": n, "reason": r.reason, "note": r.note, "at": _iso(r.created_at)}
                         for r, n in db.query(UserReport, User.display_name)
                         .join(User, User.id == UserReport.reported_id)
                         .filter(UserReport.reporter_id == user.id).order_by(UserReport.created_at)],
        # The parents you asked to allow Friends or messages by email, and what they said.
        "parent_checks": [{"for": c.purpose, "email": c.parent_email, "sent_at": _iso(c.created_at),
                           "allowed_at": _iso(c.confirmed_at), "switched_off_at": _iso(c.withdrawn_at)}
                          for c in db.query(ParentCheck).filter(ParentCheck.student_id == user.id,
                                                                ParentCheck.purpose != "account")
                          .order_by(ParentCheck.created_at)],
        "messages": _message_export(db, user),
    }


def _message_export(db: Session, user: User) -> list:
    """Every message you wrote or were sent. Chats flagged for a look are not
    listed, for the same reason as reports about you."""
    rows = db.query(FriendMessage).filter(
        (FriendMessage.user_a == user.id) | (FriendMessage.user_b == user.id)).order_by(FriendMessage.created_at).all()
    names = dict(db.query(User.id, User.display_name).filter(
        User.id.in_({uid for m in rows for uid in (m.user_a, m.user_b)})).tuples())
    return [{"with": names.get(m.user_b if m.user_a == user.id else m.user_a),
             "from_me": m.sender_id == user.id, "text": m.text, "at": _iso(m.created_at)} for m in rows]


# ---------------------------------------------------------------------------
# deletion
# ---------------------------------------------------------------------------

class DeleteAccount(BaseModel):
    # The password, where there is one. An account made with Google confirms
    # by typing the word instead — there is nothing else it could type.
    password: Optional[str] = Field(default=None, max_length=200)
    confirm: Optional[str] = Field(default=None, max_length=32)


@router.delete("")
def delete_account(
    body: DeleteAccount,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rate_limit.enforce(request, "account-delete", max_calls=5, window_seconds=3600,
                       message="Too many attempts. Please wait a moment and try again.", user=user)
    if user.password_hash:
        if not body.password or not security.verify_password(body.password, user.password_hash):
            raise HTTPException(400, "Incorrect email or password.")
    elif (body.confirm or "").strip().upper() != "DELETE":
        raise HTTPException(400, 'Type DELETE to confirm.')

    erase_user(db, user.id)
    db.commit()
    return {"status": "deleted"}



def _keep_reports_about(db: Session, uid: str) -> None:
    """Copy what others reported about this account, and what was flagged in its
    chats, to KeptReport, without who it was."""
    about = str(uuid.uuid4())
    handle = db.query(User.username).filter(User.id == uid).scalar()
    mine = f"@{handle}" if handle else None

    def keep(kind, other_id, reason, detail, at):
        db.add(KeptReport(about=about, other_id=other_id, kind=kind, reason=reason,
                          detail=json.dumps(detail, ensure_ascii=False), happened_at=at))

    for r in db.query(UserReport).filter(UserReport.reported_id == uid):
        seen = json.loads(r.snapshot)
        keep("report", r.reporter_id, r.reason,
             {"note": r.note, "screen": r.screen, "relation": r.relation, "grade": seen.get("grade"),
              "messages": seen.get("messages", []), "lately": json.loads(r.interactions)}, r.created_at)
    for f in db.query(MessageFlag).filter(MessageFlag.about_id == uid):
        other_id = f.user_b if f.user_a == uid else f.user_a
        other = db.query(User.username).filter(User.id == other_id).scalar()
        # a name neither of them has now is an old one of either: "?"
        who = {f"@{other}": "other", mine: "them"}
        chat = [{**m, "by": who.get(m.get("by"), "?")} for m in json.loads(f.excerpt)]
        keep("flag", other_id, f.reason, {"messages": chat}, f.created_at)
    for s in db.query(SafetySignal).filter(SafetySignal.user_id == uid, SafetySignal.other_id.isnot(None)):
        keep("signal", s.other_id, s.kind, json.loads(s.detail or "{}"), s.created_at)
    db.flush()


def erase_user(db: Session, uid: str) -> None:
    """Everything an account owns, then the account. The caller commits.

    Used by "Delete account" and by the retention sweep for sign-ups that were
    never confirmed (PRI-06), so both remove exactly the same things.
    """
    # Order matters only where a row points at another row of ours: photos at
    # devices, members at classrooms. Everything else points at the user alone.
    device_ids = [d.id for d in db.query(PairedDevice.id).filter(PairedDevice.user_id == uid)]
    if device_ids:
        db.query(PhonePhoto).filter(PhonePhoto.device_id.in_(device_ids)).delete(synchronize_session=False)
    db.query(PhonePhoto).filter(PhonePhoto.user_id == uid).delete(synchronize_session=False)
    db.query(PairedDevice).filter(PairedDevice.user_id == uid).delete(synchronize_session=False)
    db.query(PairRequest).filter(PairRequest.user_id == uid).delete(synchronize_session=False)

    # A teacher's classes go with the teacher; their students simply stop being
    # in a class that no longer exists. A student's memberships go with them.
    class_ids = [c.id for c in db.query(Classroom.id).filter(Classroom.teacher_user_id == uid)]
    if class_ids:
        db.query(ClassroomMember).filter(ClassroomMember.classroom_id.in_(class_ids)).delete(synchronize_session=False)
        db.query(Classroom).filter(Classroom.id.in_(class_ids)).delete(synchronize_session=False)
    db.query(ClassroomMember).filter(ClassroomMember.student_user_id == uid).delete(synchronize_session=False)

    # Links in both directions: a parent who leaves stops seeing; a student who
    # leaves stops being seen. Nobody else's account changes otherwise.
    db.query(FamilyLink).filter((FamilyLink.parent_user_id == uid) | (FamilyLink.student_user_id == uid)).delete(synchronize_session=False)
    db.query(FamilyInvite).filter(FamilyInvite.student_user_id == uid).delete(synchronize_session=False)

    db.query(Task).filter(Task.user_id == uid).delete(synchronize_session=False)
    db.query(ScanHistory).filter(ScanHistory.user_id == uid).delete(synchronize_session=False)
    db.query(ProblemBrief).filter(ProblemBrief.user_id == uid).delete(synchronize_session=False)
    db.query(ProblemReport).filter(ProblemReport.user_id == uid).delete(synchronize_session=False)
    _keep_reports_about(db, uid)
    db.query(KeptReport).filter(KeptReport.other_id == uid).delete(synchronize_session=False)
    db.query(UserReport).filter((UserReport.reporter_id == uid) | (UserReport.reported_id == uid)).delete(synchronize_session=False)
    db.query(ParentCheck).filter(ParentCheck.student_id == uid).delete(synchronize_session=False)
    db.query(LoginThrottle).filter(LoginThrottle.key == hashlib.sha256(f"u:{uid}".encode()).hexdigest()).delete(synchronize_session=False)
    db.query(SafetySignal).filter((SafetySignal.user_id == uid) | (SafetySignal.other_id == uid)).delete(synchronize_session=False)
    db.query(FocusSession).filter(FocusSession.user_id == uid).delete(synchronize_session=False)
    db.query(VerificationCode).filter(VerificationCode.user_id == uid).delete(synchronize_session=False)
    db.query(CodeAttempt).filter(CodeAttempt.user_id == uid).delete(synchronize_session=False)
    db.query(OAuthIdentity).filter(OAuthIdentity.user_id == uid).delete(synchronize_session=False)
    db.query(SignInHandoff).filter(SignInHandoff.user_id == uid).delete(synchronize_session=False)

    # Crew: friendships, requests, blocks and messages in both directions, the
    # holds, the profile. A parent's approval they gave a child stops existing with
    # them (the child is asked again by another linked parent).
    db.query(Friendship).filter((Friendship.user_a == uid) | (Friendship.user_b == uid)).delete(synchronize_session=False)
    db.query(FriendRequest).filter((FriendRequest.from_user_id == uid) | (FriendRequest.to_user_id == uid)).delete(synchronize_session=False)
    db.query(Block).filter((Block.blocker_id == uid) | (Block.blocked_id == uid)).delete(synchronize_session=False)
    db.query(FriendMessage).filter((FriendMessage.user_a == uid) | (FriendMessage.user_b == uid)).delete(synchronize_session=False)
    db.query(MessageFlag).filter((MessageFlag.user_a == uid) | (MessageFlag.user_b == uid)).delete(synchronize_session=False)
    db.query(HoldEntry).filter(HoldEntry.user_id == uid).delete(synchronize_session=False)
    db.query(SocialProfile).filter(SocialProfile.parent_approved_by == uid).update(
        {SocialProfile.parent_approved_by: None, SocialProfile.parent_approved_at: None}, synchronize_session=False)
    db.query(SocialProfile).filter(SocialProfile.user_id == uid).delete(synchronize_session=False)
    db.query(User).filter(User.id == uid).delete(synchronize_session=False)
