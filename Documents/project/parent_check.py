# parent_check.py — a parent allows Friends, or the whole account, by email
# (PRI-01 decision 1; PRI-03 uses the same check with purpose "account", and
# messages between friends with purpose "messages").
#
# Friends needs a parent's yes below 14. That yes used to need a parent account
# with a phone verified by SMS, and SMS is not set up in production, so for
# every child under 14 Friends could never open. The owner chose instead:
#
#   1. The child types a parent's email address in Friends.
#   2. The parent gets a link. The child's screen shows a 4-digit code.
#   3. The parent opens the link and types the code shown on the child's screen.
#
# That proves an inbox the child named and that the two were together. It does
# not prove the reader is an adult: a child with a second inbox can pass. The
# owner accepted that for now and will revisit an age or ID check service once
# there are real users.
#
# The parent needs no account. The pages here are plain HTML forms served by
# this server, with no script. GET never changes anything, because mail
# scanners open links before people do; only the form's POST does.
import hashlib
import html
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import parse_qs

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session
from starlette.responses import HTMLResponse

import ages
import crew
import email_service
import rate_limit
from auth import get_current_user
from db import get_db
from models import ParentCheck, SocialProfile, User

router = APIRouter(prefix="/parent-check", tags=["parent-check"])

LINK_TTL = timedelta(hours=48)     # the parent may read the email that evening
MAX_TRIES = 5                      # wrong codes on one link, then the link dies
PER_DAY = 5                        # links one child may send in a day
FORGET_UNUSED = timedelta(days=7)  # unconfirmed links are deleted after this


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _sweep(db: Session) -> None:
    """Unconfirmed links hold a parent's address and nothing else worth keeping."""
    db.query(ParentCheck).filter(ParentCheck.confirmed_at.is_(None),
                                 ParentCheck.created_at < _now() - FORGET_UNUSED).delete(synchronize_session=False)


SWITCHED_OFF = ("A parent switched this off. Only the same parent can allow it again, "
                "so use their email address.")
PURPOSES = ("friends", "account", "messages")


def _purpose(value: str) -> str:
    if value not in PURPOSES:
        raise HTTPException(422, "Unknown purpose.")
    return value


def is_allowed(db: Session, student_id: str, purpose: str = "friends") -> bool:
    return ages.parent_said_yes(db, student_id, purpose)


def who_said_no(db: Session, student_id: str, purpose: str) -> Optional[str]:
    """The address of the parent who last switched this off, or None. Until it
    is allowed again, only that parent may say yes."""
    row = (db.query(ParentCheck.parent_email)
           .filter(ParentCheck.student_id == student_id, ParentCheck.purpose == purpose,
                   ParentCheck.withdrawn_at.isnot(None))
           .order_by(ParentCheck.withdrawn_at.desc()).first())
    return row[0].strip().lower() if row else None


def retire_links(db: Session, student_id: str, purpose: str) -> None:
    """Links that were sent and not answered stop working. The caller commits."""
    db.query(ParentCheck).filter(ParentCheck.student_id == student_id, ParentCheck.purpose == purpose,
                                 ParentCheck.confirmed_at.is_(None)) \
        .update({ParentCheck.expires_at: _now()}, synchronize_session=False)


def switched_off_in_app(db: Session, student_id: str, purpose: str, parent_email: Optional[str]) -> None:
    """A linked parent used the switch in Family: every emailed yes ends. If they
    are the confirmed parent, the newest no is theirs. The caller commits."""
    now = _now()
    db.query(ParentCheck).filter(
        ParentCheck.student_id == student_id, ParentCheck.purpose == purpose,
        ParentCheck.confirmed_at.isnot(None), ParentCheck.withdrawn_at.is_(None)) \
        .update({ParentCheck.withdrawn_at: now}, synchronize_session=False)
    retire_links(db, student_id, purpose)
    if parent_email:
        db.add(ParentCheck(student_id=student_id, purpose=purpose, parent_email=parent_email.strip().lower(),
                           link_hash=_hash(secrets.token_urlsafe(32)), code="", expires_at=now,
                           confirmed_at=now, withdrawn_at=now + timedelta(microseconds=1)))


def _pending(db: Session, student_id: str, purpose: str) -> Optional[ParentCheck]:
    row = (db.query(ParentCheck)
           .filter(ParentCheck.student_id == student_id, ParentCheck.purpose == purpose,
                   ParentCheck.confirmed_at.is_(None))
           .order_by(ParentCheck.created_at.desc()).first())
    if row is None or _aware(row.expires_at) <= _now() or row.attempts >= MAX_TRIES:
        return None
    return row


