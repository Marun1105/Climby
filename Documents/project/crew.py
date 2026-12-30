# crew.py — Crew (Friends in the app): friends side by side, and the points they earn.
#
# The rules the owner chose (docs/plan-2026-10-social.md):
#   - Crew is for students. It is set up once: month and year of birth (the
#     age rules need an age, not a grade) and a username to be found by.
#   - Under PARENT_APPROVAL_UNDER, it opens only after a linked parent allows
#     it from their own account. The approval lasts as long as that link.
#   - Everyone can be found by username; friends only when both say yes.
#   - A block is total: neither sees the other in search, Crew or requests.
#   - Friends see each other's photo, grade, holds, streak and whether a focus
#     session is running — never tasks, questions or anything else.
import base64
import binascii
import json
import re
from datetime import date, datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import holds
import support
from family import is_confirmed_parent, require_parent_role, require_real_parent
import rate_limit
from auth import get_current_user
from db import get_db
from models import (Block, FamilyLink, FriendMessage, FriendRequest, Friendship, HoldEntry, ParentCheck, SafetySignal,
                    SocialProfile, User, UserReport)
from schemas import image_media_type

router = APIRouter(prefix="/crew", tags=["crew"])


def _commit(db: Session) -> None:
    """Commit; a double click that raced itself into a unique constraint is
    not an error — the first click already did what the second asked for."""
    try:
        db.commit()
    except IntegrityError:
        db.rollback()

# Bulgaria's age of digital consent is 14 (GDPR art. 8), so below it Crew
# needs a parent. Raised from the owner's first choice of 12 on 2026-10-29.
PARENT_APPROVAL_UNDER = 14
MIN_AGE, MAX_AGE = 6, 20
LIVE_FOR = timedelta(minutes=3)          # one missed heartbeat is not the end of a session
MAX_AVATAR_BYTES = 120_000               # the editor saves 256 px JPEG, about 20 KB
USERNAME = re.compile(r"^[a-z0-9](?:[a-z0-9._]{1,18})[a-z0-9]$")
from schemas import RESERVED_USERNAMES as RESERVED  # one list, shared with sign-up
MAX_FRIENDS = 200

# Warnings on a friend request (solutions Design 1). They inform; they never
# block. Anyone may add anyone, and the person asked decides with these in view.
NEW_ACCOUNT_DAYS = 7          # "New account, 2 days old"
BIG_GAP = 3                   # grades apart, or years apart when a grade is missing
REPORTED_BY = 2               # different people, so one grudge is not a label
REPORTS_COUNT_FOR = timedelta(days=180)
REPORTED_MESSAGES = 30        # the end of the chat a report takes with it


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def age_of(profile: SocialProfile, today: Optional[date] = None) -> int:
    today = today or holds.local_date()
    return today.year - profile.birth_year - (1 if today.month < profile.birth_month else 0)


def allowed_by_email(db: Session, student_id: str) -> bool:
    """A parent said yes through the emailed link and code (parent_check.py)
    and has not switched it off since."""
    return db.query(ParentCheck.id).filter(
        ParentCheck.student_id == student_id, ParentCheck.purpose == "friends",
        ParentCheck.confirmed_at.isnot(None), ParentCheck.withdrawn_at.is_(None)).first() is not None


def _approved(db: Session, profile: SocialProfile) -> bool:
    """A parent's yes: by email (decision 1), or from a linked parent account,
    which counts only while that parent is still linked."""
    if allowed_by_email(db, profile.user_id):
        return True
    if not profile.parent_approved_at or not profile.parent_approved_by:
        return False
    # ...and only while the one who said yes is still a parent account (SEC-18).
    return db.query(FamilyLink.id).join(User, User.id == FamilyLink.parent_user_id).filter(
        FamilyLink.parent_user_id == profile.parent_approved_by,
        FamilyLink.student_user_id == profile.user_id,
        User.role == "parent").first() is not None


def state(db: Session, user: User, profile: Optional[SocialProfile] = None) -> str:
    """'role' | 'setup' | 'parent' | 'ok' — what this account may do in Crew."""
    if (user.role or "student") != "student":
        return "role"
    profile = profile if profile is not None else db.get(SocialProfile, user.id)
    if profile is None or not user.username:
        return "setup"
    if age_of(profile) < PARENT_APPROVAL_UNDER and not _approved(db, profile):
        return "parent"
    return "ok"


def _blocked_ids(db: Session, uid: str) -> set:
    rows = db.query(Block.blocker_id, Block.blocked_id).filter(
        or_(Block.blocker_id == uid, Block.blocked_id == uid)).all()
    return {b if a == uid else a for a, b in rows}


def _friend_ids(db: Session, uid: str) -> set:
    rows = db.query(Friendship.user_a, Friendship.user_b).filter(
        or_(Friendship.user_a == uid, Friendship.user_b == uid)).all()
    return {b if a == uid else a for a, b in rows}


def _pair(a: str, b: str):
    return (a, b) if a < b else (b, a)


def _visible(db: Session, ids) -> dict:
    """{id: (user, profile)} for the accounts that are set up and allowed in Crew."""
    ids = list(set(ids))
    if not ids:
        return {}
    users = {u.id: u for u in db.query(User).filter(User.id.in_(ids))}
    profiles = {p.user_id: p for p in db.query(SocialProfile).filter(SocialProfile.user_id.in_(ids))}
    out = {}
    for uid, u in users.items():
        p = profiles.get(uid)
        if p is not None and state(db, u, p) == "ok":
            out[uid] = (u, p)
    return out


