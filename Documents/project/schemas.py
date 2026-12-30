# schemas.py — формите на заявките и отговорите за auth/задачи
import re
from datetime import date, datetime
from typing import List, Literal, Optional

import security

from pydantic import AliasChoices, BaseModel, EmailStr, ConfigDict, Field, field_validator, computed_field


# Горната граница не е каприз: passlib отказва вход над 4096 байта с изключение,
# което не се хваща никъде и излиза като 500 вместо като "паролата е твърде дълга".
# bcrypt и без това гледа само първите 72 байта, така че 128 не ограничава никого.
USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.]{3,20}$")
RESERVED_USERNAMES = {"admin", "climby", "climbai", "support", "help", "moderator", "official", "system"}
# Свободен формат нарочно: български номера се пишат и като 0888..., и като
# +359888..., и с интервали. Махаме украсата и искаме само да е правдоподобно.
PHONE_RE = re.compile(r"^\+?\d{6,15}$")


def _check_username(v):
    if v is None:
        return None
    v = v.strip()
    if not v:
        return None  # празно поле не е избор на име
    if not USERNAME_RE.match(v):
        raise ValueError("Потребителското име може да е 3-20 знака: букви, цифри, _ и .")
    # Names that would read as Climby itself speaking. Friends refuses them at
    # set-up, but skipped the check for a name chosen here at sign-up — so
    # "support" could send friend requests to children.
    if v.lower() in RESERVED_USERNAMES:
        raise ValueError("Това потребителско име не е свободно. Избери друго.")
    # Stored lowercase, so the unique index means what every lookup (all
    # lower()) already assumes: "Marti" and "marti" are one name.
    return v.lower()


def _check_phone(v):
    # Optional. A required phone number shut out every student without one
    # and, with SMS not configured, every new account (see auth.verify_email).
    if v is None:
        return None
    v = "".join(ch for ch in v if not ch.isspace() and ch not in "()-")
    if not v:
        return None
    if not PHONE_RE.match(v):
        raise ValueError("Телефонният номер не изглежда валиден.")
    return v


def _check_new_password(v):
    """For a password being chosen (not one being typed to sign in)."""
    if isinstance(v, str) and security.is_common_password(v):
        raise ValueError(security.COMMON_PASSWORD_MESSAGE)
    return v


def _check_password_length(v: str) -> str:
    if len(v) < 8:
        raise ValueError("Паролата трябва да е поне 8 символа")
    if len(v) > 128:
        raise ValueError("Паролата е твърде дълга")
    return _check_new_password(v)


# Затворен списък: свободният текст тук не става за нищо после, а и не искаме
# да пазим каквото ученик реши да напише.
HEARD_FROM = {"friend", "teacher", "parent", "school", "social", "search", "other"}


def _check_heard_from(v):
    if v is None or not str(v).strip():
        return None
    v = str(v).strip().lower()
    if v not in HEARD_FROM:
        raise ValueError("Непознат отговор за произход.")
    return v


class RoleRequest(BaseModel):
    role: Literal["student", "parent", "teacher"]
    # A Google sign-up answers this screen instead of the sign-up form, so the
    # Terms checkbox lives here for them.
    accept_terms: bool = False


class SetPasswordRequest(BaseModel):
    password: str = Field(min_length=8, max_length=128)
    # The code emailed by the first call (SEC-11). Proves the mailbox, not
    # just a session that may have been stolen.
    code: Optional[str] = Field(default=None, max_length=12)

    _not_common = field_validator("password")(_check_new_password)


class RegisterRequest(BaseModel):
    display_name: str = Field(max_length=80)
    username: Optional[str] = Field(default=None, max_length=20)
    email: EmailStr
    phone: Optional[str] = Field(default=None, max_length=32)
    password: str

    heard_from: Optional[str] = Field(default=None, max_length=20)
    # The sign-up checkbox. Optional in the schema so an old client gets a
    # sentence back, not a validation dump; auth.register refuses False.
    accept_terms: bool = False

    _clean_username = field_validator("username")(_check_username)
    _clean_phone = field_validator("phone")(_check_phone)
    _clean_heard = field_validator("heard_from")(_check_heard_from)
    # По подразбиране "ученик": така стар клиент, който още не праща роля,
    # продължава да работи и създава точно каквото е създавал досега.
    role: Literal["student", "parent", "teacher"] = "student"

    _check_password = field_validator("password")(_check_password_length)


class VerifyEmailRequest(BaseModel):
    email: EmailStr
    code: str = Field(max_length=12)
    # The password typed at sign-up (SEC-03). Optional only so that an old
    # client gets a sentence telling it to update instead of a 422.
    password: Optional[str] = Field(default=None, max_length=200)


class ResendCodeRequest(BaseModel):
    email: EmailStr


