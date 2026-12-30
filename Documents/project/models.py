# models.py — таблиците в базата: ученици, задачи, кодове за потвърждение
import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    false,
    Boolean,
    Column,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from db import Base


def _now():
    return datetime.now(timezone.utc)


class Role(str, enum.Enum):
    student = "student"
    parent = "parent"
    teacher = "teacher"


# Пази се като обикновен текст, а не като native enum тип: добавянето на колона
# към вече съществуваща таблица е далеч по-просто, а стойностите се проверяват
# в схемите (schemas.py) още преди да стигнат до базата.
ROLE_VALUES = tuple(r.value for r in Role)


class User(Base):
    __tablename__ = "users"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    display_name = Column(String, nullable=False)
    # Потребителското име е по желание и може да липсва: акаунтите отпреди него
    # нямат такова, а уникалност върху NULL не пречи — и SQLite, и Postgres
    # позволяват много NULL-а в уникален индекс.
    username = Column(String, unique=True, nullable=True, index=True)
    # Откъде е чул за Climby — отговор от началния въпросник. По желание и без
    # уникалност: това е статистика, не самоличност.
    heard_from = Column(String, nullable=True)
    # The two answers the first-sign-in questions collect. The grade is what
    # the tutor reads: it decides whether an explanation of fractions sounds
    # like a picture book or a textbook. Both optional; both editable later.
    grade = Column(Integer, nullable=True)
    # Month and year only (PRI-03): enough for the age rules, and no more than
    # they need. Students are asked once; ages.py says what follows from it.
    birth_year = Column(Integer, nullable=True)
    birth_month = Column(Integer, nullable=True)
    city = Column(String, nullable=True)
    # Asked together with the town and the grade in the first-sign-in questions.
    country = Column(String, nullable=True)
    school = Column(String, nullable=True)
    # When this person ticked "I agree to the Terms and the Privacy policy (and,
    # under 14, a parent agrees)". The record that they did, and when.
    terms_accepted_at = Column(DateTime(timezone=True), nullable=True)
    # Уникалността тук е буквална: и SQLite, и Postgres смятат "Ivan@Abv.bg" и
    # "ivan@abv.bg" за различни низове. Затова адресът се смъква до малки букви
    # още преди записа (auth.normalize_email), а търсенето минава през
    # func.lower(), за да намира и заварените редове с главни букви. Изразен
    # индекс върху lower(email) НЕ правим — SQLAlchemy не може да отрази такъв
    # индекс и всяка следваща рефлексия на таблицата пада.
    email = Column(String, unique=True, nullable=False, index=True)
    # Телефонът НЕ е уникален на ниво база, и това е нарочно. Докато беше,
    # всеки можеше да впише чужд номер, да не го потвърди никога и така да
    # заключи истинския му собственик отвън завинаги — нищо не изтичаше такава
    # заявка. Сега номерът "заема" мястото си едва когато е потвърден, а тази
    # уникалност се пази в auth.py, където се вижда и is_phone_verified.
    phone = Column(String, nullable=True, index=True)
    # A new number waiting for its SMS code. A verified number stays in `phone`
    # until the new one is confirmed: retyping a number (or a typo) must not take
    # away a parent's verified status, which Friends approvals depend on.
    pending_phone = Column(String, nullable=True)
    # NULL means "this account has no password" — it was created through Google
    # and signs in that way. The alternative was a sentinel hash, which reads as a
    # real password to every code path that touches it and matches nothing.
    password_hash = Column(String, nullable=True)
    role = Column(String, nullable=False, default=Role.student.value, server_default=Role.student.value)
    # When this person answered "student, parent or teacher". The role is chosen
    # once: after that /auth/role refuses a different answer, and only the
    # developer changes it (SEC-01). NULL means it has not been answered yet: a
    # password sign-up starts as a student and answers in the first-sign-in
    # questions, a Google one on the sign-in screen.
    role_chosen_at = Column(DateTime(timezone=True), nullable=True)
    # When the first-sign-in questions were finished or skipped. Kept on the
    # account, not the browser: they used to come back on every new device.
    onboarded_at = Column(DateTime(timezone=True), nullable=True)
    is_email_verified = Column(Boolean, default=False, nullable=False)
    is_phone_verified = Column(Boolean, default=False, nullable=False)
    # Версия на сесиите. Вдига се при смяна на паролата и с това всички издадени
    # дотогава токени спират да важат. Причината е обикновена: детето, което си
    # е останало отворено на училищния компютър и после си смени паролата вкъщи,
    # има право да очаква, че оттам нататък никой не му чете домашните.
    token_version = Column(Integer, nullable=False, default=0, server_default="0")

    @property
    def has_password(self) -> bool:
        """Read by UserOut. An account made with Google has none until it sets one."""
        return bool(self.password_hash)

    @property
    def onboarded(self) -> bool:
        """Read by UserOut: the first-sign-in questions are not asked again."""
        return self.onboarded_at is not None

    @property
    def role_locked(self) -> bool:
        """Read by UserOut: the app stops asking once the role has been answered."""
        return self.role_chosen_at is not None
    created_at = Column(DateTime(timezone=True), default=_now)

    tasks = relationship("Task", back_populates="owner", cascade="all, delete-orphan")


