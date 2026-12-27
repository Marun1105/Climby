# usage.py — a ceiling on what the AI can cost in a day.
#
# The per-account limits stop one person from running up the bill. Nothing
# stopped everyone together: a hundred enthusiastic students in exam week was
# a bill with no top. This counts tokens for the whole app, per calendar day,
# in the database — so every worker sees the same number — and refuses kindly
# once the day's budget is spent. The budget is one number in the environment.
#
# Tokens, not calls: a photo of a dense page costs fifty times a one-line chat
# question, and a cap on calls would let the expensive kind through.
import logging
import os
from datetime import datetime, timezone

from fastapi import HTTPException, Request

import rate_limit
import relay
from sqlalchemy import Column, Date, Integer, text
from sqlalchemy.orm import Session

from db import Base

log = logging.getLogger("climby.usage")

# The budget is counted in Haiku 4.5 tokens: about $1 per million in, $5 per
# million out. Three million of them are $3 to $15 a day, whatever the mix.
# That is only true if a token of a dearer model counts for more than one (see
# WEIGHTS): until December 2026 every model counted the same, and what the
# advisor used was not counted at all, so a day at the limit could cost several
# times what it said here.
def _cap_from_env(default: int = 3_000_000) -> int:
    # A blank value (saved when "clearing" it in Render) or a stray character
    # must not stop the app from booting on the next deploy. A spend knob is
    # not worth an outage: fall back, say so once.
    raw = os.environ.get("AI_DAILY_TOKEN_CAP")
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip().replace("_", "").replace(",", ""))
    except ValueError:
        log.warning(f"AI_DAILY_TOKEN_CAP={raw!r} is not a number — using {default}")
        return default


DAILY_TOKEN_CAP = _cap_from_env()

# What one token of each family costs next to Haiku 4.5. Rounded up to the
# dearest model of the family, so a model change errs towards stopping early.
WEIGHTS = {"haiku": 1, "sonnet": 2, "opus": 5, "fable": 10, "mythos": 10}
# A web search is $10 per thousand: one cent, the price of 10,000 tokens.
SEARCH_TOKENS = 10_000

# Messages between friends are checked by the AI before they are delivered. A
# busy day in ClimbAI must not stop two friends from writing to each other, so
# the check, which costs next to nothing, goes on a little past the limit.
MESSAGES_ROOM = 1.5

# What the student reads when the day's budget is spent. Not an error: the
# tutor is resting, and says when it is back.
CAP_MESSAGE = {
    "en": "ClimbAI has answered a lot of questions today and is taking a rest. It will be back tomorrow.",
    "bg": "ClimbAI отговори на много въпроси днес и си почива. Ще се върне утре.",
}


# The emergency brake: AI_OFF=1 on the server switches ClimbAI off for everyone.
# Everything else goes on working, the message check between friends included.
OFF_MESSAGE = {
    "en": "ClimbAI is switched off for now. Everything else in Climby works as usual.",
    "bg": "ClimbAI е изключен за момента. Всичко друго в Climby работи както обикновено.",
}

# 429, not 503. The app takes 502 to 504 for a sleeping server: it waits and
# sends the same request again, and the student looks at "waking up" before
# reading that ClimbAI is resting. Installed copies already show 429 at once.
REFUSED = 429


def switched_off() -> bool:
    return os.environ.get("AI_OFF", "").strip().lower() in {"1", "true", "yes", "on"}


class AiUsage(Base):
    """One row per calendar day (UTC). Created by create_all like any table."""
    __tablename__ = "ai_usage"
    day = Column(Date, primary_key=True)
    calls = Column(Integer, nullable=False, default=0, server_default="0")
    tokens = Column(Integer, nullable=False, default=0, server_default="0")


def _today():
    return datetime.now(timezone.utc).date()


# How often recording has failed since this worker started. The cap fails
# open by design — an answer is worth more than its receipt — but a guard on
# money that has quietly stopped counting must be visible somewhere, and
# stdout is not somewhere. /healthz shows it.
_record_failures = 0


def today(db: Session) -> dict:
    row = db.query(AiUsage).filter(AiUsage.day == _today()).first()
    return {"day": _today().isoformat(), "calls": row.calls if row else 0,
            "tokens": row.tokens if row else 0, "cap": DAILY_TOKEN_CAP,
            "record_failures": _record_failures, "off": switched_off()}


def guard(db: Session, lang: str, request: Request, bucket: str, user=None) -> None:
    """The switch, then the two brakes in the order that is right for them.

    The per-caller limit first: it is in memory and costs nothing, and it is
    what stands between a flood from one address and the database. Then the
    day's budget, which is a query. If the budget refuses, the hit the limit
    just recorded is given back — that call spent nothing.
    """
    if switched_off():
        rate_limit.forgive(request, bucket, user)
        raise HTTPException(REFUSED, OFF_MESSAGE.get(lang, OFF_MESSAGE["en"]))
    if DAILY_TOKEN_CAP <= 0:
        return
    try:
        check(db, lang)
    except HTTPException:
        rate_limit.forgive(request, bucket, user)
        raise


def check(db: Session, lang: str = "en", room: float = 1) -> None:
    """Refuse before spending, once the day's budget is gone. `room` lets a
    call that matters more than its price go on past it (MESSAGES_ROOM)."""
    if DAILY_TOKEN_CAP <= 0:
        return
    if today(db)["tokens"] >= DAILY_TOKEN_CAP * room:
        raise HTTPException(REFUSED, CAP_MESSAGE.get(lang, CAP_MESSAGE["en"]))