class LoginRequest(BaseModel):
    identifier: str = Field(
        validation_alias=AliasChoices("identifier", "email"),
        min_length=1,
        max_length=254,
    )
    # Не е политика за парола, а предпазител: passlib хвърля над 4096 байта и
    # входът връща 500 вместо "грешна парола".
    password: str = Field(max_length=1024)
    # Only after SIGN_IN_CODE_AFTER wrong passwords in a row (SEC-05).
    code: Optional[str] = Field(default=None, max_length=12)


class RegistrationPhoneVerifyRequest(BaseModel):
    email: EmailStr
    code: str = Field(max_length=12)


class ForgotPasswordRequest(BaseModel):
    channel: str = Field(max_length=10)  # "email" или "sms"
    contact: str = Field(max_length=254)  # имейл или телефон, според channel


class ResetPasswordRequest(BaseModel):
    channel: str = Field(max_length=10)
    contact: str = Field(max_length=254)
    code: str = Field(max_length=12)
    new_password: str

    _check_password = field_validator("new_password")(_check_password_length)


class AddPhoneRequest(BaseModel):
    phone: str = Field(max_length=32)


class VerifyPhoneRequest(BaseModel):
    code: str = Field(max_length=12)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    display_name: str
    username: Optional[str] = None
    email: str
    role: str
    phone: Optional[str] = None
    pending_phone: Optional[str] = None
    is_email_verified: bool
    is_phone_verified: bool
    # Whether the account has a password at all. One made with Google does not,
    # and the account screen asks it to type a word instead of a password it
    # never chose.
    has_password: bool = False
    # True once "student, parent or teacher" has been answered; it is not asked again.
    role_locked: bool = False
    # True once the first-sign-in questions were finished or skipped.
    onboarded: bool = False
    grade: Optional[int] = None
    birth_year: Optional[int] = None
    birth_month: Optional[int] = None
    city: Optional[str] = None
    country: Optional[str] = None
    school: Optional[str] = None
    heard_from: Optional[str] = None
    terms_accepted_at: Optional[datetime] = None

class ProfileUpdate(BaseModel):
    """The first-sign-in questions, and the same fields from Settings later."""
    grade: Optional[int] = Field(default=None, ge=1, le=12)
    city: Optional[str] = Field(default=None, max_length=80)
    country: Optional[str] = Field(default=None, max_length=60)
    school: Optional[str] = Field(default=None, max_length=120)
    heard_from: Optional[str] = Field(default=None, max_length=20)
    # From the profile editor in Settings. A phone sent empty (or null) is
    # removed; the number is kept as contact only, unconfirmed (no SMS).
    display_name: Optional[str] = Field(default=None, max_length=80)
    phone: Optional[str] = Field(default=None, max_length=32)

    _clean_heard = field_validator("heard_from")(_check_heard_from)
    _clean_phone = field_validator("phone")(_check_phone)

    @field_validator("display_name")
    @classmethod
    def _clean_name(cls, v):
        if v is None:
            return None
        v = " ".join(v.split())
        if not v:
            raise ValueError("Името не може да е празно.")
        return v

    @field_validator("city", "country", "school")
    @classmethod
    def _clean_city(cls, v):
        if v is None:
            return None
        v = " ".join(v.split())
        return v or None


class AuthResponse(BaseModel):
    token: str
    user: UserOut


# Един ред от чеклиста, не съчинение: и най-дългото домашно се събира в няколко реда,
# а без таван едно вписване побира мегабайти и ги пише в базата на Render. Числата са
# същите като в planner.TaskIn (500/100) с широк запас нагоре, за да не се разминават
# двата пътя, по които една и съща задача влиза в приложението.
TASK_TEXT_MAX = 2000
TASK_SUBJECT_MAX = 100


def _reject_explicit_null(v):
    # model_dump(exclude_unset=True) НЕ различава "полето липсва" от "полето е
    # изрично null" — второто минава нататък и опитва да запише NULL в NOT NULL
    # колона, което излиза като 500 от db.commit(). Тук се спира като 422.
    # Полетата, които наистина могат да се изчистват (subject, deadline), нямат
    # тази проверка и продължават да приемат null.
    if v is None:
        raise ValueError("Полето не може да е празно.")
    return v


class TaskIn(BaseModel):
    text: str = Field(max_length=TASK_TEXT_MAX)
    subject: Optional[str] = Field(default=None, max_length=TASK_SUBJECT_MAX)
    deadline: Optional[date] = None


class TaskUpdate(BaseModel):
    text: Optional[str] = Field(default=None, max_length=TASK_TEXT_MAX)
    subject: Optional[str] = Field(default=None, max_length=TASK_SUBJECT_MAX)
    deadline: Optional[date] = None
    done: Optional[bool] = None

    # Optional са само за да се различи "непратено" от "пратено" при частично
    # обновяване — стойността null обаче не е валидна за тези две колони.
    _text_not_null = field_validator("text")(_reject_explicit_null)
    _done_not_null = field_validator("done")(_reject_explicit_null)


class FamilyInviteOut(BaseModel):
    code: str
    expires_at: datetime


class FamilyLinkRequest(BaseModel):
    # Кодът е 6 знака; 32 оставя място за интервали и разкрасяване при преписване,
    # но не и за низ, който да се търси в базата като цял абзац.
    code: str = Field(max_length=32)