class OAuthIdentity(Base):
    """One third-party identity (Google today, Microsoft later) tied to one account."""

    __tablename__ = "oauth_identities"
    __table_args__ = (UniqueConstraint("provider", "subject", name="uq_oauth_provider_subject"),)

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    provider = Column(String, nullable=False)
    # The provider's own permanent id for this person. NOT the email: people
    # rename mailboxes and schools reissue addresses, and matching on the address
    # would quietly create a second account and strand the first.
    subject = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now)


class SignInHandoff(Base):
    """The last step of a Google sign-in, as a one-time code (SEC-17).

    The finished sign-in used to travel back to the desktop app as a 30-day
    token inside a climby:// link, where any program that registered the
    scheme could catch it and the link stayed in history. Now the link carries
    a code that is worth nothing alone: within 60 seconds, once, and only
    together with the nonce the app made up, it is swapped for a token by POST.
    Only a hash of the code is stored.
    """

    __tablename__ = "sign_in_handoffs"

    code_hash = Column(String(64), primary_key=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    nonce = Column(String(64), nullable=False)
    is_new = Column(Boolean, default=False, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now)


class RateHit(Base):
    """One counted call for rate_limit (SEC-05).

    The limits used to live only in each server process's memory, so the real
    quota was the limit times the number of workers, and a restart forgave
    everyone. One row per call keeps the same sliding window across workers
    and restarts. `who` is an HMAC of the account or address, never the raw
    address; rows are deleted once their window has passed.
    """

    __tablename__ = "rate_hits"

    id = Column(Integer, primary_key=True, autoincrement=True)
    bucket = Column(String(40), nullable=False)
    who = Column(String(32), nullable=False)
    at = Column(Float, nullable=False)
    window_seconds = Column(Integer, nullable=False)

    __table_args__ = (Index("ix_rate_hits_bucket_who_at", "bucket", "who", "at"),)


class Task(Base):
    __tablename__ = "tasks"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    text = Column(String, nullable=False)
    subject = Column(String, nullable=True)
    deadline = Column(Date, nullable=True)
    done = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    owner = relationship("User", back_populates="tasks")


class FamilyInvite(Base):
    """Код, който ученикът дава на родителя си, за да види напредъка му."""
    __tablename__ = "family_invites"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    student_user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    code = Column(String, unique=True, nullable=False, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now)


class FamilyLink(Base):
    """Връзка родител -> ученик. Ролята не се пази в users: родител е този,
    който има поне една такава връзка — така не е нужна миграция на съществуващата таблица."""
    __tablename__ = "family_links"
    # One link per pair. Without it two codes redeemed at the same moment made
    # two links, and removing one left the parent still seeing the child.
    __table_args__ = (UniqueConstraint("parent_user_id", "student_user_id", name="uq_family_link_pair"),)

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    parent_user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    student_user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=_now)


class Classroom(Base):
    """Клас на учител. Учителят вижда СЪЩИТЕ обобщени числа като родител —
    колко задачи и колко фокус — но не и текста на задачите или въпросите към
    учителя. Причината е същата, поради която не ги вижда и родителят: ученик,
    който знае, че всеки въпрос се чете, спира да пита честно."""
    __tablename__ = "classrooms"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    teacher_user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    # Кодът за класа е дълготраен (за разлика от еднократния родителски код):
    # учителят го казва веднъж на целия клас и всички се присъединяват с него.
    join_code = Column(String, unique=True, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=_now)