def _n(usage, field: str) -> int:
    value = getattr(usage, field, 0) if usage is not None else 0
    return int(value) if isinstance(value, (int, float)) else 0


def weight(model) -> int:
    name = str(model or "").lower()
    return next((w for family, w in WEIGHTS.items() if family in name), 1)


def _tokens(usage) -> int:
    """The fixed system prompt is cached, so on most questions the largest part
    of the input arrives as cache tokens. Writing the cache is charged like
    input (a little more); reading it costs about a tenth."""
    return (_n(usage, "input_tokens") + _n(usage, "output_tokens")
            + _n(usage, "cache_creation_input_tokens")
            + _n(usage, "cache_read_input_tokens") // 10)


def _advice(usage) -> list:
    """The advisor's own share of a call. The totals at the top of `usage` are
    the tutor's alone; each consultation is listed apart, under its own model,
    because it is billed at that model's price."""
    return [i for i in (getattr(usage, "iterations", None) or [])
            if getattr(i, "type", "") == "advisor_message"]


def _searches(usage) -> int:
    return _n(getattr(usage, "server_tool_use", None), "web_search_requests")


def billable_tokens(resp) -> int:
    """Everything the call is billed for, in Haiku 4.5 tokens: the tutor, the
    stronger model it consulted, and the web searches."""
    usage = getattr(resp, "usage", None)
    if usage is None:
        return 0
    return (_tokens(usage) * weight(getattr(resp, "model", None))
            + sum(_tokens(i) * weight(getattr(i, "model", None)) for i in _advice(usage))
            + _searches(usage) * SEARCH_TOKENS)


def record(db: Session, resp, share: int = 1) -> None:
    """Add this answer's tokens to the day. Atomic: workers race, rows don't.

    share: a model that costs a tenth of its family's weight passes 10.

    Runs after the paid call. If the database hiccups here the answer has
    already been bought; a bookkeeping failure must not turn it into a 500
    and throw it away. Best effort, logged.
    """
    try:
        _record(db, resp, share)
    except Exception as err:  # noqa: BLE001 — anything; the answer matters more
        global _record_failures
        _record_failures += 1
        db.rollback()
        log.warning(f"could not record tokens ({_record_failures} so far): {err!r}")


def record_stopped(db: Session, stream) -> None:
    """An answer the student stopped, or that broke off halfway.

    What was written until then is billed, but the final count comes with the
    last event, which never came. The input is known from the first one; the
    rest is estimated from what is there, a little high rather than low.
    """
    try:
        message = stream.current_message_snapshot
    except Exception:  # noqa: BLE001 — it ended before it began: nothing was bought
        return
    try:
        _add(db, _estimate(message))
        log.info(f"model={getattr(message, 'model', '?')} stop=stopped early counted={_estimate(message)}")
    except Exception as err:  # noqa: BLE001
        db.rollback()
        log.warning(f"could not record a stopped answer: {err!r}")


def _estimate(message) -> int:
    usage = getattr(message, "usage", None)
    written = sum(len(getattr(b, "text", None) or "") for b in message.content)
    used = [getattr(b, "name", "") for b in message.content if getattr(b, "type", "") == "server_tool_use"]
    read = _tokens(usage) - _n(usage, "output_tokens")
    # two characters a token: Bulgarian is close to that, English is cheaper
    total = (read + max(written // 2, _n(usage, "output_tokens"))) * weight(getattr(message, "model", None))
    # the advisor reads the whole conversation, without a cache, and writes up to its limit
    advice = (_n(usage, "input_tokens") + _n(usage, "cache_creation_input_tokens")
              + _n(usage, "cache_read_input_tokens") + relay.ADVISOR_MAX_TOKENS) * weight(relay.ADVISOR_MODEL)
    return total + used.count("advisor") * advice + used.count("web_search") * SEARCH_TOKENS


def _record(db: Session, resp, share: int) -> None:
    used = billable_tokens(resp) // share
    usage = getattr(resp, "usage", None)
    # One line per paid call: without it nobody can tell from production what a
    # day cost, whether the prompt cache is being hit, or how answers ended.
    log.info(f"model={getattr(resp, 'model', '?')} stop={getattr(resp, 'stop_reason', '?')} "
             f"in={_n(usage, 'input_tokens')} out={_n(usage, 'output_tokens')} "
             f"cache_write={_n(usage, 'cache_creation_input_tokens')} "
             f"cache_read={_n(usage, 'cache_read_input_tokens')} "
             f"advisor={sum(_tokens(i) for i in _advice(usage))} searches={_searches(usage)} counted={used}")
    _add(db, used)


def _add(db: Session, used: int) -> None:
    day = _today()
    # insert-if-missing, then a relative UPDATE, so two workers adding at the
    # same moment both land instead of one overwriting the other
    if db.query(AiUsage).filter(AiUsage.day == day).first() is None:
        try:
            db.add(AiUsage(day=day, calls=0, tokens=0))
            db.commit()
        except Exception:
            db.rollback()  # the other worker got there first; fine
    db.execute(text("UPDATE ai_usage SET calls = calls + 1, tokens = tokens + :n WHERE day = :d"),
               {"n": used, "d": day})
    db.commit()