class StudentProgressOut(BaseModel):
    """Само обобщени числа — родителят не вижда текста на задачите или въпросите."""
    student_id: str
    display_name: str
    tasks_pending: int
    tasks_done: int
    tasks_overdue: int
    focus_minutes_7d: int
    focus_streak_days: int
    focus_days_7d: int = 0
    linked_at: datetime


class FocusSessionIn(BaseModel):
    # горна граница = 24 часа: по-дълга "сесия" е грешка или измислица и само
    # би изкривила статистиката, която родителят вижда
    duration_seconds: int = Field(ge=0, le=86400)
    # The share of the watched time someone was at the desk. Null when the
    # session ran without the camera.
    presence_pct: Optional[int] = Field(default=None, ge=0, le=100)
    # The same number under its first name: installed copies still send this.
    focus_pct: Optional[int] = Field(default=None, ge=0, le=100)


class FocusSessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    duration_seconds: int
    presence_pct: Optional[int] = None
    created_at: datetime

    # Installed copies read the old name; it is the same number.
    @computed_field
    @property
    def focus_pct(self) -> Optional[int]:
        return self.presence_pct


class ScanHistoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    question: str
    answer: str
    lang: str
    created_at: datetime


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    text: str
    subject: Optional[str] = None
    deadline: Optional[date] = None
    done: bool
    created_at: datetime
    completed_at: Optional[datetime] = None


class ClassroomCreate(BaseModel):
    # Имената на класове са от рода на "7А" или "10Б — математика"; 60 знака стигат
    # с много запас и на най-описателния учител.
    name: str = Field(max_length=60)


class ClassroomJoinRequest(BaseModel):
    code: str = Field(max_length=32)


class ClassroomOut(BaseModel):
    id: str
    name: str
    join_code: str
    student_count: int
    created_at: datetime


class ClassroomWithStudents(ClassroomOut):
    """Учителят вижда същите обобщени числа като родителя — никога текст на задача."""
    students: List[StudentProgressOut]


# ---------------------------------------------------------------------------
# Снимка от телефона
# ---------------------------------------------------------------------------

# По първите байтове познаваме формата — и заедно с това проверяваме, че низът
# изобщо е образ, а не мегабайт букви "A". Живее тук, а не в server.py, защото
# две различни врати приемат снимки: /ask от компютъра и /devices/photos от
# телефона. Втори екземпляр на същата таблица би остарял тихо — точно този вид
# разминаване после пропуска формат, който едната страна приема, а другата не.
_IMAGE_SIGNATURES = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)


def image_media_type(b64: str) -> Optional[str]:
    """Типът на образа по началото на base64 низа, или None ако не е разпознат образ."""
    import base64 as _base64
    import binascii as _binascii
    try:
        head = _base64.b64decode(b64[:16], validate=True)  # 16 знака -> 12 байта
    except (_binascii.Error, ValueError):
        return None
    for signature, media_type in _IMAGE_SIGNATURES:
        if head.startswith(signature):
            return media_type
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


# Един и същ таван като за страница, пратена от компютъра (server.MAX_ASK_IMAGE_CHARS):
# снимката от телефона тръгва по същия път към AI учителя, само влиза през друга врата.
MAX_PHOTO_CHARS = 1_400_000


class PairStartOut(BaseModel):
    """Каквото компютърът показва, докато чака телефона."""
    url: str
    confirm_code: str
    expires_at: datetime


class PairInfoOut(BaseModel):
    """Каквото телефонът показва, преди човекът да потвърди."""
    display_name: str
    confirm_code: str
    linked_already: bool = False      # this phone already sends to the same account


class PairClaimRequest(BaseModel):
    # Името е за собствения екран на човека ("Телефонът на Мартин"), затова е
    # късо и по желание — при празно се слага общо име.
    device_name: Optional[str] = Field(default=None, max_length=40)


class PairClaimOut(BaseModel):
    token: str
    user_display_name: str
    device_name: str


class PhotoUploadRequest(BaseModel):
    image: str = Field(max_length=MAX_PHOTO_CHARS)

    @field_validator("image")
    @classmethod
    def _check_image(cls, value: str) -> str:
        # Редът е нарочен, същият както в /ask: първо евтината проверка по
        # първите байтове, чак после пълното декодиране. Оразмерена атака не
        # бива да ни кара да разпакетираме мегабайт, за да я откажем.
        import base64 as _base64
        import binascii as _binascii
        if image_media_type(value) is None:
            raise ValueError("Снимката не е разпознаваем образ.")
        try:
            _base64.b64decode(value, validate=True)
        except (_binascii.Error, ValueError):
            raise ValueError("Снимката не е валиден base64.")
        return value


class PhonePhotoOut(BaseModel):
    id: str
    data: str
    media_type: str
    created_at: datetime


class PairedDeviceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    created_at: datetime
    last_seen_at: Optional[datetime] = None