class ClassroomMember(Base):
    __tablename__ = "classroom_members"
    __table_args__ = (UniqueConstraint("classroom_id", "student_user_id", name="uq_classroom_member_pair"),)

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    classroom_id = Column(String, ForeignKey("classrooms.id"), nullable=False, index=True)
    student_user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=_now)


class FocusSession(Base):
    __tablename__ = "focus_sessions"
    # every list and every total reads "this person, newest first"
    __table_args__ = (Index("ix_focus_sessions_user_created", "user_id", "created_at"),)

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    duration_seconds = Column(Integer, nullable=False)
    # The share of the watched time a person was at the desk — presence, never
    # attention. The column keeps its first name ("focus_pct") so no migration
    # is needed; nothing in the code calls it that any more.
    presence_pct = Column("focus_pct", Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now)


class ScanHistory(Base):
    __tablename__ = "scan_history"
    __table_args__ = (Index("ix_scan_history_user_created", "user_id", "created_at"),)

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    question = Column(String, nullable=False)
    answer = Column(String, nullable=False)
    lang = Column(String, nullable=False, default="en")
    # Ученикът е стигнал сам до стъпката или до отговора, а учителят само го е
    # побутнал. Това е единственото число в приложението, което расте, когато
    # ученикът се нуждае от помощ ПО-МАЛКО — всички останали броят активност и
    # растат, когато се обляга повече. Преценката е на учителя; ученикът не може
    # да си я присвои, затова числото става за сравняване.
    solved_unaided = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), default=_now)


class ProblemBrief(Base):
    """What Opus read on a photographed page, kept so the page is read once.

    Haiku cannot reliably read handwritten Bulgarian geometry, and cannot
    reliably solve it. So Opus reads the photographs once and writes this; every
    turn of the conversation after that is Haiku, reading this instead of the
    photographs. The photographs themselves are never stored.

    `read_text` is shown to the student ("what ClimbAI read"), so a misreading
    can be seen. `solution_text` never leaves the server: it exists only for
    maths, physics and chemistry, and the tutor steers by it.

    user_id is empty for a guest; the id is an unguessable uuid, so a guest's
    brief works for as long as their page is open and belongs to no one else.
    """
    __tablename__ = "problem_briefs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id"), nullable=True, index=True)
    subject = Column(String, nullable=False, default="other")
    read_text = Column(String, nullable=False)
    solution_text = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now)


class CodePurpose(str, enum.Enum):
    verify_email = "verify_email"
    verify_phone = "verify_phone"
    reset_password = "reset_password"
    # After many wrong passwords in a row, the right one also needs this (SEC-05).
    sign_in = "sign_in"


class CodeAttempt(Base):
    """Брояч на сгрешените кодове за един акаунт и една цел.

    Шестцифреният код има един милион възможности — това е достатъчно само ако
    опитите са малко. Досега нямаше таван: с натрупани неизползвани кодове и
    търпелив скрипт познаването на един от тях беше въпрос на часове, а познат
    код за reset_password означава чужд акаунт.

    Отделна таблица, а не колони в users: create_all() създава липсващите
    ТАБЛИЦИ при всяко стартиране, така че тук не е нужна миграция — за разлика
    от нова колона върху вече пълната users.
    """
    __tablename__ = "code_attempts"
    # Един брояч за един акаунт и една цел — това е самата мярка, не украса.
    # Без уникалността четенето и записът бяха "виж, после добави" без нищо
    # между тях: две едновременни грешки правеха два реда, следващите опити се
    # разделяха между тях и таванът от пет опита ставаше пет по броя редове.
    __table_args__ = (
        UniqueConstraint("user_id", "purpose", name="uq_code_attempts_user_purpose"),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    purpose = Column(Enum(CodePurpose), nullable=False)
    failed_count = Column(Integer, nullable=False, default=0)
    # Изчакване, а не блокиране: детето, което е сгрешило кода, трябва да може да
    # влезе пак след малко, без да пише на никого.
    locked_until = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), default=_now)


class LoginThrottle(Base):
    """Wrong passwords in a row for one account, or for one typed name that has
    no account (SEC-05): one row for the account from everywhere, and one for it
    from each network address, which is the one that makes a person wait. Kept in the database, so every worker and every
    restart sees the same count; the in-memory limit was per process.

    The key is a hash: of the account id when the name or email belongs to
    one (so switching between username and email does not start over), and of
    what was typed when it does not. Both kinds wait the same, so the delay
    says nothing about whether an account exists."""
    __tablename__ = "login_throttles"

    key = Column(String(64), primary_key=True)
    failures = Column(Integer, nullable=False, default=0)
    blocked_until = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), default=_now, index=True)