def _by_username(db: Session, me: User, username: str) -> User:
    name = (username or "").strip().lstrip("@").lower()
    other = db.query(User).filter(func.lower(User.username) == name).first() if name else None
    # One answer for "nobody", "blocked" and "not in Crew": none of them is
    # anyone's business, and different answers would say which it was.
    if (other is None or other.id == me.id or other.id in _blocked_ids(db, me.id)
            or other.id not in _visible(db, [other.id])):
        raise HTTPException(404, "Nobody with that username.")
    return other


def _person(u: User, p: SocialProfile, h: dict, mutual: int = 0, own: bool = False) -> dict:
    """A friend, or yourself (own=True). A friend's numbers and their "studying
    now" are shown only if that friend has chosen to share them; your own are
    always yours to see."""
    now = _now()
    live_until = _as_utc(p.live_until)
    show_live = own or bool(p.share_live)
    show_points = own or bool(p.share_points)
    show_photo = own or bool(p.share_photo)
    live = bool(show_live and live_until and live_until > now)
    since = _as_utc(p.live_since)
    out = {
        "username": u.username,
        "name": u.display_name,
        "grade": u.grade,
        "avatar": p.avatar if show_photo else None,
        "holds_week": h.get("week", 0) if show_points else 0,
        "holds_total": h.get("total", 0) if show_points else 0,
        "streak": h.get("streak", 0) if show_points else 0,
        "shares_points": show_points,
        "live": live,
        "live_minutes": max(1, int((now - since).total_seconds() // 60)) if live and since else 0,
        "mutual": mutual,
    }
    if own:
        out["share_live"] = bool(p.share_live)
        out["share_points"] = bool(p.share_points)
        out["share_photo"] = bool(p.share_photo)
    return out


def _stranger(u: User, mutual: int = 0) -> dict:
    """Someone who is not (yet) a friend: who they are, never how they are
    doing, and no photo — the photo is for friends."""
    return {
        "username": u.username, "name": u.display_name, "grade": u.grade, "avatar": None,
        "holds_week": 0, "holds_total": 0, "streak": 0, "shares_points": False,
        "live": False, "live_minutes": 0,
        "mutual": mutual,
    }


def _friend_map(db: Session, ids) -> dict:
    """{id: set of friend ids} for many people in one query."""
    ids = list({i for i in ids if i})
    out = {i: set() for i in ids}
    if not ids:
        return out
    for a, b in db.query(Friendship.user_a, Friendship.user_b).filter(
            or_(Friendship.user_a.in_(ids), Friendship.user_b.in_(ids))):
        if a in out:
            out[a].add(b)
        if b in out:
            out[b].add(a)
    return out


def _reported_counts(db: Session, ids, besides: str) -> dict:
    """{id: how many different people reported them lately}, not counting
    `besides` (the person looking: their own report is not news to them)."""
    ids = list({i for i in ids if i})
    if not ids:
        return {}
    since = _now() - REPORTS_COUNT_FOR
    rows = (db.query(UserReport.reported_id, func.count(func.distinct(UserReport.reporter_id)))
            .filter(UserReport.reported_id.in_(ids), UserReport.reporter_id != besides,
                    UserReport.created_at >= since, UserReport.status != "dismissed")
            .group_by(UserReport.reported_id).all())
    return dict(rows)


def _warnings(me: User, my_profile: SocialProfile, other: User, their_profile: SocialProfile,
              mutual: int, reported: int) -> list:
    """What someone asked to be friends should know about the person asking.
    Only facts they could mostly see anyway, put into words: never the other
    person's age, only how far apart the two are."""
    out = []
    if not mutual:
        out.append({"kind": "no_mutual"})
    created = _as_utc(other.created_at)
    if created is not None:
        days = max(0, (_now() - created).days)
        if days < NEW_ACCOUNT_DAYS:
            out.append({"kind": "new_account", "days": days})
    if me.grade and other.grade:
        if abs(me.grade - other.grade) >= BIG_GAP:
            out.append({"kind": "grade_gap", "grade": other.grade, "mine": me.grade})
    elif abs(age_of(my_profile) - age_of(their_profile)) >= BIG_GAP:
        out.append({"kind": "age_gap"})
    if reported >= REPORTED_BY:
        out.append({"kind": "reported"})
    return out


def _signal(db: Session, user_id: str, kind: str, other_id: Optional[str] = None, **detail) -> None:
    db.add(SafetySignal(user_id=user_id, other_id=other_id, kind=kind,
                        detail=json.dumps(detail, separators=(",", ":"))))


def _me(db: Session, user: User) -> SocialProfile:
    """The caller's own profile, or 403 with the state that is missing."""
    profile = db.get(SocialProfile, user.id)
    s = state(db, user, profile)
    if s != "ok":
        raise HTTPException(403, {"needs": s})
    return profile


# ---------------------------------------------------------------------------
# the Friends screen
# ---------------------------------------------------------------------------

@router.get("")
def crew(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    profile = db.get(SocialProfile, user.id)
    s = state(db, user, profile)
    if s != "ok":
        out = {"needs": s, "username": user.username, "grade": user.grade}
        if s == "parent":
            import parent_check  # here, not at the top: it imports this module
            out["has_parent"] = db.query(FamilyLink.id).filter(FamilyLink.student_user_id == user.id).first() is not None
            out["check"] = parent_check.status_for(db, user.id)
        return out

    blocked = _blocked_ids(db, user.id)
    friend_ids = _friend_ids(db, user.id) - blocked
    friends = _visible(db, friend_ids)

    # friends of friends: who to add next, by how many friends you share
    fof = {}
    if friend_ids:
        for a, b in db.query(Friendship.user_a, Friendship.user_b).filter(
                or_(Friendship.user_a.in_(list(friend_ids)), Friendship.user_b.in_(list(friend_ids)))):
            for x, y in ((a, b), (b, a)):
                if x in friend_ids and y != user.id and y not in friend_ids and y not in blocked:
                    fof[y] = fof.get(y, 0) + 1
    incoming_ids = [r.from_user_id for r in db.query(FriendRequest).filter(FriendRequest.to_user_id == user.id)]
    outgoing_ids = {r.to_user_id for r in db.query(FriendRequest).filter(FriendRequest.from_user_id == user.id)}
    suggested_ids = []
    others = _visible(db, [i for i in incoming_ids if i not in blocked] + suggested_ids)

    # numbers only for friends and yourself
    h = holds.totals(db, [user.id, *friends.keys()])
    their_friends = _friend_map(db, [*friends.keys(), *others.keys()])

    def mutual(uid: str) -> int:
        return len(their_friends.get(uid, set()) & friend_ids)

    reported = _reported_counts(db, [i for i in incoming_ids if i in others], user.id)

    def asking(uid: str) -> dict:
        u, p = others[uid]
        m = mutual(uid)
        return {**_stranger(u, m), "warnings": _warnings(user, profile, u, p, m, reported.get(uid, 0))}

    me = _person(user, profile, h.get(user.id, {}), own=True)
    return {
        "needs": None,
        "me": me,
        # By name, never by points: a list of friends is not a league table.
        "friends": [_person(u, p, h.get(uid, {}), mutual(uid)) for uid, (u, p) in
                    sorted(friends.items(), key=lambda kv: ((kv[1][0].display_name or "").lower(), kv[1][0].username or ""))],
        "incoming": [asking(i) for i in incoming_ids if i in others],
        "outgoing": [u.username for u in db.query(User).filter(User.id.in_(list(outgoing_ids)))] if outgoing_ids else [],
        # Nobody is suggested. A friend is someone whose username you were told,
        # not someone the app thought you might like to add.
        "suggested": [],
        "groups": [],
    }


@router.get("/holds")
def my_holds(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Just the numbers, for the counter in the menu: cheap enough to ask after
    every tick, answer and session. Holds are earned whether or not Crew is set up."""
    h = holds.totals(db, [user.id]).get(user.id, {})
    return {"total": h.get("total", 0), "week": h.get("week", 0)}


# ---------------------------------------------------------------------------
# setting up
# ---------------------------------------------------------------------------

class ProfileIn(BaseModel):
    # Optional since PRI-03: the account holds the age now, and when it does
    # these are ignored. An older app still sends them.
    birth_year: Optional[int] = Field(default=None, ge=1990, le=2100)
    birth_month: Optional[int] = Field(default=None, ge=1, le=12)
    username: str = Field(min_length=3, max_length=20)


@router.post("/profile")
def set_up(body: ProfileIn, request: Request,
           user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rate_limit.enforce(request, "crew-profile", max_calls=20, window_seconds=3600,
                       message="Too many attempts. Please wait a moment and try again.", user=user)
    if (user.role or "student") != "student":
        raise HTTPException(403, {"needs": "role"})
    name = body.username.strip().lstrip("@").lower()
    # The username is also what some students sign in with: Crew uses the one
    # the account has and never changes it.
    if user.username:
        if name != user.username.lower():
            raise HTTPException(409, f"Your username is @{user.username} — Friends uses that one.")
        name = user.username
    elif not USERNAME.match(name) or ".." in name or name in RESERVED:
        raise HTTPException(400, "Use 3–20 letters, numbers, dots or underscores, starting and ending with a letter or number.")
    taken = db.query(User.id).filter(func.lower(User.username) == name.lower(), User.id != user.id).first()
    if taken:
        raise HTTPException(409, "That username is taken.")

    # One source of truth: the account's month and year (PRI-03). The copy on
    # the Friends profile is written from it and never on its own.
    if user.birth_year and user.birth_month:
        year, month = user.birth_year, user.birth_month
    elif body.birth_year and body.birth_month:
        year, month = body.birth_year, body.birth_month
    else:
        raise HTTPException(400, "Choose your month and year of birth.")

    profile = db.get(SocialProfile, user.id)
    if profile is None:
        candidate = SocialProfile(user_id=user.id, birth_year=year, birth_month=month)
        if not MIN_AGE <= age_of(candidate) <= MAX_AGE:
            raise HTTPException(400, "Check the year of birth.")
        db.add(candidate)
        profile = candidate
        if not user.birth_year:
            user.birth_year, user.birth_month = year, month
        # Grade 1 starts the year a child turns 7. Three years off either way
        # is worth a look from the console (Design 3, Signals), not a refusal.
        if user.grade and abs(age_of(candidate) - (user.grade + 6)) >= BIG_GAP:
            _signal(db, user.id, "age_grade_mismatch", age=age_of(candidate), grade=user.grade)
    elif (profile.birth_year, profile.birth_month) != (year, month):
        # Set once. Otherwise the age rules are one click from meaning nothing.
        raise HTTPException(409, "The date of birth is already set. To correct it, write to us from Settings › Help & contact.")

    user.username = name
    try:
        db.commit()
    except IntegrityError:
        # the same username taken a moment ago, or a double click
        db.rollback()
        db.refresh(user)
        if (user.username or "").lower() != name.lower():
            raise HTTPException(409, "That username is taken.")
    return crew(user=user, db=db)


class AvatarIn(BaseModel):
    data: str = Field(max_length=200_000)


@router.post("/avatar")
def set_avatar(body: AvatarIn, request: Request,
               user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rate_limit.enforce(request, "crew-avatar", max_calls=30, window_seconds=3600,
                       message="Too many attempts. Please wait a moment and try again.", user=user)
    profile = db.get(SocialProfile, user.id)
    if profile is None:
        raise HTTPException(403, {"needs": "setup"})
    # Nothing is uploaded until the student has chosen to show it (PRI-02).
    if not profile.share_photo:
        raise HTTPException(409, "Turn on \"Show my photo to friends\" first.")
    m = re.match(r"^data:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/=]+)$", body.data or "")
    if not m:
        raise HTTPException(400, "That is not a picture.")
    try:
        raw = base64.b64decode(m.group(2), validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(400, "That is not a picture.")
    if len(raw) > MAX_AVATAR_BYTES or image_media_type(m.group(2)) != m.group(1):
        raise HTTPException(400, "That is not a picture, or it is too big.")
    profile.avatar = body.data
    db.commit()
    return {"status": "ok"}


@router.delete("/avatar")
def remove_avatar(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rate_limit.enforce(request, "crew-avatar", max_calls=30, window_seconds=3600,
                       message="That's a lot of changes at once. Please wait a moment.", user=user)
    profile = db.get(SocialProfile, user.id)
    if profile is not None:
        profile.avatar = None
        db.commit()
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# finding people and becoming friends
# ---------------------------------------------------------------------------

@router.get("/search")
def search(q: str, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rate_limit.enforce(request, "crew-search", max_calls=60, window_seconds=3600,
                       message="Too many searches. Please wait a moment.", user=user)
    profile = _me(db, user)
    name = " ".join(q.strip().lstrip("@").lower().split())
    if len(name) < 3 or len(name) > 40 or not re.match(r"^[\w .'-]+$", name):
        return []
    # By the first letters of a username or of any word in a name, from three
    # letters (the owner's choice, solutions Design 1, 10 Dec 2026). This lets
    # people find classmates without being told an exact username. The cost is
    # that strangers can browse; what keeps that in check: only students set up
    # in Friends show, never anyone blocked, at most 8 at a time, a stranger
    # sees no photo and no numbers, every request to someone arrives with
    # warnings, and the rate limit above.
    like = name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    hits = (db.query(User.id)
            .join(SocialProfile, SocialProfile.user_id == User.id)
            .filter(User.id != user.id, func.coalesce(User.role, "student") == "student",
                    or_(func.lower(User.username).like(like + "%", escape="\\"),
                        func.lower(User.display_name).like(like + "%", escape="\\"),
                        func.lower(User.display_name).like("% " + like + "%", escape="\\")))
            # more than shown: some will be hidden (not allowed in Friends yet, blocked)
            .limit(60).all())
    blocked = _blocked_ids(db, user.id)
    friends = _friend_ids(db, user.id)
    found = _visible(db, [i for (i,) in hits if i not in blocked and i not in friends])
    outgoing = {r.to_user_id for r in db.query(FriendRequest).filter(FriendRequest.from_user_id == user.id)}
    incoming = {r.from_user_id for r in db.query(FriendRequest).filter(FriendRequest.to_user_id == user.id)}
    their_friends = _friend_map(db, found.keys())
    reported = _reported_counts(db, [i for i in found if i in incoming], user.id)
    out = []
    def order(kv):
        u = kv[1][0]
        uname = (u.username or "").lower()
        return (uname != name, -len(their_friends.get(kv[0], set()) & friends), len(uname), uname)

    for uid, (u, p) in sorted(found.items(), key=order):
        m = len(their_friends.get(uid, set()) & friends)
        person = _stranger(u, m)
        person["request"] = "sent" if uid in outgoing else "incoming" if uid in incoming else None
        if person["request"] == "incoming":
            person["warnings"] = _warnings(user, profile, u, p, m, reported.get(uid, 0))
        out.append(person)
    return out[:8]


class UsernameIn(BaseModel):
    username: str = Field(min_length=1, max_length=40)


def _room_for_friends(db: Session, *ids) -> None:
    for uid in ids:
        if len(_friend_ids(db, uid)) >= MAX_FRIENDS:
            raise HTTPException(409, "That is a lot of friends already.")


def _befriend(db: Session, a: str, b: str) -> None:
    x, y = _pair(a, b)
    if not db.query(Friendship.id).filter(Friendship.user_a == x, Friendship.user_b == y).first():
        db.add(Friendship(user_a=x, user_b=y))
    db.query(FriendRequest).filter(or_(
        (FriendRequest.from_user_id == a) & (FriendRequest.to_user_id == b),
        (FriendRequest.from_user_id == b) & (FriendRequest.to_user_id == a))).delete(synchronize_session=False)


@router.post("/requests")
def send_request(body: UsernameIn, request: Request,
                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rate_limit.enforce(request, "crew-request", max_calls=40, window_seconds=3600,
                       message="Too many requests. Please wait a moment.", user=user)
    my_profile = _me(db, user)
    other = _by_username(db, user, body.username)
    if other.id in _friend_ids(db, user.id):
        return {"status": "friends"}
    _room_for_friends(db, user.id)
    # They asked first: saying it back is saying yes.
    if db.query(FriendRequest.id).filter(FriendRequest.from_user_id == other.id,
                                         FriendRequest.to_user_id == user.id).first():
        _room_for_friends(db, other.id)
        _befriend(db, user.id, other.id)
        _commit(db)
        return {"status": "friends"}
    if not db.query(FriendRequest.id).filter(FriendRequest.from_user_id == user.id,
                                             FriendRequest.to_user_id == other.id).first():
        db.add(FriendRequest(from_user_id=user.id, to_user_id=other.id))
        _record_request_signals(db, user, my_profile, other)
        _commit(db)
    return {"status": "sent"}


def _record_request_signals(db: Session, sender: User, sender_profile: SocialProfile, to: User) -> None:
    """The warnings the person asked will see, kept for the dev console, plus
    the one the console cares most about: someone much older asking someone
    younger. They are seen from the side of the person asked."""
    their_profile = db.get(SocialProfile, to.id)
    if their_profile is None:
        return
    mutual = len(_friend_ids(db, to.id) & _friend_ids(db, sender.id))
    reported = _reported_counts(db, [sender.id], to.id).get(sender.id, 0)
    for w in _warnings(to, their_profile, sender, sender_profile, mutual, reported):
        kind = w.pop("kind")
        _signal(db, sender.id, "request_" + kind, to.id, **w)
    gap = age_of(sender_profile) - age_of(their_profile)
    if gap >= BIG_GAP:
        _signal(db, sender.id, "request_to_younger", to.id, years=gap)


@router.post("/requests/accept")
def accept(body: UsernameIn, request: Request, user: User = Depends(get_current_user),
           db: Session = Depends(get_db)):
    rate_limit.enforce(request, "crew-answer", max_calls=60, window_seconds=3600,
                       message="That's a lot of changes at once. Please wait a moment.", user=user)
    _me(db, user)
    other = _by_username(db, user, body.username)
    if not db.query(FriendRequest.id).filter(FriendRequest.from_user_id == other.id,
                                             FriendRequest.to_user_id == user.id).first():
        raise HTTPException(404, "No request from that person.")
    _room_for_friends(db, user.id, other.id)
    _befriend(db, user.id, other.id)
    _commit(db)
    return {"status": "friends"}


@router.post("/requests/decline")
def decline(body: UsernameIn, request: Request, user: User = Depends(get_current_user),
            db: Session = Depends(get_db)):
    """Declines theirs, or takes back mine. Says nothing to the other person."""
    rate_limit.enforce(request, "crew-answer", max_calls=60, window_seconds=3600,
                       message="That's a lot of changes at once. Please wait a moment.", user=user)
    _me(db, user)
    name = body.username.strip().lstrip("@").lower()
    other = db.query(User).filter(func.lower(User.username) == name).first()
    if other is not None:
        db.query(FriendRequest).filter(or_(
            (FriendRequest.from_user_id == other.id) & (FriendRequest.to_user_id == user.id),
            (FriendRequest.from_user_id == user.id) & (FriendRequest.to_user_id == other.id),
        )).delete(synchronize_session=False)
        db.commit()
    return {"status": "ok"}


@router.post("/unfriend")
def unfriend(body: UsernameIn, request: Request, user: User = Depends(get_current_user),
             db: Session = Depends(get_db)):
    rate_limit.enforce(request, "crew-unfriend", max_calls=30, window_seconds=3600,
                       message="That's a lot of changes at once. Please wait a moment.", user=user)
    _me(db, user)
    name = body.username.strip().lstrip("@").lower()
    other = db.query(User).filter(func.lower(User.username) == name).first()
    if other is not None:
        x, y = _pair(user.id, other.id)
        db.query(Friendship).filter(Friendship.user_a == x, Friendship.user_b == y).delete(synchronize_session=False)
        db.commit()
    return {"status": "ok"}


@router.post("/block")
def block(body: UsernameIn, request: Request,
          user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Total and silent: the friendship and any request go, and neither of you
    finds the other again. The other person is not told."""
    rate_limit.enforce(request, "crew-block", max_calls=30, window_seconds=3600,
                       message="Too many attempts. Please wait a moment.", user=user)
    _me(db, user)
    name = body.username.strip().lstrip("@").lower()
    other = db.query(User).filter(func.lower(User.username) == name).first()
    # The same answer whether the name exists or not: this must not become a
    # way to test which usernames are real. Only people in Crew can be blocked.
    if other is None or other.id == user.id or db.get(SocialProfile, other.id) is None:
        return {"status": "ok"}
    _apply_block(db, user, other)
    _commit(db)
    return {"status": "ok"}


def _apply_block(db: Session, user: User, other: User) -> None:
    if not db.query(Block.id).filter(Block.blocker_id == user.id, Block.blocked_id == other.id).first():
        db.add(Block(blocker_id=user.id, blocked_id=other.id))
    x, y = _pair(user.id, other.id)
    db.query(Friendship).filter(Friendship.user_a == x, Friendship.user_b == y).delete(synchronize_session=False)
    db.query(FriendRequest).filter(or_(
        (FriendRequest.from_user_id == other.id) & (FriendRequest.to_user_id == user.id),
        (FriendRequest.from_user_id == user.id) & (FriendRequest.to_user_id == other.id),
    )).delete(synchronize_session=False)


@router.get("/blocked")
def blocked(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The people you blocked, newest first, so a block can be undone (GAP-01).

    Only your own blocks: whether someone blocked you is never shown. Works
    without a Friends profile in good standing too, because the way out of
    a block should not depend on a parent's switch."""
    rows = (db.query(User.username, User.display_name, Block.created_at)
            .join(Block, Block.blocked_id == User.id)
            .filter(Block.blocker_id == user.id)
            .order_by(Block.created_at.desc()).all())
    return [{"username": u, "name": n, "since": _as_utc(at).isoformat() if at else None} for u, n, at in rows]


@router.post("/unblock")
def unblock(body: UsernameIn, request: Request,
            user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Lifts your block. It does not make you friends again, and a block the
    other person placed on you stays. The same answer whatever the name."""
    rate_limit.enforce(request, "crew-block", max_calls=30, window_seconds=3600,
                       message="Too many attempts. Please wait a moment.", user=user)
    name = body.username.strip().lstrip("@").lower()
    other = db.query(User).filter(func.lower(User.username) == name).first()
    if other is not None:
        db.query(Block).filter(Block.blocker_id == user.id, Block.blocked_id == other.id) \
            .delete(synchronize_session=False)
        _commit(db)
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# reporting (GAP-01, solutions Design 2)
# ---------------------------------------------------------------------------
# No form. The tap files the report with what a moderator needs, blocks the
# person unless the child switches that off, and only then asks, optionally,
# what happened. The reported person is never told, and never sees it in
# their data download.

REPORT_MERGE = timedelta(days=1)
MAX_REPORT_NOTE = 1000
# What the form offers, and how the emails to the developer say it.
REASON_NAMES = {"mean": "Mean or bullying", "threats": "Threats", "sexual": "Something sexual",
                "personal": "Asks for or shares personal info", "pretending": "Pretends to be someone else",
                "other": "Something else"}
Reason = Literal["mean", "threats", "sexual", "personal", "pretending", "other"]
RELATIONS = {"friend": "friends", "request_in": "a waiting request from the reported person",
             "request_out": "a waiting request to the reported person", "stranger": "not connected"}


class ReportIn(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    screen: str = Field(default="friends", max_length=40, pattern=r"^[\w-]+$")
    app_version: Optional[str] = Field(default=None, max_length=40, pattern=r"^[\w .,:/()+-]*$")
    block: bool = True
    # apps up to 1.2.0 send neither
    reason: Optional[Reason] = None
    note: Optional[str] = Field(default=None, max_length=MAX_REPORT_NOTE)


class ReportReasonIn(BaseModel):
    reason: Optional[Reason] = None


def _relation(db: Session, me: str, other: str) -> str:
    if other in _friend_ids(db, me):
        return "friend"
    pending = db.query(FriendRequest.from_user_id).filter(or_(
        (FriendRequest.from_user_id == other) & (FriendRequest.to_user_id == me),
        (FriendRequest.from_user_id == me) & (FriendRequest.to_user_id == other))).first()
    if pending:
        return "request_in" if pending[0] == other else "request_out"
    return "stranger"


def _interactions(db: Session, me: str, other: str) -> list:
    """The last ten requests, friendships and cheers between the two, newest first."""
    events = []
    for f, t_, at in db.query(FriendRequest.from_user_id, FriendRequest.to_user_id, FriendRequest.created_at).filter(or_(
            (FriendRequest.from_user_id == other) & (FriendRequest.to_user_id == me),
            (FriendRequest.from_user_id == me) & (FriendRequest.to_user_id == other))):
        events.append(("request", "them" if f == other else "reporter", at))
    x, y = _pair(me, other)
    for (at,) in db.query(Friendship.created_at).filter(Friendship.user_a == x, Friendship.user_b == y):
        events.append(("became_friends", "both", at))
    for uid, ref, at in db.query(HoldEntry.user_id, HoldEntry.ref, HoldEntry.created_at).filter(
            HoldEntry.reason == "cheer",
            or_((HoldEntry.user_id == me) & HoldEntry.ref.like(other + ":%"),
                (HoldEntry.user_id == other) & HoldEntry.ref.like(me + ":%"))):
        events.append(("cheer", "them" if uid == me else "reporter", at))
    events.sort(key=lambda e: _as_utc(e[2]) or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    return [{"what": w, "by": b, "at": _as_utc(at).isoformat() if at else None} for w, b, at in events[:10]]


def _snapshot(db: Session, other: User, relation: str) -> dict:
    """What the reporter could see of them at that moment: the photo only if
    they were friends and it was shared with friends."""
    profile = db.get(SocialProfile, other.id)
    photo = profile.avatar if (profile and relation == "friend" and profile.share_photo) else None
    return {"name": other.display_name, "username": other.username, "grade": other.grade, "photo": photo}


def messages_between(db: Session, a: str, b: str, limit: int) -> list:
    """The last `limit` messages between two people, oldest first (messages.py)."""
    x, y = _pair(a, b)
    rows = (db.query(FriendMessage).filter(FriendMessage.user_a == x, FriendMessage.user_b == y)
            .order_by(FriendMessage.created_at.desc(), FriendMessage.id.desc()).limit(limit).all())
    return [{"from": m.sender_id, "text": m.text, "at": _as_utc(m.created_at).isoformat()} for m in reversed(rows)]


def _reported_messages(db: Session, me: str, other: str) -> list:
    return [{"by": "reporter" if m["from"] == me else "them", "text": m["text"], "at": m["at"]}
            for m in messages_between(db, me, other, REPORTED_MESSAGES)]


@router.post("/report")
def report(body: ReportIn, request: Request, background: BackgroundTasks,
           user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rate_limit.enforce(request, "crew-report", max_calls=20, window_seconds=3600,
                       message="Thanks, we already have your reports. Please wait a moment.", user=user)
    name = body.username.strip().lstrip("@").lower()
    other = db.query(User).filter(func.lower(User.username) == name).first()
    # The same answer whether the name exists or not, as for a block.
    if other is None or other.id == user.id or db.get(SocialProfile, other.id) is None:
        return {"status": "ok", "id": None, "blocked": False}

    note = (body.note or "").strip() or None
    since = _now() - REPORT_MERGE
    existing = (db.query(UserReport)
                .filter(UserReport.reporter_id == user.id, UserReport.reported_id == other.id,
                        UserReport.created_at >= since)
                .order_by(UserReport.created_at.desc()).first())
    # The report takes the end of their chat with it: messages can be deleted by
    # either of them, and a second report on the same day adds what came since.
    messages = _reported_messages(db, user.id, other.id)
    if existing is not None:
        existing.taps = (existing.taps or 1) + 1
        existing.updated_at = _now()
        snapshot = json.loads(existing.snapshot)
        kept = snapshot.get("messages", [])
        messages = [m for m in messages if m not in kept]
        if messages:
            existing.snapshot = json.dumps({**snapshot, "messages": kept + messages}, ensure_ascii=False)
        said = bool(note) and note not in (existing.note or "").split("\n\n")
        fresh = bool(messages or said
                     or (body.reason and body.reason != existing.reason))
        if said:
            existing.note = f"{existing.note}\n\n{note}" if existing.note else note
        existing.reason = body.reason or existing.reason
        row = existing
    else:
        relation = _relation(db, user.id, other.id)
        row = UserReport(reporter_id=user.id, reported_id=other.id, screen=body.screen, relation=relation,
                         snapshot=json.dumps({**_snapshot(db, other, relation), "messages": messages},
                                             ensure_ascii=False),
                         interactions=json.dumps(_interactions(db, user.id, other.id)),
                         reason=body.reason, note=note, app_version=body.app_version)
        db.add(row)
        fresh = True
    if body.block:
        _apply_block(db, user, other)
    _commit(db)
    if fresh:
        by = {"reporter": f"@{user.username or '-'}", "them": f"@{other.username}"}
        background.add_task(
            support._notify, row.id, "Climby: someone was reported in Friends",
            title=f"@{other.username} was reported",
            intro="Someone reported them in Friends"
                  + (" and wrote:" if note else "." if body.reason
                     else ". If they also say why, it comes in a second email."),
            note=note or "",
            facts=[*([("Reason", REASON_NAMES[body.reason])] if body.reason else []),
                   ("Reported", f"@{other.username} ({other.display_name})"), ("Account", other.id),
                   ("Reported by", by["reporter"]), ("Account", user.id),
                   ("Connection", RELATIONS.get(row.relation, row.relation)),
                   ("From", support.screen_name(row.screen)),
                   ("Blocked too", "yes" if body.block else "no"),
                   ("Lately", f"{len(json.loads(row.interactions))} requests or cheers between them")],
            chat=[{**m, "by": by[m["by"]]} for m in messages],
            footer="Times are in UTC." if messages else "")
    return {"status": "ok", "id": row.id, "blocked": body.block}


@router.patch("/report/{report_id}")
def report_reason(report_id: str, body: ReportReasonIn, request: Request, background: BackgroundTasks,
                  user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rate_limit.enforce(request, "crew-report-reason", max_calls=40, window_seconds=3600,
                       message="Too many changes at once. Please wait a moment.", user=user)
    row = db.get(UserReport, report_id)
    if row is None or row.reporter_id != user.id:
        raise HTTPException(404, "That report was not found.")
    if _now() - _as_utc(row.created_at) > REPORT_MERGE:
        raise HTTPException(409, "That report is closed. Please send a new one.")
    row.reason = body.reason
    row.updated_at = _now()
    _commit(db)
    if body.reason:
        other = db.get(User, row.reported_id)
        background.add_task(
            support._notify, row.id, "Climby: report reason",
            title=f"Why @{other.username if other else '-'} was reported",
            intro="The person who reported them chose a reason.",
            facts=[("Reason", REASON_NAMES[body.reason])])
    return {"status": "ok", "reason": row.reason}


# ---------------------------------------------------------------------------
# cheering, live, breaks
# ---------------------------------------------------------------------------

@router.post("/cheer")
def cheer(body: UsernameIn, request: Request,
          user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rate_limit.enforce(request, "crew-cheer", max_calls=60, window_seconds=3600,
                       message="Too many cheers. Please wait a moment.", user=user)
    _me(db, user)
    other = _by_username(db, user, body.username)
    if other.id not in _friend_ids(db, user.id):
        raise HTTPException(403, "You can cheer friends only.")
    given = holds.on_cheer(db, user.id, other.id)
    db.commit()
    if not given:
        raise HTTPException(409, "You already cheered them today.")
    return {"status": "ok", "holds": given}


class LiveIn(BaseModel):
    on: bool


@router.post("/live")
def live(body: LiveIn, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """A focus session running: sent at the start and then every minute."""
    rate_limit.enforce(request, "crew-live", max_calls=240, window_seconds=3600,
                       message="Too many updates.", user=user)
    profile = db.get(SocialProfile, user.id)
    if profile is None:
        return {"status": "ignored"}           # not in Crew: nobody to tell
    now = _now()
    if body.on and not profile.share_live:
        return {"status": "ignored"}           # studying invisibly: nothing is stored
    if body.on:
        until = _as_utc(profile.live_until)
        if not until or until <= now:
            profile.live_since = now
        profile.live_until = now + LIVE_FOR
    else:
        profile.live_since = None
        profile.live_until = None
    db.commit()
    return {"status": "ok"}


class SharingIn(BaseModel):
    live: Optional[bool] = None
    points: Optional[bool] = None
    photo: Optional[bool] = None


@router.post("/sharing")
def sharing(body: SharingIn, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """What friends may see of you. All three start off; each is its own switch."""
    rate_limit.enforce(request, "crew-sharing", max_calls=60, window_seconds=3600,
                       message="That's a lot of changes at once. Please wait a moment.", user=user)
    profile = _me(db, user)
    if body.live is not None:
        profile.share_live = body.live
        if not body.live:                      # invisible from this moment, not from the next session
            profile.live_since = profile.live_until = None
    if body.points is not None:
        profile.share_points = body.points
    if body.photo is not None:
        profile.share_photo = body.photo
        if not body.photo:                     # off means no copy on the server, not a hidden one
            profile.avatar = None
    db.commit()
    return {"share_live": bool(profile.share_live), "share_points": bool(profile.share_points),
            "share_photo": bool(profile.share_photo)}


@router.post("/break")
def took_break(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rate_limit.enforce(request, "crew-break", max_calls=20, window_seconds=3600,
                       message="Too many breaks.", user=user)
    given = holds.on_break(db, user.id)
    db.commit()
    return {"holds": given}


# ---------------------------------------------------------------------------
# the parent's side
# ---------------------------------------------------------------------------

@router.get("/approvals")
def approvals(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """For a parent: each linked child, and whether Crew waits for their yes."""
    require_parent_role(user)
    links = db.query(FamilyLink).filter(FamilyLink.parent_user_id == user.id).all()
    out = []
    for link in links:
        profile = db.get(SocialProfile, link.student_user_id)
        if profile is None:
            continue
        young = age_of(profile) < PARENT_APPROVAL_UNDER
        out.append({
            "student_id": link.student_user_id,
            "needs_approval": young,
            "approved": young and _approved(db, profile),
            # only the adult whose email the parent check confirmed may say yes here
            "can_approve": young and _may_allow(db, user, link.student_user_id),
        })
    return out


def _may_allow(db: Session, parent: User, student_id: str) -> bool:
    """The adult the parent check confirmed; after a no, only the one who said it."""
    from parent_check import who_said_no
    said_no = who_said_no(db, student_id, "friends")
    if said_no and not allowed_by_email(db, student_id):
        return (parent.email or "").strip().lower() == said_no
    return is_confirmed_parent(db, parent, student_id)


class ApprovalIn(BaseModel):
    student_id: str = Field(min_length=1, max_length=64)
    allow: bool


@router.post("/approvals")
def set_approval(body: ApprovalIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    # checked again here, not only at linking: a role can be changed afterwards
    require_real_parent(user)
    linked = db.query(FamilyLink.id).filter(FamilyLink.parent_user_id == user.id,
                                            FamilyLink.student_user_id == body.student_id).first()
    profile = db.get(SocialProfile, body.student_id) if linked else None
    if profile is None:
        raise HTTPException(404, "No linked child with Friends set up.")
    if body.allow and not _may_allow(db, user, body.student_id):
        raise HTTPException(403, {"needs": "parent_email"})
    if body.allow:
        profile.parent_approved_at = _now()
        profile.parent_approved_by = user.id
    else:
        # An emailed yes counts too (_approved), so it has to end with the switch.
        if _approved(db, profile):
            from parent_check import switched_off_in_app
            switched_off_in_app(db, body.student_id, "friends",
                                user.email if _may_allow(db, user, body.student_id) else None)
        profile.parent_approved_at = None
        profile.parent_approved_by = None
        profile.live_since = profile.live_until = None
    db.commit()
    return {"status": "ok", "approved": body.allow}
