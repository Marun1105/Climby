# messages.py: messages between two friends (docs/plan-2026-10-social.md, section 6).
#
#   who ........ two friends, both allowed. Under 14 a parent says yes to
#                messages separately: the yes to Friends was given to a page
#                that said there was no chat.
#   what ....... text and emoji. No photos, no groups.
#   checked .... every message, before it is delivered (message_check.py).
#   kept ....... until someone deletes it, and then it is gone from the server
#                for both. Unfriending or blocking closes a chat; it stays
#                stored, and "Delete all my messages" covers it.
#   read by .... the two of them. The developer is sent a copy only when a chat
#                is flagged or reported. A parent never sees messages.
import json
import re
from datetime import timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import and_, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import crew
import message_check
import parent_check
import rate_limit
import support
from auth import get_current_user
from db import get_db
from models import FriendMessage, MessageFlag, ParentCheck, SocialProfile, User

router = APIRouter(prefix="/messages", tags=["messages"])

MAX_TEXT = 1000
PAGE, MAX_PAGE = 50, 500
CONTEXT = 8                                # earlier messages the check reads along
EXCERPT = 30                               # messages copied when a chat is flagged
BULLYING_COUNTS_FOR = timedelta(days=30)
STRIKE = "strike"                          # a note that a message was bullying: no text, and nobody is emailed
AGE_GAP_EVERY = timedelta(days=7)          # an age-gap chat is raised weekly, not per message
EMAIL_EVERY = timedelta(days=1)            # one email a day per chat and reason

# Control characters, and the marks that reverse or hide text. The joiners
# that hold emoji together (U+200D, U+FE0F) stay.
_HIDDEN = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f\u200b\u200e\u200f\u202a-\u202e\u2060-\u2069\ufeff]")


class SendIn(BaseModel):
    # Made by the app for each message, so one sent twice (a lost answer, a
    # retry) is stored once.
    client_id: str = Field(min_length=8, max_length=40, pattern=r"^[\w-]+$")
    text: str = Field(min_length=1, max_length=MAX_TEXT)

    @field_validator("text")
    @classmethod
    def _readable(cls, value: str) -> str:
        value = _HIDDEN.sub("", value.replace("\r\n", "\n").replace("\t", " ")).strip()
        if not value:
            raise ValueError("Write something first.")
        return value


# ---------------------------------------------------------------------------
# who may write to whom
# ---------------------------------------------------------------------------

def _missing(db: Session, people: dict) -> dict:
    """{id: what still stops them} for {id: (user, profile)}, all already in
    good standing in Friends. None: nothing. Below 14 a parent says yes twice:
    to Climby ("account"), because an AI reads each message, and to messages
    ("parent")."""
    out = dict.fromkeys(people)
    young = [uid for uid, (_, profile) in people.items() if crew.age_of(profile) < crew.PARENT_APPROVAL_UNDER]
    if young:
        yes = set(db.query(ParentCheck.student_id, ParentCheck.purpose).filter(
            ParentCheck.student_id.in_(young), ParentCheck.purpose.in_(("account", "messages")),
            ParentCheck.confirmed_at.isnot(None), ParentCheck.withdrawn_at.is_(None)).tuples())
        for uid in young:
            out[uid] = ("account" if (uid, "account") not in yes
                        else "parent" if (uid, "messages") not in yes else None)
    return out


class _Chat:
    """The two ends of a conversation, checked: friends, not blocked, and the
    person asking may use messages. `open` says whether the friend may too."""

    def __init__(self, db: Session, user: User, username: str):
        self.me, self.profile = user, crew._me(db, user)
        needs = _missing(db, {user.id: (user, self.profile)})[user.id]
        if needs:
            raise HTTPException(403, {"needs": needs})
        self.friend = crew._by_username(db, user, username)
        if self.friend.id not in crew._friend_ids(db, user.id):
            raise HTTPException(403, "You can message friends only.")
        self.friend_profile = db.get(SocialProfile, self.friend.id)
        self.open = _missing(db, {self.friend.id: (self.friend, self.friend_profile)})[self.friend.id] is None
        self.pair = crew._pair(user.id, self.friend.id)

    @property
    def ages(self) -> tuple:
        return crew.age_of(self.profile), crew.age_of(self.friend_profile)