class VerificationCode(Base):
    __tablename__ = "verification_codes"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    purpose = Column(Enum(CodePurpose), nullable=False)
    code_hash = Column(String, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used = Column(Boolean, default=False, nullable=False)
    # Wrong guesses at THIS code. At auth.MAX_CODE_ATTEMPTS it is marked used:
    # a stranger can spoil one code, never lock the account (SEC-04).
    failed_attempts = Column(Integer, nullable=False, default=0, server_default="0")
    created_at = Column(DateTime(timezone=True), default=_now)


# ---------------------------------------------------------------------------
# Снимка от телефона към компютъра
#
# Настолният компютър рядко има камера, годна за страница от учебник, и точно
# това правеше раздела "Учител" безполезен на лаптоп. Затова телефонът снима, а
# компютърът получава. Трите таблици по-долу са целият механизъм: едната пази
# висящата покана (QR кода), втората — вече свързания телефон, третата е самата
# пратка, която живее секунди.
# ---------------------------------------------------------------------------

class PairRequest(Base):
    """Висящата покана зад QR кода — важи веднъж и за кратко.

    Тайната НЕ се пази в чист вид: редът се намира по sha256 от нея. Тук нарочно
    не се ползва bcrypt, както при паролите — bcrypt слага случайна сол и затова
    по него не може да се търси, а и бавността му пази СЛАБИ тайни, измислени от
    човек. Тази тайна е 32 случайни байта; за нея бавното хеширане не добавя
    нищо, а възможността за пряко търсене е необходима.
    """
    __tablename__ = "pair_requests"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    secret_hash = Column(String, unique=True, nullable=False, index=True)
    # Показва се едновременно на двата екрана, за да види човекът, че е свързал
    # СВОЯ телефон. Не е тайна и не пази от нищо само по себе си — служи за
    # разпознаване, затова се пази в чист вид.
    confirm_code = Column(String, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now)


class PairedDevice(Base):
    """Свързан телефон.

    Токенът тук НЕ е вход в акаунта. Пуска само две неща: качване на снимка и
    въпроса "още ли съм свързан". Открадне ли се телефонът, най-лошото, което
    може да се случи, е някой да прати снимки — не да чете задачи или да сменя
    парола. Това е нарочно: телефонът стои отключен на масата далеч по-често от
    компютъра.
    """
    __tablename__ = "paired_devices"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    token_hash = Column(String, unique=True, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=_now)
    last_seen_at = Column(DateTime(timezone=True), nullable=True)
    # Часовият таван се брои в базата, а не в паметта на процеса както в
    # rate_limit.py: там лимитът е по IP и за един работник, а Render пуска
    # няколко. Телефон, който удари таван при единия работник, иначе просто
    # продължава при другия.
    photos_hour_start = Column(DateTime(timezone=True), nullable=True)
    photos_this_hour = Column(Integer, nullable=False, default=0, server_default="0")


class PhonePhoto(Base):
    """Снимка на път от телефона към компютъра — живее секунди.

    Това е единственото място, където приложението изобщо записва снимка. Редът
    се изтрива в мига, в който компютърът го вземе, а несъбраното се помита след
    десет минути. Пази се като base64 текст, а не като байтове, защото и
    scanner.js, и /ask вече говорят точно това — иначе снимката би се
    прекодирала два пъти по пътя за нищо.
    """
    __tablename__ = "phone_photos"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    device_id = Column(String, ForeignKey("paired_devices.id"), nullable=False, index=True)
    data = Column(String, nullable=False)
    media_type = Column(String, nullable=False, default="image/jpeg")
    created_at = Column(DateTime(timezone=True), default=_now, index=True)


# ---------------------------------------------------------------------------
# Crew: friends, holds, and what a friend may see. All of it in tables of its
# own, so nothing about an existing account changes until the student opens
# Crew and sets it up. See docs/plan-2026-10-social.md.
# ---------------------------------------------------------------------------

class SocialProfile(Base):
    """What Crew needs that the account does not: the month and year of birth
    (the age rules need an age, not a grade), the photo friends see, a parent's
    approval where the age asks for one, and whether a focus session is running."""
    __tablename__ = "social_profiles"

    user_id = Column(String, ForeignKey("users.id"), primary_key=True)
    birth_year = Column(Integer, nullable=False)
    birth_month = Column(Integer, nullable=False)
    # A small JPEG as a data URL (the editor saves 256 px), shown to friends.
    avatar = Column(String, nullable=True)
    parent_approved_at = Column(DateTime(timezone=True), nullable=True)
    parent_approved_by = Column(String, ForeignKey("users.id"), nullable=True)
    # A focus session running: refreshed every minute while it runs, so a
    # closed laptop stops glowing within minutes, not never.
    live_since = Column(DateTime(timezone=True), nullable=True)
    live_until = Column(DateTime(timezone=True), nullable=True)
    # What friends may see, each its own choice and both off until the student
    # turns them on: that a study session is running, and the weekly points
    # and streak. Off is the default for everyone under 18 — which is everyone.
    share_live = Column(Boolean, nullable=False, default=False, server_default=false())
    share_points = Column(Boolean, nullable=False, default=False, server_default=false())
    # The photo the same way (PRI-02): a child's face goes to other children only
    # after "Show my photo to friends" is switched on. Off, the server holds no
    # copy at all; the photo stays on the device for the student's own screens.
    share_photo = Column(Boolean, nullable=False, default=False, server_default=false())
    created_at = Column(DateTime(timezone=True), default=_now)


class FriendRequest(Base):
    __tablename__ = "friend_requests"
    __table_args__ = (UniqueConstraint("from_user_id", "to_user_id", name="uq_friend_request_pair"),)

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    from_user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    to_user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=_now)