def status_for(db: Session, student_id: str, purpose: str = "friends") -> dict:
    """What the child's screen shows: nothing sent yet, the code to show, or done."""
    if is_allowed(db, student_id, purpose):
        return {"status": "allowed"}
    row = _pending(db, student_id, purpose)
    if row is None:
        out = {"status": "none"}
        if purpose != "account":
            # The parent who already allowed something else, so the child is not
            # asked for the same address twice. The child typed it; it is theirs
            # to see.
            known = (db.query(ParentCheck.parent_email)
                     .filter(ParentCheck.student_id == student_id, ParentCheck.purpose != purpose,
                             ParentCheck.confirmed_at.isnot(None), ParentCheck.withdrawn_at.is_(None))
                     .order_by(ParentCheck.confirmed_at.desc()).first())
            if known:
                out["known_email"] = known[0]
        return out
    return {"status": "pending", "code": row.code, "email": email_service._mask(row.parent_email),
            "expires_at": _aware(row.expires_at).isoformat()}


def _child_needing_a_parent(db: Session, user: User, purpose: str) -> None:
    if (user.role or "student") != "student":
        raise HTTPException(403, {"needs": "role"})
    if purpose == "account":
        age = ages.account_age(user)
        if age is None:
            raise HTTPException(403, {"needs": "birth"})
        if age >= ages.CONSENT_UNDER:
            raise HTTPException(409, "Climby does not need a parent's yes at your age.")
        return
    profile = db.get(SocialProfile, user.id)
    if profile is None or not user.username:
        raise HTTPException(403, {"needs": "setup"})
    if crew.age_of(profile) >= crew.PARENT_APPROVAL_UNDER:
        raise HTTPException(409, "You do not need a parent's yes for this at your age.")


# ---------------------------------------------------------------------------
# the child's side, in the app
# ---------------------------------------------------------------------------

class AskIn(BaseModel):
    email: EmailStr
    lang: Optional[str] = Field(default=None, max_length=5)


