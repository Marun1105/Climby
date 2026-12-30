# auth.py — регистрация, вход, потвърждение на имейл/телефон, забравена парола
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import email_service
import rate_limit
import security
import sms_service
from db import SessionLocal, get_db
from models import CodeAttempt, CodePurpose, LoginThrottle, User, VerificationCode
import hashlib
import re
import secrets

from schemas import RESERVED_USERNAMES
from schemas import (
    AddPhoneRequest,
    AuthResponse,
    ForgotPasswordRequest,
    LoginRequest,
    RegisterRequest,
    RegistrationPhoneVerifyRequest,
    ResendCodeRequest,
    ResetPasswordRequest,
    UserOut,
    VerifyEmailRequest,
    VerifyPhoneRequest,
    RoleRequest,
    SetPasswordRequest,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def normalize_email(value: str) -> str:
    """Един-единствен вид на имейла за целия слой за вход.

    EmailStr на Pydantic смъква само домейна; локалната част остава както е
    написана. Затова "Ivan@Abv.bg" и "ivan@abv.bg" стигаха до базата като два
    различни низа, а Postgres сравнява текст буква по буква — една пощенска
    кутия се сдобиваше с два акаунта и собственикът ѝ оставаше отвън.
    Нормализацията се прави тук, а не в schemas.py, за да е на едно място за
    всички пътища: запис, търсене и проверка за заетост.
    """
    return (value or "").strip().lower()


def _email_matches(value: str):
    """Условие за търсене по имейл, което не зависи от главните букви.

    Заварените редове в Render може да пазят "Ivan@Abv.bg" отпреди
    нормализацията. Търсене само по смъкнатия вид би заключило точно тези
    хора извън профилите им, затова сравняваме смъкнато и от двете страни.
    Таблицата users е малка, а изразен индекс нарочно НЕ правим: SQLAlchemy не
    успява да отрази функционален индекс и рефлексията после гърми.
    """
    return func.lower(User.email) == normalize_email(value)


def normalize_phone(value: Optional[str]) -> Optional[str]:
    """Един български номер — един запис.

    schemas.py вече маха интервалите и скобите, но "0888123456" и
    "+359888123456" остават два различни низа за базата, макар да звънят на
    един и същ телефон. Свеждаме до международния вид; чуждите номера и
    всичко, което не разпознаваме, оставяме както са дошли.
    """
    if value is None:
        return None
    v = "".join(ch for ch in value if not ch.isspace() and ch not in "()-")
    if not v:
        return None
    if v.startswith("00"):
        v = "+" + v[2:]
    if v.startswith("359") and len(v) == 12:
        v = "+" + v
    elif v.startswith("0") and len(v) == 10:
        v = "+359" + v[1:]
    return v


# Five wrong guesses and that CODE stops working; the account is never locked
# (SEC-04). The old lock counted per account, so anyone who knew a child's
# address could send five wrong codes and keep the child's own, correct code
# refused, again and again. Now a stranger can only spoil a code, and the child
# asks for a new one. Guessing stays hopeless because codes are capped too:
# at most MAX_CODES_PER_HOUR per account and purpose, each with five guesses,
# is 25 tries an hour against a million possibilities.
MAX_CODE_ATTEMPTS = 5
MAX_CODES_PER_HOUR = 5


def _attempt_row(db: Session, user: User, purpose: CodePurpose) -> CodeAttempt:
    row = (
        db.query(CodeAttempt)
        .filter(CodeAttempt.user_id == user.id, CodeAttempt.purpose == purpose)
        .first()
    )
    if row is not None:
        return row
    # Дотук стигат само първите грешки. Между четенето и записа няма нищо, а на
    # Render работят няколко процеса — двама души (или един скрипт с две заявки)
    # спокойно стигат едновременно. Уникалността в базата отсича втория; тук
    # губенето на надпреварата не е грешка, а нормален изход: връщаме се и
    # прочитаме реда, който другият вече е записал.
    row = CodeAttempt(user_id=user.id, purpose=purpose, failed_count=0)
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        row = (
            db.query(CodeAttempt)
            .filter(CodeAttempt.user_id == user.id, CodeAttempt.purpose == purpose)
            .first()
        )
        if row is None:
            # Не бива да се случва: отказът значи, че редът съществува. Ако все
            # пак стане, по-добре да гръмне на глас, отколкото да върнем None и
            # броенето да спре тихо — а спряло броене значи няма таван.
            raise
    return row



def _token_version_matches(claims: dict, user: User) -> bool:
    """Токен без "tv" НЕ се приема.

    Токените, издадени преди тази промяна, нямат такова поле. Признаването им би
    означавало, че цял месец напред смяната на паролата пак не прекратява нищо —
    тоест поправката щеше да важи чак от октомври нататък, при това точно за
    открадналия токен, а не за собственика. Затова ги отказваме: цената е един
    вход наново за всички, а екранът за вход е на един клик. При незададен
    JWT_SECRET сесиите и без това не преживяват рестарт, така че за повечето
    хора това не е и промяна.
    """
    tv = claims.get("tv")
    if tv is None:
        return False
    return int(tv) == int(user.token_version or 0)


def _phone_taken(db: Session, phone: str, except_user_id: Optional[str] = None) -> bool:
    """Дали номерът вече е ПОТВЪРДЕН от някой друг."""
    q = db.query(User).filter(User.phone == phone, User.is_phone_verified.is_(True))
    if except_user_id:
        q = q.filter(User.id != except_user_id)
    return q.first() is not None


def _send_registration_phone_code(user: User, db: Session) -> bool:
    """Issue an SMS code only after the registration email has been verified."""
    code = _issue_code(db, user, CodePurpose.verify_phone)
    if code is None:
        return False
    try:
        sms_service.send_verification_sms(user.phone, code)
    except RuntimeError:
        return False
    return True


def _codes_issued_last_hour(db: Session, user: User, purpose: CodePurpose) -> int:
    since = datetime.now(timezone.utc) - timedelta(hours=1)
    recent = (
        db.query(VerificationCode.created_at)
        .filter(VerificationCode.user_id == user.id, VerificationCode.purpose == purpose)
        .order_by(VerificationCode.created_at.desc())
        .limit(MAX_CODES_PER_HOUR)
        .all()
    )
    # SQLite gives naive datetimes back, although they were written in UTC.
    return sum(1 for (at,) in recent if at and (at if at.tzinfo else at.replace(tzinfo=timezone.utc)) > since)


def _issue_code(db: Session, user: User, purpose: CodePurpose) -> Optional[str]:
    """A fresh code, or None when this account already had MAX_CODES_PER_HOUR
    for this purpose in the last hour. Callers that answer strangers say the
    same thing either way and simply send nothing."""
    if _codes_issued_last_hour(db, user, purpose) >= MAX_CODES_PER_HOUR:
        return None
    # Старите неизползвани кодове се обезсилват. Иначе всеки нов код добавяше още
    # една валидна възможност за отгатване, а нападател с достатъчно поискани
    # кодове получаваше стотици опита в един и същи петнадесетминутен прозорец.
    # Страничната полза е, че всеки грешен опит вече струва едно bcrypt сравнение,
    # а не по едно за всеки натрупан код.
    (
        db.query(VerificationCode)
        .filter(
            VerificationCode.user_id == user.id,
            VerificationCode.purpose == purpose,
            VerificationCode.used.is_(False),
        )
        .update({VerificationCode.used: True}, synchronize_session=False)
    )
    code = security.generate_code()
    db.add(VerificationCode(
        user_id=user.id,
        purpose=purpose,
        code_hash=security.hash_code(code),
        expires_at=security.code_expiry(),
    ))
    db.commit()
    return code


def _send_code_later(user_id: str, purpose: CodePurpose, send, to: str) -> None:
    """Issue a code and send it, after the reply has gone out. Hashing a code is
    slow on purpose: done before the reply, and only for an address that has an
    account, it told anyone with a stopwatch which addresses do."""
    with SessionLocal() as db:
        user = db.get(User, user_id)
        code = _issue_code(db, user, purpose) if user is not None else None
    if code:
        send(to, code)


def _consume_code(db: Session, user: User, purpose: CodePurpose, code: str,
                  reveal_lock: bool = False) -> bool:
    """True if `code` is this account's live code for `purpose`, which is then used.

    A wrong guess counts against the live code, not the account (SEC-04): after
    MAX_CODE_ATTEMPTS it is dead, and the owner asks for a new one. A dead or
    missing code costs one bcrypt comparison like any other answer, so neither
    the time nor the reply tells a stranger whether the address has an account.

    reveal_lock=True only where we already know WHO is asking (a signed-in
    phone check): there a code used up by wrong guesses says so plainly.
    """
    now = datetime.now(timezone.utc)
    live = []
    for c in (
        db.query(VerificationCode)
        .filter(
            VerificationCode.user_id == user.id,
            VerificationCode.purpose == purpose,
            VerificationCode.used.is_(False),
        )
        .order_by(VerificationCode.created_at.desc())
        .all()
    ):
        # SQLite не пази часова зона — expires_at се връща naive, макар да е записан в UTC
        expires_at = c.expires_at if c.expires_at.tzinfo else c.expires_at.replace(tzinfo=timezone.utc)
        if expires_at >= now:
            live.append(c)
    if not live:
        security.verify_code(code, security.DUMMY_PASSWORD_HASH)
        return False
    for c in live:
        if security.verify_code(code, c.code_hash):
            c.used = True
            db.commit()
            return True
    spent = False
    for c in live:
        c.failed_attempts = (c.failed_attempts or 0) + 1
        if c.failed_attempts >= MAX_CODE_ATTEMPTS:
            c.used = True                      # this code is spoilt; a new one is a tap away
            spent = True
    db.commit()
    if spent and reveal_lock:
        raise HTTPException(400, "That code has had too many wrong tries and no longer works. "
                                 "Ask for a new one.")
    return False


def get_current_user(
    authorization: str = Header(default=""),
    db: Session = Depends(get_db),
) -> User:
    prefix = "Bearer "
    if not authorization.startswith(prefix):
        raise HTTPException(401, "You are not signed in. Please sign in to continue.")
    claims = security.decode_token_claims(authorization[len(prefix):])
    if not claims or not claims.get("sub"):
        raise HTTPException(401, "Your session has expired. Please sign in again.")
    user = db.get(User, claims["sub"])
    if not user or not _token_version_matches(claims, user):
        raise HTTPException(401, "Your session has expired. Please sign in again.")
    return user


def get_current_user_optional(
    authorization: str = Header(default=""),
    db: Session = Depends(get_db),
) -> Optional[User]:
    # За ендпойнти, достъпни и за гости (напр. /ask), но които пазят история само
    # ако клиентът все пак е влязъл — не хвърля грешка, просто връща None.
    prefix = "Bearer "
    if not authorization.startswith(prefix):
        return None
    claims = security.decode_token_claims(authorization[len(prefix):])
    if not claims or not claims.get("sub"):
        return None
    user = db.get(User, claims["sub"])
    if user and not _token_version_matches(claims, user):
        return None
    return user


TERMS_NEEDED = "Please agree to the Terms and the Privacy policy to continue."
ROLE_LOCKED = ("Your account type is already set. If it is wrong, write to us from Settings › Help & contact "
               "and we will change it.")


# Is this username free? Asked by the sign-up form a moment after the person
# stops typing, so "taken" is said next to the field instead of after pressing
# the button. It tells nobody anything they could not learn already: Friends
# finds people by username. Limited per address all the same.
USERNAME_SHAPE = re.compile(r"^[a-zA-Z0-9_.]{3,20}$")


def _username_taken(db: Session, name: str) -> bool:
    return db.query(User.id).filter(func.lower(User.username) == name.lower()).first() is not None


def _username_ideas(db: Session, base: str, want: int = 3) -> list:
    """A few free names close to the one asked for."""
    base = re.sub(r"[^a-z0-9_.]", "", base.lower())[:16].strip("._") or "student"
    if len(base) < 3:
        base = (base + "student")[:16]
    ideas, tries = [], 0
    while len(ideas) < want and tries < 12:
        tries += 1
        candidate = f"{base}{secrets.randbelow(900) + 100}" if tries > 1 or _username_taken(db, base) else base
        if (candidate not in ideas and candidate not in RESERVED_USERNAMES
                and USERNAME_SHAPE.match(candidate) and not _username_taken(db, candidate)):
            ideas.append(candidate)
    return ideas


@router.get("/username-check")
def username_check(request: Request, username: str = "", db: Session = Depends(get_db)):
    rate_limit.enforce(request, "username-check", max_calls=120, window_seconds=600,
                       message="Too many checks. Please wait a moment.")
    name = (username or "").strip()[:40]
    if not USERNAME_SHAPE.match(name):
        return {"ok": False, "reason": "invalid", "suggestions": _username_ideas(db, name) if name else []}
    if name.lower() in RESERVED_USERNAMES or _username_taken(db, name):
        return {"ok": False, "reason": "taken", "suggestions": _username_ideas(db, name)}
    return {"ok": True, "reason": None, "suggestions": []}


# Before sign-in the only thing to count by is the address, and a school is one
# address: these are sized for a class that signs up in the same lesson. What
# stops guessing is counted per account: a code dies after MAX_CODE_ATTEMPTS
# wrong tries, an account gets MAX_CODES_PER_HOUR, wrong passwords wait.
REGISTER_PER_HOUR = 40
CODE_TRIES_PER_HOUR = 120
CODE_REQUESTS_PER_HOUR = 60
SIGN_INS_PER_15_MIN = 80


@router.post("/register")
def register(body: RegisterRequest, request: Request, background: BackgroundTasks,
             db: Session = Depends(get_db)):
    # Per address, and a school is one address: five an hour was one desk's
    # worth of a classroom signing up together.
    rate_limit.enforce(request, "register", max_calls=REGISTER_PER_HOUR, window_seconds=3600,
                        message="Too many sign-up attempts. Please wait a moment and try again.")
    # Before anything looks at the address, so the answer is the same for a
    # free one and a taken one.
    if not body.accept_terms:
        raise HTTPException(400, TERMS_NEEDED)
    email = normalize_email(body.email)
    phone = normalize_phone(body.phone)

    # Регистрацията беше последното място, което казваше на глас кой адрес има
    # профил: 400 "вече има акаунт" за зает, 200 за свободен. Затова всичко
    # изравнено другаде (вход, потвърждаване, нова парола) не струваше нищо —
    # тук се проверяваше направо, с думи.
    #
    # Сега екранът отговаря едно и също в двата случая, а разликата отива в
    # пощата: на нов адрес — код за потвърждение, на зает — писмо "вече имаш
    # профил, ето как да влезеш". Детето, което е забравило, че се е
    # регистрирало, пак получава отговор; просто го чете в кутията си, а не на
    # екрана, където го чете и всеки друг.
    #
    # Паролата се хешира и в двата случая, макар в единия да се изхвърля:
    # bcrypt е бавен нарочно и ако го пропуснехме, заетият адрес щеше да
    # отговаря забележимо по-бързо — същата справка, само че с хронометър.
    password_hash = security.hash_password(body.password)
    NEUTRAL = {"status": "ok", "message": "We have sent a verification code to your email."}

    existing = db.query(User).filter(_email_matches(email)).first()
    # A row nobody ever verified belongs to whoever proves the address now.
    # It used to keep the FIRST registrant's password: someone could register a
    # child's address, never verify, and wait — when the child signed up and
    # entered the code, the account went live with the stranger's password.
    stale = existing if existing is not None and not existing.is_email_verified else None

    # The username and phone checks come BEFORE the address decides anything, so
    # "taken" is said (or not) the same way whether or not the address has an
    # account. A stale row's own username is not counted against it.
    if body.username:
        q = db.query(User).filter(func.lower(User.username) == body.username.lower())
        if stale is not None:
            q = q.filter(User.id != stale.id)
        if q.first():
            raise HTTPException(400, "That username is taken. Please choose another.")
    # Whether a number is already someone's is said only after its SMS code is
    # right (verify_registration_phone): saying it here let anyone check which
    # phone numbers have an account (SEC-15). Only a VERIFIED number holds its
    # place, so typing someone else's number never locks its owner out.

    if existing is not None and stale is None:
        background.add_task(email_service.send_account_exists_email, email)
        return NEUTRAL

    if stale is not None:
        stale.display_name = body.display_name
        stale.username = body.username
        stale.phone = phone
        stale.is_phone_verified = False
        stale.role = body.role
        stale.heard_from = body.heard_from
        stale.password_hash = password_hash
        stale.terms_accepted_at = datetime.now(timezone.utc)
        stale.token_version = (stale.token_version or 0) + 1
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(400, "That username is taken. Please choose another.")
        background.add_task(_send_code_later, stale.id, CodePurpose.verify_email,
                            email_service.send_verification_email, stale.email)
        return NEUTRAL

    user = User(
        display_name=body.display_name,
        username=body.username,
        email=email,
        phone=phone,
        role=body.role,
        heard_from=body.heard_from,
        password_hash=password_hash,
        terms_accepted_at=datetime.now(timezone.utc),
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        # Проверките отгоре са "виж, после запиши" — между двете няма нищо, което
        # да спре втора едновременна заявка със същия имейл. На Render работят
        # няколко процеса, така че това се случва наистина, а не на теория.
        # Базата отсича правилно; тук само превеждаме отказа ѝ на човешки език,
        # вместо да оставим единия от двамата да види 500.
        db.rollback()
        # Кое ограничение е паднало не личи от самата грешка, а двата случая
        # искат различен отговор: заетият имейл трябва да мълчи като горе, а
        # заетото потребителско име трябва да се каже — иначе човекът не знае, че
        # трябва да избере друго.
        #
        # Ако име изобщо не е подадено, сблъсъкът няма как да е по него — значи е
        # по имейл и отговорът е неутралният. Чак когато има име, питаме базата.
        # Обратният ред (първо запитване) изглежда по-точен, но стъпва на същата
        # проверка, която току-що не видя реда — а тя може да не го вижда и сега.
        if not body.username or db.query(User).filter(_email_matches(email)).first():
            background.add_task(email_service.send_account_exists_email, email)
            return NEUTRAL
        raise HTTPException(400, "That username is taken. Please choose another.")
    db.refresh(user)

    background.add_task(_send_code_later, user.id, CodePurpose.verify_email,
                        email_service.send_verification_email, user.email)
    return NEUTRAL


@router.post("/verify-email", response_model=AuthResponse)
def verify_email(body: VerifyEmailRequest, request: Request, db: Session = Depends(get_db)):
    rate_limit.enforce(request, "verify-email", max_calls=CODE_TRIES_PER_HOUR, window_seconds=3600,
                        message="Too many attempts. Please wait a moment and try again.")
    # Един и същ отговор за непознат адрес, за вече потвърден и за сгрешен код.
    # Досега трите случая се различаваха (404 / 400 / 400 с друг текст) и това
    # беше готов начин да се провери кой адрес има профил в Climby.
    # Съобщението остава полезно: покрива и трите неща, които наистина може да
    # са се объркали, вместо да оставя детето да гадае.
    BAD_CODE = ("That code is incorrect or has expired, or the password is not the one "
                "you chose when signing up. Check the email address you entered, request "
                "a new code, or simply sign in if your account is already verified. A code "
                "stops working after several wrong tries; a new one always works.")
    if body.password is None:
        raise HTTPException(400, "Please update Climby to the latest version to finish signing up.")
    user = db.query(User).filter(_email_matches(body.email)).first()
    if not user or user.is_email_verified:
        security.verify_password(body.password, security.DUMMY_PASSWORD_HASH)
        security.verify_code(body.code, security.DUMMY_PASSWORD_HASH)
        raise HTTPException(400, BAD_CODE)
    # The code proves the mailbox; the password proves it is the same person
    # who chose the password now on the row (SEC-03). A sign-up nobody verified
    # is taken over by whoever registers the address last, so without this a
    # classmate could re-register a child's address with their own password
    # moments after the child did, and the child's code would switch on the
    # classmate's password. With it, the child's verification fails, and
    # signing up again puts the child's password back.
    if not security.verify_password(body.password, user.password_hash):
        security.verify_code(body.code, security.DUMMY_PASSWORD_HASH)   # same time as the other two paths
        raise HTTPException(400, BAD_CODE)
    if not _consume_code(db, user, CodePurpose.verify_email, body.code):
        raise HTTPException(400, BAD_CODE)

    user.is_email_verified = True
    db.commit()
    # A confirmed email is enough to sign in. Holding the token back until an
    # SMS code arrived locked out every new account whenever SMS was not
    # configured — and it is not, on Render — so the account could be created
    # and never used. A phone given at sign-up stays unconfirmed until the
    # student confirms it; /auth/verify-registration-phone is kept for 1.0.24
    # clients that still show that step.
    return AuthResponse(token=security.create_access_token(user.id, user.token_version), user=UserOut.model_validate(user))


@router.post("/verify-registration-phone", response_model=AuthResponse)
def verify_registration_phone(
    body: RegistrationPhoneVerifyRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    rate_limit.enforce(request, "verify-registration-phone", max_calls=10, window_seconds=3600,
                       message="Too many attempts. Please wait a moment and try again.")
    user = db.query(User).filter(_email_matches(body.email)).first()
    if not user or not user.is_email_verified or not user.phone or user.is_phone_verified:
        security.verify_code(body.code, security.DUMMY_PASSWORD_HASH)
        raise HTTPException(400, "That code is incorrect or has expired. Request a new SMS code and try again.")
    if not _consume_code(db, user, CodePurpose.verify_phone, body.code):
        raise HTTPException(400, "That code is incorrect or has expired. Request a new SMS code and try again.")
    if _phone_taken(db, user.phone, except_user_id=user.id):
        raise HTTPException(400, "That phone number is already verified on another account.")
    user.is_phone_verified = True
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(400, "That phone number is already verified on another account.")
    return AuthResponse(
        token=security.create_access_token(user.id, user.token_version),
        user=UserOut.model_validate(user),
    )


def _send_sms_quietly(phone: str, code: str) -> None:
    try:
        sms_service.send_verification_sms(phone, code)
    except RuntimeError:
        pass


def _send_reset_sms_quietly(phone: str, code: str) -> None:
    try:
        sms_service.send_reset_sms(phone, code)
    except RuntimeError:
        pass


@router.post("/resend-registration-phone")
def resend_registration_phone(body: ResendCodeRequest, request: Request, background: BackgroundTasks,
                              db: Session = Depends(get_db)):
    rate_limit.enforce(request, "resend-registration-phone", max_calls=5, window_seconds=3600,
                       message="Too many attempts. Please wait a moment and try again.")
    # Unauthenticated, so the answer is the same for every address. It used to
    # say "sms_sent": true only for a real, confirmed account with an
    # unconfirmed phone — a way to test which emails have accounts. The SMS
    # goes out after the response, so its delay does not tell either.
    user = db.query(User).filter(_email_matches(body.email)).first()
    if user and user.is_email_verified and user.phone and not user.is_phone_verified:
        background.add_task(_send_code_later, user.id, CodePurpose.verify_phone, _send_sms_quietly, user.phone)
    return {"status": "ok"}


@router.post("/resend-code")
def resend_code(body: ResendCodeRequest, request: Request, background: BackgroundTasks,
                db: Session = Depends(get_db)):
    rate_limit.enforce(request, "resend-code", max_calls=CODE_REQUESTS_PER_HOUR, window_seconds=3600,
                        message="Too many attempts. Please wait a moment and try again.")
    # Отговорът е един и същ, каквото и да намерим: 400 за регистриран адрес и
    # 404 за нерегистриран правеха от този ендпойнт списък на чуждите акаунти.
    # Текстът е условен ("ако има профил"), за да е ясно на детето, което е
    # сгрешило адреса си, защо кодът не идва.
    user = db.query(User).filter(_email_matches(body.email)).first()
    if user and not user.is_email_verified:
        background.add_task(_send_code_later, user.id, CodePurpose.verify_email,
                            email_service.send_verification_email, user.email)
    return {"status": "ok", "message": "If an unverified account exists for this email, "
                                       "we have sent a new code. Please check your spam folder too."}


# Wrong passwords in a row (SEC-05): the first two are free, a child mistypes.
# From the third, each one waits twice as long as the last: 1 s, 2 s, 4 s ...
# up to 30 s. That is nothing to a person and ruinous to a script, and nobody
# is ever locked out. The count is in the database, shared by every worker.
FREE_LOGIN_FAILURES = 2
MAX_LOGIN_WAIT_SECONDS = 30
# After this many in a row, the right password alone no longer signs in: it
# also needs a code sent to the account's email. A guessed password is then
# worth nothing without the inbox.
SIGN_IN_CODE_AFTER = 10
# The wait and the ten are counted per account AND network address, or a stranger
# who knows a username could keep its owner out from anywhere. Wrong passwords
# from everywhere are still added up for the account: past this many the emailed
# code is asked for wherever the right password comes from, and nobody waits.
SIGN_IN_CODE_AFTER_ANYWHERE = 50


def _throttle_key(user: Optional[User], identifier: str) -> str:
    raw = f"u:{user.id}" if user is not None else f"i:{identifier.strip().lower()}"
    return hashlib.sha256(raw.encode()).hexdigest()


def _throttle_key_here(request: Request, account_key: str) -> str:
    """The same account, from this network address. Keyed, like the addresses in
    rate_hits, so the table does not hold them."""
    return rate_limit._who(f"{account_key}|{rate_limit._client_key(request)}")


def _wait_if_throttled(db: Session, key: str) -> None:
    row = db.get(LoginThrottle, key)
    until = row.blocked_until if row is not None else None
    if until is not None and until.tzinfo is None:
        until = until.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    if until is not None and until > now:
        wait = max(1, int((until - now).total_seconds() + 0.999))
        raise HTTPException(429, f"Too many wrong passwords. Try again in {wait} s.",
                            headers={"Retry-After": str(wait)})


def _login_failed(db: Session, account_key: str, here: str) -> None:
    _count_failure(db, account_key, waits=False)
    _count_failure(db, here, waits=True)


def _count_failure(db: Session, key: str, waits: bool) -> None:
    now = datetime.now(timezone.utc)
    # Old rows are cleared on the way past: a day without a wrong try starts over.
    db.query(LoginThrottle).filter(LoginThrottle.updated_at < now - timedelta(days=1)) \
        .delete(synchronize_session=False)
    row = db.get(LoginThrottle, key)
    if row is None:
        row = LoginThrottle(key=key, failures=0)
        db.add(row)
    row.failures = (row.failures or 0) + 1
    row.updated_at = now
    over = row.failures - FREE_LOGIN_FAILURES
    row.blocked_until = now + timedelta(seconds=min(2 ** (over - 1), MAX_LOGIN_WAIT_SECONDS)) if waits and over > 0 else None
    try:
        db.commit()
    except IntegrityError:
        # two wrong tries at the same moment both made the row: one counts
        db.rollback()


@router.post("/login", response_model=AuthResponse)
def login(body: LoginRequest, request: Request, background: BackgroundTasks, db: Session = Depends(get_db)):
    # Позволяваме сгрешена парола много пъти — сгрешава се често — но не и
    # безброй: без лимит паролата на всеки акаунт е въпрос на време и скрипт.
    rate_limit.enforce(request, "login", max_calls=SIGN_INS_PER_15_MIN, window_seconds=900,
                        message="Too many sign-in attempts. Please wait a moment and try again.")
    identifier = body.identifier.strip()
    if "@" in identifier:
        user = db.query(User).filter(_email_matches(identifier)).first()
    else:
        user = db.query(User).filter(func.lower(User.username) == identifier.lower()).first()
    account_key = _throttle_key(user, identifier)
    here = _throttle_key_here(request, account_key)
    _wait_if_throttled(db, here)
    # Сравнението се прави ВИНАГИ, дори когато акаунт няма. Иначе непознатият
    # адрес се връщаше за няколко милисекунди, а познатият — за четвърт секунда,
    # и всеки можеше да провери кой имейл има профил, колкото и общо да е
    # написано съобщението.
    if not user:
        security.verify_password(body.password, security.DUMMY_PASSWORD_HASH)
        _login_failed(db, account_key, here)
        raise HTTPException(401, "Incorrect username or email, or password.")
    if not security.verify_password(body.password, user.password_hash):
        _login_failed(db, account_key, here)
        raise HTTPException(401, "Incorrect username or email, or password.")
    failed = {r.key: r.failures or 0 for r in
              db.query(LoginThrottle).filter(LoginThrottle.key.in_([account_key, here]))}
    if failed.get(here, 0) >= SIGN_IN_CODE_AFTER or failed.get(account_key, 0) >= SIGN_IN_CODE_AFTER_ANYWHERE:
        if not body.code:
            code = _issue_code(db, user, CodePurpose.sign_in)
            if code is not None and user.email:
                background.add_task(email_service.send_sign_in_code_email, user.email, code)
            # Returned, not raised: a raised error drops the background task,
            # and the email would never leave.
            return JSONResponse({"detail": {"needs": "email_code"}}, status_code=403, background=background)
        if not _consume_code(db, user, CodePurpose.sign_in, body.code.strip()):
            raise HTTPException(400, "That code is incorrect or has expired.")
    db.query(LoginThrottle).filter(LoginThrottle.key.in_([account_key, here])).delete(synchronize_session=False)
    db.commit()
    if not user.is_email_verified:
        raise HTTPException(403, "Please verify your email address before signing in.")
    # An unconfirmed phone is never a reason to refuse a sign-in: it locked out
    # every account that had typed a number once and never got the SMS.
    return AuthResponse(token=security.create_access_token(user.id, user.token_version), user=UserOut.model_validate(user))


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return UserOut.model_validate(user)


@router.post("/phone")
def add_phone(
    body: AddPhoneRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rate_limit.enforce(request, "add-phone", max_calls=5, window_seconds=3600,
                        message="Too many attempts. Please wait a moment and try again.", user=user)
    phone = normalize_phone(body.phone)
    if not phone:
        raise HTTPException(400, "That phone number does not look valid.")
    # No "already in use" here (SEC-15): the code goes out the same way, and
    # verify_phone says it once the code proves the number is yours.
    if user.is_phone_verified and user.phone == phone:
        user.pending_phone = None
        db.commit()
        return {"status": "ok", "already_verified": True,
                "message": "This number is already verified."}
    if user.is_phone_verified:
        # Keep the verified number until the new one is confirmed.
        user.pending_phone = phone
    else:
        user.phone = phone
        user.pending_phone = None
    db.commit()
    code = _issue_code(db, user, CodePurpose.verify_phone)
    if code is None:
        raise HTTPException(429, "You have asked for several codes in a row. Please use the last one, "
                                 "or wait an hour for a new one.")
    # sms_service raises when it cannot send (no provider configured, or the
    # provider failed). That is a 503 with a sentence, not a 500.
    try:
        sms_service.send_verification_sms(phone, code)
    except RuntimeError:
        raise HTTPException(503, "We could not send the SMS right now. Please try again later.")
    return {"status": "ok", "message": "We have sent you a code by SMS."}


@router.post("/verify-phone")
def verify_phone(
    body: VerifyPhoneRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rate_limit.enforce(request, "verify-phone", max_calls=10, window_seconds=3600,
                        message="Too many attempts. Please wait a moment and try again.", user=user)
    target = user.pending_phone or user.phone
    if not target:
        raise HTTPException(400, "Add a phone number first.")
    if not _consume_code(db, user, CodePurpose.verify_phone, body.code, reveal_lock=True):
        raise HTTPException(400, "That code is incorrect or has expired.")
    # Проверката се прави ПАК тук, а не само при добавянето: между двете стъпки
    # някой друг може да е потвърдил същия номер, а потвърден номер е един.
    if _phone_taken(db, target, except_user_id=user.id):
        raise HTTPException(400, "That phone number is already verified on another account.")
    user.phone = target
    user.pending_phone = None
    user.is_phone_verified = True
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(400, "That phone number is already verified on another account.")
    return {"status": "ok"}


def _reset_target(db: Session, channel: str, contact: str) -> Optional[User]:
    """Whose password a reset is for. "email" also takes a username: a student
    who forgot which address they used still knows their name, and typing it
    used to answer "code sent" while nothing was sent. The code always goes to
    the account's own email, never to what was typed."""
    if channel == "email":
        value = (contact or "").strip()
        if "@" in value.lstrip("@"):          # "@mila" is a username, "mila@abv.bg" an address
            return db.query(User).filter(_email_matches(value)).first()
        name = value.lstrip("@").lower()
        if not name:
            return None
        return db.query(User).filter(func.lower(User.username) == name).first()
    if channel == "sms":
        # An unconfirmed number proves nothing and must not change a password.
        return db.query(User).filter(User.phone == normalize_phone(contact),
                                     User.is_phone_verified.is_(True)).first()
    raise HTTPException(400, "Unsupported contact method.")


@router.post("/forgot-password")
def forgot_password(body: ForgotPasswordRequest, request: Request, background: BackgroundTasks,
                    db: Session = Depends(get_db)):
    rate_limit.enforce(request, "forgot-password", max_calls=CODE_REQUESTS_PER_HOUR, window_seconds=3600,
                        message="Too many attempts. Please wait a moment and try again.")
    user = _reset_target(db, body.channel, body.contact)

    # Не издаваме дали акаунтът съществува — винаги отговаряме успешно.
    if user:
        send, to = ((email_service.send_reset_email, user.email) if body.channel == "email"
                    else (_send_reset_sms_quietly, user.phone))
        background.add_task(_send_code_later, user.id, CodePurpose.reset_password, send, to)
    return {"status": "ok", "message": "If that account exists, we have sent a code."}


@router.post("/reset-password")
def reset_password(body: ResetPasswordRequest, request: Request, db: Session = Depends(get_db)):
    # Кодът е 6 цифри и живее 15 минути. Без лимит той се познава с изчакване и
    # скрипт, а познатият код сменя паролата — тоест взима акаунта.
    rate_limit.enforce(request, "reset-password", max_calls=CODE_TRIES_PER_HOUR, window_seconds=3600,
                        message="Too many attempts. Please wait a moment and try again.")
    user = _reset_target(db, body.channel, body.contact)

    BAD_CODE = ("That code is incorrect or has expired. A code stops working after "
                "several wrong tries; request a new one and it will work.")
    if not user:
        # Същото съображение като при входа: без този ред несъществуващият адрес
        # отговаря за милисекунди, а съществуващият — за четвърт секунда, и
        # разликата казва кое дете има профил, колкото и еднакви да са думите.
        security.verify_code(body.code, security.DUMMY_PASSWORD_HASH)
        raise HTTPException(400, BAD_CODE)
    if not _consume_code(db, user, CodePurpose.reset_password, body.code):
        raise HTTPException(400, BAD_CODE)

    user.password_hash = security.hash_password(body.new_password)
    # A code that arrived by email proves the mailbox, which is all that
    # verifying the address ever meant. Without this, someone who reset the
    # password of a never-verified account was then refused at login.
    if body.channel == "email":
        user.is_email_verified = True
    # Смяната на паролата прекратява и всички стари сесии. Ако някой е влязъл с
    # открадната или просто забравена отворена сесия, тя спира да важи още тук,
    # а не след тридесет дни.
    user.token_version = (user.token_version or 0) + 1
    db.commit()
    return {"status": "ok", "message": "Your password has been changed. You can now sign in with it."}


@router.post("/role")
def set_role(body: RoleRequest, request: Request,
             user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Which of the three this person is, answered once.

    Google tells us a name and an address, never a role, and the password
    sign-up starts everyone as a student, so both ask this right after the first
    sign-in. After that the answer stands: a role that could be changed at any
    time let an adult become a "student" in Friends and a student become a
    "teacher" with a class (SEC-01). Repeating the same answer is fine; a
    different one is refused, and the developer changes it if it was wrong.
    """
    rate_limit.enforce(request, "set-role", max_calls=10, window_seconds=3600,
                       message="Too many attempts. Please wait a moment and try again.",
                       user=user)
    if user.role_chosen_at is not None:
        if body.role != user.role:
            raise HTTPException(409, ROLE_LOCKED)
        return {"status": "ok"}
    # Asked once, the first time: a Google sign-up never saw the sign-up form
    # and its checkbox.
    if user.terms_accepted_at is None:
        if not body.accept_terms:
            raise HTTPException(400, TERMS_NEEDED)
        user.terms_accepted_at = datetime.now(timezone.utc)
    user.role = body.role
    user.role_chosen_at = datetime.now(timezone.utc)
    db.commit()
    return {"status": "ok"}


@router.post("/refresh")
def refresh(request: Request, user: User = Depends(get_current_user)):
    """A fresh 7-day token for a session that is still alive (SEC-12).

    The app asks at most once a day while it is open, so a session lasts as
    long as it is used and ends a week after the last use. The session
    version is kept: a password change or "sign out everywhere" still ends it.
    """
    rate_limit.enforce(request, "refresh", max_calls=30, window_seconds=3600,
                       message="Too many attempts. Please wait a moment and try again.",
                       user=user)
    return {"token": security.create_access_token(user.id, user.token_version)}


@router.post("/sign-out-all")
def sign_out_all(request: Request, user: User = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    """Ends every session of this account except the one asking (SEC-12).

    For a phone left at school or a computer someone else used. The device in
    the person's hand gets a new token, so pressing the button never throws
    out the one person entitled to press it.
    """
    rate_limit.enforce(request, "sign-out-all", max_calls=10, window_seconds=3600,
                       message="Too many attempts. Please wait a moment and try again.",
                       user=user)
    user.token_version = int(user.token_version or 0) + 1
    db.commit()
    return {"token": security.create_access_token(user.id, user.token_version)}


@router.post("/set-password")
def set_password(body: SetPasswordRequest, request: Request, background: BackgroundTasks,
                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """A second way in, for an account that has only ever had one.

    A student who signs in with a school Google account loses it when they
    change school. Without this, their homework goes with it.
    """
    rate_limit.enforce(request, "set-password", max_calls=5, window_seconds=3600,
                       message="Too many attempts. Please wait a moment and try again.",
                       user=user)
    # ONLY for an account that has none. Allowing it to overwrite an existing
    # password would turn a stolen token into a permanent takeover: the attacker
    # sets a new password without ever knowing the old one, and the owner is
    # locked out of their own account. Changing a known password goes through
    # the reset flow, which proves the mailbox first.
    if user.password_hash:
        raise HTTPException(400, "This account already has a password. "
                                 "Use “Forgot password” to change it.")
    # A session alone is not enough (SEC-11): a stolen token could otherwise
    # add a password the owner never knew about and keep a door open after
    # the owner signs out. The first call emails a code; the second brings it.
    if not body.code:
        code = _issue_code(db, user, CodePurpose.reset_password)
        if code is not None:
            background.add_task(email_service.send_reset_email, user.email, code)
        # JSONResponse, not HTTPException: a raised error drops the email task.
        return JSONResponse({"detail": {"needs": "email_code"}}, status_code=403,
                            background=background)
    if not _consume_code(db, user, CodePurpose.reset_password, body.code.strip(),
                         reveal_lock=True):
        raise HTTPException(400, "That code is wrong or has expired.")
    user.password_hash = security.hash_password(body.password)
    # Existing sessions stay valid on purpose. Nothing was compromised — someone
    # gained a second key. Bumping token_version here would sign them out of the
    # device in their hand for doing the safe thing.
    db.commit()
    return {"status": "ok"}