class Friendship(Base):
    """One row per pair, the smaller id first, so a pair can exist only once."""
    __tablename__ = "friendships"
    __table_args__ = (UniqueConstraint("user_a", "user_b", name="uq_friendship_pair"),)

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_a = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    user_b = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=_now)


class Block(Base):
    __tablename__ = "blocks"
    __table_args__ = (UniqueConstraint("blocker_id", "blocked_id", name="uq_block_pair"),)

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    blocker_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    blocked_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=_now)


class UserReport(Base):
    """A report about someone in Friends (GAP-01).

    Everything that helps is attached: what the reporter could see of the other
    person at that moment, how they were connected, the end of their chat, and
    the recent requests and cheers between them. Reports about the same person
    within a day count on the same row. Apps up to 1.2.0 file it with one tap,
    without words and with the reason, if any, afterwards."""
    __tablename__ = "user_reports"
    __table_args__ = (Index("ix_user_reports_pair_created", "reporter_id", "reported_id", "created_at"),)

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    reporter_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    reported_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    screen = Column(String(40), nullable=False)
    relation = Column(String(20), nullable=False)      # friend, request_in, request_out, stranger
    snapshot = Column(String, nullable=False)          # JSON: name, username, grade, photo if it was visible
    interactions = Column(String, nullable=False)      # JSON: the last 10 requests and cheers between them
    reason = Column(String(20), nullable=True)         # one of crew.REASON_NAMES
    note = Column(String, nullable=True)               # what the reporter wrote
    app_version = Column(String(40), nullable=True)
    taps = Column(Integer, nullable=False, default=1)
    status = Column(String(20), nullable=False, default="new")
    created_at = Column(DateTime(timezone=True), default=_now, index=True)
    updated_at = Column(DateTime(timezone=True), default=_now)


class FriendMessage(Base):
    """One message between two friends (messages.py). The pair is stored the
    way Friendship stores it, the smaller id first.

    Kept until one of the two deletes it; then the row goes, for both."""
    __tablename__ = "friend_messages"
    __table_args__ = (UniqueConstraint("sender_id", "client_id", name="uq_friend_message_once"),
                      Index("ix_friend_messages_pair_created", "user_a", "user_b", "created_at"))

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_a = Column(String, ForeignKey("users.id"), nullable=False)
    user_b = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    sender_id = Column(String, ForeignKey("users.id"), nullable=False)
    client_id = Column(String(40), nullable=False)     # the app's own id for it, so a retry is stored once
    text = Column(String, nullable=False)
    read_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)