@router.get("")
def my_check(purpose: str = "friends", user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return status_for(db, user.id, _purpose(purpose))


@router.post("", status_code=201)
def ask_a_parent(body: AskIn, request: Request, background: BackgroundTasks, purpose: str = "friends",
                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rate_limit.enforce(request, "parent-check-ask", max_calls=10, window_seconds=3600,
                       message="Too many tries. Please wait a moment.", user=user)
    purpose = _purpose(purpose)
    _child_needing_a_parent(db, user, purpose)
    _sweep(db)
    if is_allowed(db, user.id, purpose):
        return {"status": "allowed"}
    email = str(body.email).strip().lower()
    if email == (user.email or "").strip().lower():
        raise HTTPException(400, "Use your parent's email address, not your own.")
    said_no = who_said_no(db, user.id, purpose)
    if said_no and email != said_no:
        raise HTTPException(400, SWITCHED_OFF)
    # Counted in the database, so a restart or a second worker does not reset it.
    sent_today = db.query(ParentCheck.id).filter(
        ParentCheck.student_id == user.id, ParentCheck.purpose == purpose,
        ParentCheck.created_at >= _now() - timedelta(days=1)).count()
    if sent_today >= PER_DAY:
        raise HTTPException(429, "That is enough emails for today. Try again tomorrow.")

    # One live link at a time: a new one (a typo fixed, say) retires the last.
    retire_links(db, user.id, purpose)
    token = secrets.token_urlsafe(32)
    lang = body.lang if body.lang in ("bg", "en") else "en"
    row = ParentCheck(student_id=user.id, purpose=purpose, parent_email=email, lang=lang, link_hash=_hash(token),
                      code=f"{secrets.randbelow(10000):04d}", expires_at=_now() + LINK_TTL)
    db.add(row)
    db.commit()

    link = f"{str(request.base_url).rstrip('/')}/parent-check/{token}"
    background.add_task(email_service.send_parent_check_email, email, lang, user.display_name, link, purpose)
    return status_for(db, user.id, purpose)


@router.delete("")
def cancel(purpose: str = "friends", user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The address was wrong: retire the link so the parent's page says so."""
    purpose = _purpose(purpose)
    retire_links(db, user.id, purpose)
    db.commit()
    return status_for(db, user.id, purpose)


# ---------------------------------------------------------------------------
# the parent's side: two plain pages, no account, no script
# ---------------------------------------------------------------------------

_HEADERS = {
    "Content-Security-Policy": ("default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
                                "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"),
    # The secret is in the address; it must not travel on in a Referer.
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Cache-Control": "no-store",
}

TEXT = {
    "bg": {
        "title": "{name} иска да ползва Приятели в Climby",
        "what": "Climby е приложение за учене. В Приятели учениците се намират по име или потребителско име и стават "
                "приятели само когато и двамата кажат „да“. Приятелите виждат името, класа и дали другият учи "
                "в момента, а точките и снимката само ако детето ги сподели. Съобщенията между приятели остават "
                "изключени, докато не ги разрешите отделно. Задачите и въпросите към ClimbAI не се показват на никого.",
        "safety": "При покана от непознат детето вижда предупреждения, а всеки може да бъде блокиран "
                  "или докладван с едно докосване.",
        "how": "Седнете до {name} и въведете 4‑цифрения код, който се вижда на екрана.",
        "label": "Код от екрана на {name}",
        "allow": "Разреши Приятели",
        "ignore": "Ако не искате да разрешите, просто затворете тази страница. Нищо няма да се промени.",
        "wrong": "Кодът не съвпада. Остават {n} опита.",
        "dead": "Тази връзка вече не работи. {name} може да изпрати нова от Приятели.",
        "done_title": "Готово. Приятели е отворено за {name}.",
        "done": "Изпратихме ви имейл с връзка, от която можете да го изключите по всяко време.",
        "off_title": "Да изключа ли Приятели за {name}?",
        "off_what": "Приятели се затваря веднага и остава затворено, докато не го разрешите отново.",
        "off_btn": "Изключи Приятели",
        "off_done": "Приятели е изключено за {name}.",
        "off_dead": "Тази връзка не е валидна или Приятели вече е изключено.",
        "foot": "Climby, приложението за учене.",
    },
    "en": {
        "title": "{name} asks to use Friends in Climby",
        "what": "Climby is a study app. In Friends, students find each other by name or username and become friends "
                "only when both say yes. Friends see each other's name, grade and whether they are studying "
                "right now, and points and photo only if the child shares them. Messages between friends stay off "
                "until you allow them separately. Tasks and questions to ClimbAI are never shown to anyone.",
        "safety": "A request from someone unknown comes with warnings, and anyone can be blocked or reported "
                  "with one tap.",
        "how": "Sit with {name} and type the 4‑digit code on their screen.",
        "label": "Code on {name}'s screen",
        "allow": "Allow Friends",
        "ignore": "If you do not want to allow it, just close this page. Nothing changes.",
        "wrong": "That code does not match. {n} tries left.",
        "dead": "This link no longer works. {name} can send a new one from Friends.",
        "done_title": "Done. Friends is open for {name}.",
        "done": "We have emailed you a link you can use to switch it off at any time.",
        "off_title": "Switch off Friends for {name}?",
        "off_what": "Friends closes at once and stays closed until you allow it again.",
        "off_btn": "Switch off Friends",
        "off_done": "Friends is switched off for {name}.",
        "off_dead": "This link is not valid, or Friends is already switched off.",
        "foot": "Climby, the study app.",
    },
}


# The same pages for the whole account (PRI-03): what is asked is different,
# so the words are. Anything not listed here is shared with Friends.
ACCOUNT_TEXT = {
    "bg": {
        "title": "{name} иска да ползва Climby",
        "what": "Climby е приложение за учене. Ученикът снима домашното си или задава въпрос, а ClimbAI, "
                "асистент с изкуствен интелект, обяснява стъпка по стъпка, без да издава отговора. За да отговори, "
                "Climby изпраща въпроса и снимката на страницата на Anthropic, компанията, която управлява модела. "
                "Въпросите и отговорите се пазят в историята на детето. Под 14 години за това е нужно "
                "разрешение от родител.",
        "safety": "Приятели, където учениците виждат кой колко учи, остава затворено, докато не го разрешите отделно. "
                  "Снимките не се пазят.",
        "allow": "Разреши Climby",
        "dead": "Тази връзка вече не работи. {name} може да изпрати нова от Climby.",
        "done_title": "Готово. Climby е отворено за {name}.",
        "done": "Изпратихме ви имейл с връзка, от която можете да оттеглите разрешението по всяко време.",
        "off_title": "Да оттегля ли разрешението за {name}?",
        "off_what": "Climby се затваря за {name} веднага и остава затворено, докато не го разрешите отново. "
                    "Акаунтът и всичко в него може да се изтрие от Настройки или с писмо до адреса "
                    "в политиката за поверителност.",
        "off_btn": "Оттегли разрешението",
        "off_done": "Разрешението е оттеглено. Climby е затворено за {name}.",
        "off_dead": "Тази връзка не е валидна или разрешението вече е оттеглено.",
    },
    "en": {
        "title": "{name} asks to use Climby",
        "what": "Climby is a study app. A student photographs their homework or asks a question, and ClimbAI, an AI "
                "tutor, explains it step by step without giving the answer away. To answer, Climby sends the "
                "question and the photographed page to Anthropic, the company that runs the model. Questions and "
                "answers are kept in the child's history. Under 14, a parent has to allow this.",
        "safety": "Friends, where students see how much each other study, stays closed until you allow it "
                  "separately. Photos are not kept.",
        "allow": "Allow Climby",
        "dead": "This link no longer works. {name} can send a new one from Climby.",
        "done_title": "Done. Climby is open for {name}.",
        "done": "We have emailed you a link you can use to withdraw permission at any time.",
        "off_title": "Withdraw permission for {name}?",
        "off_what": "Climby closes for {name} at once and stays closed until you allow it again. The account and "
                    "everything in it can be deleted from Settings, or by writing to the address in the "
                    "privacy policy.",
        "off_btn": "Withdraw permission",
        "off_done": "Permission withdrawn. Climby is closed for {name}.",
        "off_dead": "This link is not valid, or permission is already withdrawn.",
    },
}


# And for messages between friends (messages.py).
MESSAGES_TEXT = {
    "bg": {
        "title": "{name} иска да си пише с приятели в Climby",
        "what": "Climby е приложение за учене. Със съобщенията детето си пише само с приятели, които и двамата са "
                "приели. Няма групи и няма снимки. Преди да бъде доставено, всяко съобщение се проверява от "
                "изкуствен интелект: Climby изпраща него и няколко предишни, без имена, на Anthropic, компанията, "
                "която управлява модела. Заплахи и сексуално съдържание не се доставят. Телефони и адреси също "
                "не се доставят, ако някой от двамата е под 16.",
        "safety": "Вие не виждате съобщенията. Ако чат изглежда опасен или някой го докладва, екипът на Climby получава "
                  "копие и го преглежда. Детето може да изтрие съобщенията си по всяко време.",
        "allow": "Разреши съобщенията",
        "done_title": "Готово. {name} може да си пише с приятели.",
        "off_title": "Да изключа ли съобщенията за {name}?",
        "off_what": "Съобщенията спират веднага и остават изключени, докато не ги разрешите отново. "
                    "Останалото в Приятели продължава да работи.",
        "off_btn": "Изключи съобщенията",
        "off_done": "Съобщенията са изключени за {name}.",
        "off_dead": "Тази връзка не е валидна или съобщенията вече са изключени.",
    },
    "en": {
        "title": "{name} asks to message friends in Climby",
        "what": "Climby is a study app. With messages, your child can write only to friends both of them accepted. "
                "There are no groups and no photos. An AI checks every message before it is delivered: Climby sends "
                "it and a few earlier ones, without names, to Anthropic, the company that runs the model. Threats "
                "and sexual content are not delivered. Phone numbers and addresses are not delivered either if one "
                "of the two is under 16.",
        "safety": "You do not see the messages. If a chat looks dangerous or someone reports it, the Climby team gets a "
                  "copy and looks at it. Your child can delete their messages at any time.",
        "allow": "Allow messages",
        "done_title": "Done. {name} can message friends.",
        "off_title": "Switch off messages for {name}?",
        "off_what": "Messages stop at once and stay off until you allow them again. The rest of Friends keeps working.",
        "off_btn": "Switch off messages",
        "off_done": "Messages are switched off for {name}.",
        "off_dead": "This link is not valid, or messages are already switched off.",
    },
}

OWN_WORDS = {"account": ACCOUNT_TEXT, "messages": MESSAGES_TEXT}      # Friends is what they differ from


def _t(lang: str, key: str, purpose: str = "friends", **kw) -> str:
    """A sentence with the values escaped: the child's name is typed by a child."""
    words = TEXT.get(lang, TEXT["en"])
    if purpose in OWN_WORDS:
        words = {**words, **OWN_WORDS[purpose].get(lang, OWN_WORDS[purpose]["en"])}
    return words[key].format(**{k: html.escape(str(v)) for k, v in kw.items()})


def _page(lang: str, title: str, body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(f"""<!doctype html>
<html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Climby</title>
<style>
  :root {{ color-scheme: light; }}
  body {{ margin: 0; background: #f4f4f6; color: #16161a; font: 16px/1.6 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif; }}
  main {{ max-width: 460px; margin: 32px auto; padding: 30px; background: #fff; border: 1px solid #e4e4e7; border-radius: 16px; }}
  .brand {{ margin: 0 0 20px; font-size: 12px; font-weight: 600; letter-spacing: .16em; text-transform: uppercase; color: #5c5c66; }}
  h1 {{ margin: 0 0 12px; font-size: 22px; line-height: 1.3; }}
  p {{ margin: 0 0 12px; color: #3f3f46; }}
  .note {{ color: #5c5c66; font-size: 14px; }}
  form {{ margin: 22px 0 16px; }}
  label {{ display: block; margin-bottom: 8px; font-weight: 650; }}
  input {{ box-sizing: border-box; width: 100%; height: 56px; padding: 0 16px; border: 2px solid #d4d4d8; border-radius: 12px;
          font: 700 28px/1 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; letter-spacing: .4em; text-align: center; }}
  input:focus {{ outline: none; border-color: #7c3aed; box-shadow: 0 0 0 3px rgba(124, 58, 237, .2); }}
  input[aria-invalid="true"] {{ border-color: #b91c1c; }}
  button {{ width: 100%; height: 52px; margin-top: 14px; border: 0; border-radius: 12px; background: #16161a; color: #fff;
           font-family: inherit; font-size: 16px; font-weight: 700; cursor: pointer; }}
  button:hover {{ background: #2e2e36; }}
  button:focus-visible {{ outline: 3px solid #7c3aed; outline-offset: 2px; }}
  .error {{ margin: 10px 0 0; color: #b91c1c; font-weight: 650; }}
  footer {{ max-width: 460px; margin: 0 auto 32px; padding: 16px 30px 0; color: #71717a; font-size: 12px; }}
  @media (max-width: 520px) {{ main {{ margin: 0; border-radius: 0; border-width: 0 0 1px; }} }}
</style></head>
<body><main><p class="brand">Climby</p><h1>{title}</h1>{body}</main>
<footer>{_t(lang, "foot")}</footer></body></html>""", status_code=status, headers=_HEADERS)


def _by_link(db: Session, token: str) -> Optional[ParentCheck]:
    if not token or len(token) > 100:
        return None
    return db.query(ParentCheck).filter(ParentCheck.link_hash == _hash(token)).first()


def _child_name(db: Session, row: ParentCheck) -> str:
    child = db.get(User, row.student_id)
    return ((child.display_name if child else "") or "").strip()[:60] or "Your child"


def _p(row: Optional[ParentCheck]) -> str:
    return (row.purpose if row is not None else None) or "friends"


def _form(row: ParentCheck, name: str, error: str = "") -> str:
    lang = row.lang
    invalid = ' aria-invalid="true" aria-describedby="err"' if error else ""
    err = f'<p class="error" id="err" role="alert">{error}</p>' if error else ""
    return (f"<p>{_t(lang, 'what', _p(row))}</p><p>{_t(lang, 'safety', _p(row))}</p><p><strong>{_t(lang, 'how', _p(row), name=name)}</strong></p>"
            f'<form method="post"><label for="code">{_t(lang, "label", _p(row), name=name)}</label>'
            f'<input id="code" name="code" inputmode="numeric" pattern="[0-9]{{4}}" maxlength="4" '
            f'autocomplete="one-time-code" required autofocus{invalid}>{err}'
            f'<button type="submit">{_t(lang, "allow", _p(row))}</button></form>'
            f'<p class="note">{_t(lang, "ignore", _p(row))}</p>')


def _usable(row: Optional[ParentCheck]) -> bool:
    return (row is not None and row.confirmed_at is None and row.attempts < MAX_TRIES
            and _aware(row.expires_at) > _now())


@router.get("/{token}", response_class=HTMLResponse, include_in_schema=False)
def parent_page(token: str, db: Session = Depends(get_db)):
    row = _by_link(db, token)
    if row is not None and row.confirmed_at is not None:
        name = _child_name(db, row)
        return _page(row.lang, _t(row.lang, "done_title", _p(row), name=name), f"<p>{_t(row.lang, 'done', _p(row))}</p>")
    if not _usable(row):
        lang = row.lang if row else "en"
        name = _child_name(db, row) if row else ""
        return _page(lang, "Climby", f"<p>{_t(lang, 'dead', _p(row), name=name or '—')}</p>", status=410)
    name = _child_name(db, row)
    return _page(row.lang, _t(row.lang, "title", _p(row), name=name), _form(row, name))


async def _form_value(request: Request, key: str) -> str:
    raw = (await request.body())[:2000].decode("utf-8", "replace")
    return (parse_qs(raw).get(key) or [""])[0].strip()


@router.post("/{token}", response_class=HTMLResponse, include_in_schema=False)
async def parent_answers(token: str, request: Request, background: BackgroundTasks, db: Session = Depends(get_db)):
    rate_limit.enforce(request, "parent-check-code", max_calls=30, window_seconds=3600,
                       message="Too many tries. Please wait a moment.")
    row = _by_link(db, token)
    if not _usable(row):
        return parent_page(token, db)
    name = _child_name(db, row)
    code = await _form_value(request, "code")
    if not secrets.compare_digest(code.encode(), row.code.encode()):
        row.attempts += 1
        db.commit()
        left = MAX_TRIES - row.attempts
        if left <= 0:
            return _page(row.lang, "Climby", f"<p>{_t(row.lang, 'dead', _p(row), name=name)}</p>", status=410)
        return _page(row.lang, _t(row.lang, "title", _p(row), name=name),
                     _form(row, name, _t(row.lang, "wrong", _p(row), n=left)), status=400)

    withdraw = secrets.token_urlsafe(32)
    row.confirmed_at = _now()
    row.withdraw_hash = _hash(withdraw)
    db.commit()
    off = f"{str(request.base_url).rstrip('/')}/parent-check/off/{withdraw}"
    background.add_task(email_service.send_parent_allowed_email, row.parent_email, row.lang, name, off, _p(row))
    return _page(row.lang, _t(row.lang, "done_title", _p(row), name=name), f"<p>{_t(row.lang, 'done', _p(row))}</p>")


def _by_withdraw(db: Session, token: str) -> Optional[ParentCheck]:
    if not token or len(token) > 100:
        return None
    return db.query(ParentCheck).filter(ParentCheck.withdraw_hash == _hash(token)).first()


@router.get("/off/{token}", response_class=HTMLResponse, include_in_schema=False)
def withdraw_page(token: str, db: Session = Depends(get_db)):
    row = _by_withdraw(db, token)
    if row is None or row.withdrawn_at is not None:
        lang = row.lang if row else "en"
        return _page(lang, "Climby", f"<p>{_t(lang, 'off_dead', _p(row))}</p>", status=410)
    name = _child_name(db, row)
    return _page(row.lang, _t(row.lang, "off_title", _p(row), name=name),
                 f"<p>{_t(row.lang, 'off_what', _p(row), name=name)}</p>"
                 f'<form method="post"><button type="submit">{_t(row.lang, "off_btn", _p(row))}</button></form>')


@router.post("/off/{token}", response_class=HTMLResponse, include_in_schema=False)
def withdraw(token: str, request: Request, db: Session = Depends(get_db)):
    rate_limit.enforce(request, "parent-check-off", max_calls=30, window_seconds=3600,
                       message="Too many tries. Please wait a moment.")
    row = _by_withdraw(db, token)
    if row is None or row.withdrawn_at is not None:
        return withdraw_page(token, db)
    row.withdrawn_at = _now()
    retire_links(db, row.student_id, _p(row))
    # A focus session glowing for friends stops at once, as when a parent
    # switches Friends off from their own account.
    profile = db.get(SocialProfile, row.student_id) if _p(row) == "friends" else None
    if profile is not None:
        profile.live_since = profile.live_until = None
        # the yes given in the app ends as well, or Friends would stay open
        profile.parent_approved_at = profile.parent_approved_by = None
    db.commit()
    return _page(row.lang, _t(row.lang, "off_done", _p(row), name=_child_name(db, row)), "")