def _between(pair: tuple):
    return and_(FriendMessage.user_a == pair[0], FriendMessage.user_b == pair[1])


def _involving(uid: str):
    return or_(FriendMessage.user_a == uid, FriendMessage.user_b == uid)


def _out(row: FriendMessage, me: str) -> dict:
    mine = row.sender_id == me
    return {"id": row.id, "mine": mine, "text": row.text, "at": crew._as_utc(row.created_at).isoformat(),
            "client_id": row.client_id if mine else None}


def _unread(db: Session, me: str) -> dict:
    """{sender id: how many of their messages are waiting}."""
    return dict(db.query(FriendMessage.sender_id, func.count(FriendMessage.id)).filter(
        _involving(me), FriendMessage.sender_id != me, FriendMessage.read_at.is_(None))
        .group_by(FriendMessage.sender_id).tuples())


def _friends(db: Session, uid: str) -> dict:
    return crew._visible(db, crew._friend_ids(db, uid) - crew._blocked_ids(db, uid))


# ---------------------------------------------------------------------------
# reading
# ---------------------------------------------------------------------------

@router.get("")
def inbox(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Every friend, with the last thing said. Chats first, newest on top."""
    profile = db.get(SocialProfile, user.id)
    if crew.state(db, user, profile) != "ok":
        return {"needs": "friends"}
    needs = _missing(db, {user.id: (user, profile)})[user.id]
    if needs:
        return {"needs": needs, "check": parent_check.status_for(db, user.id, "messages")}

    friends = _friends(db, user.id)
    missing = _missing(db, friends)
    unread = _unread(db, user.id)
    newest = (db.query(FriendMessage.user_a, FriendMessage.user_b, func.max(FriendMessage.created_at).label("at"))
              .filter(_involving(user.id)).group_by(FriendMessage.user_a, FriendMessage.user_b).subquery())
    last = {}
    for row in db.query(FriendMessage).join(newest, and_(
            FriendMessage.user_a == newest.c.user_a, FriendMessage.user_b == newest.c.user_b,
            FriendMessage.created_at == newest.c.at)):
        last[row.user_b if row.user_a == user.id else row.user_a] = _out(row, user.id)

    chats = []
    for uid, (friend, friend_profile) in friends.items():
        person = crew._person(friend, friend_profile, {})
        chats.append({**{k: person[k] for k in ("username", "name", "avatar", "live")},
                      "open": missing[uid] is None, "unread": unread.get(uid, 0), "last": last.get(uid)})
    chats.sort(key=lambda c: (c["name"] or "").lower())
    chats.sort(key=lambda c: c["last"]["at"] if c["last"] else "", reverse=True)
    return {"needs": None, "chats": chats}


@router.get("/unread")
def unread_counts(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """For the badges. Asked once a minute, so almost always a single query."""
    waiting = _unread(db, user.id)
    if waiting:
        profile = db.get(SocialProfile, user.id)
        allowed = (crew.state(db, user, profile) == "ok"
                   and _missing(db, {user.id: (user, profile)})[user.id] is None)
        friends = _friends(db, user.id) if allowed else {}
        waiting = {friends[uid][0].username: n for uid, n in waiting.items() if uid in friends}
    return {"unread": sum(waiting.values()), "by": waiting}


@router.get("/with/{username}")
def conversation(username: str, limit: int = Query(PAGE, ge=1, le=MAX_PAGE),
                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The newest `limit` messages, oldest first. The whole page every time,
    not only what is new, so a deleted message disappears for the other side."""
    chat = _Chat(db, user, username)
    rows = (db.query(FriendMessage).filter(_between(chat.pair))
            .order_by(FriendMessage.created_at.desc(), FriendMessage.id.desc()).limit(limit + 1).all())
    return {"open": chat.open, "more": len(rows) > limit,
            "unread": sum(1 for r in rows if r.sender_id != user.id and r.read_at is None),
            "messages": [_out(r, user.id) for r in reversed(rows[:limit])]}


@router.post("/with/{username}/read")
def mark_read(username: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    chat = _Chat(db, user, username)
    db.query(FriendMessage).filter(_between(chat.pair), FriendMessage.sender_id == chat.friend.id,
                                   FriendMessage.read_at.is_(None)) \
        .update({FriendMessage.read_at: crew._now()}, synchronize_session=False)
    db.commit()
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# writing
# ---------------------------------------------------------------------------

def _sent_before(db: Session, sender: str, client_id: str):
    return db.query(FriendMessage).filter(FriendMessage.sender_id == sender,
                                          FriendMessage.client_id == client_id).first()


def _writable(db: Session, user: User, username: str) -> _Chat:
    chat = _Chat(db, user, username)
    if not chat.open:
        # Not why: the reason would say how old they are.
        raise HTTPException(409, "They haven't turned messages on yet.")
    return chat


@router.post("/with/{username}")
def send(username: str, body: SendIn, request: Request, background: BackgroundTasks,
         user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """{"status": "sent", "message": …} or {"status": "held", "reason": …}."""
    rate_limit.enforce(request, "messages-send", max_calls=60, window_seconds=600,
                       message="That's a lot of messages at once. Please wait a moment.", user=user)
    before = _sent_before(db, user.id, body.client_id)
    if before is not None:
        return {"status": "sent", "message": _out(before, user.id)}

    chat = _writable(db, user, username)
    earlier = [{"from": "A" if m["from"] == user.id else "B", "text": m["text"]}
               for m in crew.messages_between(db, user.id, chat.friend.id, CONTEXT)]
    try:
        category = message_check.judge(db, body.text, earlier)
    except message_check.Unavailable:
        raise HTTPException(503, "The message could not be checked, so it was not sent. Please try again.")

    # The check takes a moment. A block, an unfriending or a parent's change
    # of mind in the meantime counts, so everything is asked again.
    chat = _writable(db, user, username)
    verdict = message_check.decide(category, *chat.ages)
    if verdict.held:
        if verdict.flagged:
            _flag(db, background, chat, category, held=body.text)
        return {"status": "held", "reason": category}

    again = category == "bullying" and _bullied_lately(db, chat)
    if category == "bullying":
        db.add(MessageFlag(user_a=chat.pair[0], user_b=chat.pair[1], about_id=user.id, reason=STRIKE, excerpt="[]"))
    row = FriendMessage(user_a=chat.pair[0], user_b=chat.pair[1], sender_id=user.id, client_id=body.client_id,
                        text=body.text, created_at=crew._now())
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        # The same message arrived twice at once and the other one was first.
        db.rollback()
        row = _sent_before(db, user.id, body.client_id)
        if row is None:
            raise HTTPException(503, "The message was not sent. Please try again.")
        return {"status": "sent", "message": _out(row, user.id)}

    if verdict.flagged or again:
        _flag(db, background, chat, category)
    elif message_check.wide_gap(*chat.ages) and not _flagged_within(db, chat.pair, "age_gap", AGE_GAP_EVERY):
        _flag(db, background, chat, "age_gap")
    return {"status": "sent", "message": _out(row, user.id), "help": category == "distress"}


# ---------------------------------------------------------------------------
# deleting: from the server, so for both
# ---------------------------------------------------------------------------

def _limit_deletes(request: Request, user: User) -> None:
    rate_limit.enforce(request, "messages-delete", max_calls=120, window_seconds=3600,
                       message="Too many changes at once. Please wait a moment.", user=user)


@router.delete("")
def delete_all(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Works whatever the state of Friends: getting rid of your messages does
    not depend on a parent's switch or on still being friends."""
    _limit_deletes(request, user)
    db.query(FriendMessage).filter(_involving(user.id)).delete(synchronize_session=False)
    db.commit()
    return {"status": "ok"}


@router.delete("/with/{username}")
def delete_chat(username: str, request: Request, user: User = Depends(get_current_user),
                db: Session = Depends(get_db)):
    """The same answer whatever the name, as for a block."""
    _limit_deletes(request, user)
    name = username.strip().lstrip("@").lower()
    other = db.query(User.id).filter(func.lower(User.username) == name).first()
    if other is not None:
        db.query(FriendMessage).filter(_between(crew._pair(user.id, other[0]))).delete(synchronize_session=False)
        db.commit()
    return {"status": "ok"}


@router.delete("/{message_id}")
def delete_message(message_id: str, request: Request, user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    """One of your own. The same answer if it is already gone."""
    _limit_deletes(request, user)
    db.query(FriendMessage).filter(FriendMessage.id == message_id, FriendMessage.sender_id == user.id) \
        .delete(synchronize_session=False)
    db.commit()
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# flags: the chats the developer is shown
# ---------------------------------------------------------------------------

WHY = {
    "age_gap": "one of them is under 16 and the other is 3 or more years older or younger",
    "harmful": "a message with sexual content, a threat or hate was held back",
    "personal": "personal details between people far apart in age were held back",
    "risky": "a meeting, another app, photos, gifts or a secret came up between people far apart in age",
    "bullying": "bullying more than once",
    "distress": "someone may be in danger. They were shown the child helpline, 116 111",
}


def _bullied_lately(db: Session, chat: _Chat) -> bool:
    """Counted on notes of their own, not on the messages: those can be deleted,
    and insulting someone, deleting it and starting again must still count."""
    return db.query(MessageFlag.id).filter(
        MessageFlag.user_a == chat.pair[0], MessageFlag.user_b == chat.pair[1],
        MessageFlag.about_id == chat.me.id, MessageFlag.reason == STRIKE,
        MessageFlag.created_at >= crew._now() - BULLYING_COUNTS_FOR).first() is not None


def _flagged_within(db: Session, pair: tuple, reason: str, span: timedelta) -> bool:
    return db.query(MessageFlag.id).filter(
        MessageFlag.user_a == pair[0], MessageFlag.user_b == pair[1], MessageFlag.reason == reason,
        MessageFlag.created_at >= crew._now() - span).first() is not None


def _flag(db: Session, background: BackgroundTasks, chat: _Chat, reason: str, held: str = None) -> None:
    """Copy the end of the chat, so deleting it does not delete the evidence,
    and email the copy: there is no page to look at flags on yet."""
    names = {u.id: f"@{u.username}" for u in (chat.me, chat.friend)}
    excerpt = [{"by": names[m["from"]], "text": m["text"], "at": m["at"]}
               for m in crew.messages_between(db, chat.me.id, chat.friend.id, EXCERPT)]
    if held is not None:
        excerpt.append({"by": names[chat.me.id], "text": held, "at": crew._now().isoformat(), "held": True})
    emailed = _flagged_within(db, chat.pair, reason, EMAIL_EVERY)
    flag = MessageFlag(user_a=chat.pair[0], user_b=chat.pair[1], about_id=chat.me.id, reason=reason,
                       excerpt=json.dumps(excerpt, ensure_ascii=False))
    db.add(flag)
    db.commit()
    if not emailed:
        age, friend_age = chat.ages
        background.add_task(support._notify, flag.id, "Climby: a chat to look at", [
            f"Why: {WHY[reason]}.",
            f"Written by: {names[chat.me.id]}, age {age}, account {chat.me.id}",
            f"To: {names[chat.friend.id]}, age {friend_age}, account {chat.friend.id}",
            "",
            *(f"{m['at'][:16].replace('T', ' ')}  {m['by']}{' (NOT DELIVERED)' if m.get('held') else ''}: {m['text']}"
              for m in excerpt),
        ])