class MessageFlag(Base):
    """A chat the developer should look at, with a copy of its last messages.

    The copy is the point: deleting the chat must not delete the evidence. It
    goes after retention.FLAG_DAYS, or with either account."""
    __tablename__ = "message_flags"
    __table_args__ = (Index("ix_message_flags_pair_created", "user_a", "user_b", "created_at"),)

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_a = Column(String, ForeignKey("users.id"), nullable=False)
    user_b = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    about_id = Column(String, ForeignKey("users.id"), nullable=False)      # who wrote the message that raised it
    reason = Column(String(20), nullable=False)        # a key of messages.WHY, or messages.STRIKE
    excerpt = Column(String, nullable=False)           # JSON: by, text, at, and held if it was not delivered
    created_at = Column(DateTime(timezone=True), default=_now, index=True)


class KeptReport(Base):
    """What was reported or flagged about an account that has since been deleted.

    Deleting the account used to delete the evidence with it. account.erase_user
    copies it here first, without the name, username or photo; `about` is a random
    id shared by the rows of one account. Nothing points at users, so the deletion
    goes through. Gone after retention.FLAG_DAYS, or when the other person, whose
    words are in it too, deletes their own account."""
    __tablename__ = "kept_reports"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    about = Column(String(36), nullable=False, index=True)
    other_id = Column(String, nullable=True, index=True)       # who reported them, or was written to
    kind = Column(String(20), nullable=False)                  # report, flag or signal
    reason = Column(String(40), nullable=True)
    detail = Column(String, nullable=False)                    # JSON
    happened_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now, index=True)


class ParentCheck(Base):
    """A parent allowing Friends by email (decision 1: an email link plus a code).

    The child types a parent's address; the parent gets a link; the child's
    screen shows a 4-digit code; the parent opens the link and types the code.
    That shows an adult inbox, and that the two were together. No account is
    needed on the parent's side. A confirmed row is the consent record, so it is
    kept until the child's account goes; withdrawing stamps withdrawn_at.

    Only hashes of the two link secrets are stored. The code is kept as typed
    so the child's screen can show it again; it is useless without the link."""
    __tablename__ = "parent_checks"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    student_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    purpose = Column(String(20), nullable=False, default="friends")
    parent_email = Column(String, nullable=False)
    lang = Column(String(5), nullable=False, default="en")
    link_hash = Column(String(64), nullable=False, unique=True)
    withdraw_hash = Column(String(64), nullable=True, unique=True)
    code = Column(String(4), nullable=False)
    attempts = Column(Integer, nullable=False, default=0)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    confirmed_at = Column(DateTime(timezone=True), nullable=True)
    withdrawn_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now, index=True)


class SafetySignal(Base):
    """Something in Friends worth a second look, recorded for the dev console's
    Signals screen (solutions Design 1 and 3). Nothing here blocks anyone: the
    person receiving a request sees the same warnings as chips and decides.

    user_id is whose behaviour it is about (the sender of a request); other_id
    the person on the other end, if any. detail is a small JSON object."""
    __tablename__ = "safety_signals"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    other_id = Column(String, ForeignKey("users.id"), nullable=True, index=True)
    kind = Column(String(40), nullable=False)
    detail = Column(String, nullable=False, default="{}")
    created_at = Column(DateTime(timezone=True), default=_now, index=True)


class ProblemReport(Base):
    """"Report a problem" from Help & contact (GAP-01).

    The form asks for the kind of problem, the screen, what happened, what
    should have happened and how often; the app adds its version and the kind of
    device. Up to 1.2.0 the app sent no kind and maybe no note, so those stay
    optional here. Guests can report too (no user_id); no address or full user
    agent is kept."""
    __tablename__ = "problem_reports"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id"), nullable=True, index=True)
    screen = Column(String(40), nullable=False)
    app_version = Column(String(40), nullable=False)
    platform = Column(String(60), nullable=False)
    lang = Column(String(5), nullable=True)
    kind = Column(String(20), nullable=True)
    note = Column(String, nullable=True)
    expected = Column(String, nullable=True)
    frequency = Column(String(20), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now, index=True)


class HoldEntry(Base):
    """Every hold earned (or, later, spent), so a balance can always be recomputed.

    (reason, ref) is unique per account: the same solved question, the same task
    done on time, the same day's streak can pay once and only once, however many
    times the request that earns it is retried."""
    __tablename__ = "hold_entries"
    __table_args__ = (UniqueConstraint("user_id", "reason", "ref", name="uq_hold_once"),
                      Index("ix_hold_entries_user_created", "user_id", "created_at"))

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    amount = Column(Integer, nullable=False)
    reason = Column(String, nullable=False)
    ref = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, index=True)
