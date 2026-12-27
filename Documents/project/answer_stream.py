# answer_stream.py — an answer shown while it is being written.
#
# /ask with "stream": true answers in Server-Sent Events, one JSON object each:
#
#   {"type": "status", "stage": "think" | "check" | "search"}   what is happening now
#   {"type": "help"}                                           show the children's helpline
#   {"type": "text", "text": "…"}                              the next piece of the answer
#   {"type": "reset"}                                          forget the pieces so far
#   {"type": "done", …}                                        what /ask returns without "stream"
#   {"type": "error", "detail": "…"}                           it did not work
#
# "done" is the answer. The pieces before it are the same words early, so the
# student has something to read; the app draws the final version from "done".
#
# Two things the finished answer never shows must not flash past here either:
# the climby- blocks meant for the app, and what the model says to itself before
# it consults the advisor or searches. Gate holds both back.
import json
import logging
import re

import anyio
from starlette.concurrency import iterate_in_threadpool, run_in_threadpool
from starlette.responses import StreamingResponse

log = logging.getLogger("climby.live")

# The fence, as the model was asked to write it — and as it sometimes writes it
# anyway: with or without a language tag it invented, and occasionally unclosed
# because the answer ran into the token ceiling mid-block.
_MARKED_BLOCK = re.compile(
    r"\n?```[ \t]*climby-(?P<tag>[a-z-]+)[ \t]*\r?\n(?P<body>.*?)(?:```|\Z)",
    re.DOTALL | re.IGNORECASE,
)

# The end of the text so far that may still turn out to be the start of one:
# a backtick or two, or an opening fence whose word can still become "climby-…".
# The white space before it waits as well; the block takes it along.
_MAYBE_BLOCK = re.compile(
    r"\s*(?:(?<!`)`{1,2}|```[ \t]*(?:c|cl|cli|clim|climb|climby|climby-[a-z-]*[ \t]*\r?)?)\Z|\s+\Z",
    re.IGNORECASE,
)


def strip_marked_blocks(answer: str):
    """Take every climby- block out of the answer.

    Returns (clean answer, {tag: raw body}). Always called, for every answer on
    every screen. Whether any block is then read is a separate decision — but an
    answer carrying a fenced lump of JSON must never reach a student, however it
    got there, and that must not depend on remembering to add each new marker to
    a list.
    """
    found = {}

    def take(match):
        found.setdefault(match.group("tag").lower(), match.group("body"))
        return ""

    clean = _MARKED_BLOCK.sub(take, answer).strip()
    return clean, found


class Gate:
    """Decides how much of the text so far the student may already see."""

    # Before it uses a tool the model may say so ("let me check the method").
    # Such a line is short, so the first words of every stretch of text wait
    # until it is clear that an answer has begun. About a second of writing.
    FIRST = 160

    def __init__(self):
        self.raw = ""
        self.shown = ""
        self.help = False       # the block that asks for the children's helpline

    def feed(self, piece: str) -> str:
        """Takes the next piece of the model's text; returns what to show now."""
        self.raw += piece
        clean = _MARKED_BLOCK.sub(self._drop, self.raw).lstrip()
        if not self.shown and len(clean) < self.FIRST:
            return ""
        clean = clean[:_end(clean)]
        if not clean.startswith(self.shown):
            return ""           # cannot happen while blocks are only ever removed whole
        new = clean[len(self.shown):]
        self.shown = clean
        return new

    def _drop(self, match) -> str:
        self.help = self.help or match.group("tag").lower() == "help"
        return ""

    def restart(self) -> bool:
        """The text so far was not the answer. True if any of it was shown."""
        had = bool(self.shown)
        self.raw = self.shown = ""
        return had


def _end(text: str) -> int:
    tail = _MAYBE_BLOCK.search(text)
    return tail.start() if tail else len(text)


def _event(kind: str, **data) -> str:
    return f"data: {json.dumps({'type': kind, **data}, ensure_ascii=False)}\n\n"


_STAGE = {"advisor": "check", "web_search": "search"}


def _steps(gate: Gate, event):
    """What one event of the model's stream means for the student."""
    kind = getattr(event, "type", "")
    if kind == "content_block_start":
        block = event.content_block
        if block.type == "server_tool_use":
            if gate.restart():
                yield _event("reset")
            yield _event("status", stage=_STAGE.get(block.name, "think"))
        elif block.type.endswith("_tool_result"):
            yield _event("status", stage="think")
    elif kind == "content_block_delta" and event.delta.type == "text_delta":
        new = gate.feed(event.delta.text)
        if new:
            yield _event("text", text=new)


def _events(open_stream, finish, stopped, trouble):
    gate = Gate()
    stream = resp = None
    finished = student_left = told = False
    try:
        yield _event("status", stage="think")
        with open_stream() as stream:
            for event in stream:
                yield from _steps(gate, event)
                if gate.help and not told:
                    told = True
                    yield _event("help")
            resp = stream.get_final_message()
        finished = True
        yield _event("done", **finish(resp))
    except GeneratorExit:
        student_left = True
        raise
    except Exception as err:  # noqa: BLE001 — the status line is long gone; the reason goes in-band
        # A broken connection leaves words worth keeping. A finished message
        # that is not an answer (a refusal) does not.
        if resp is not None and gate.restart():
            yield _event("reset")
        yield _event("error", detail=trouble(err))
    finally:
        if not finished and stream is not None:
            # Not kept after a cry for help either (see server._keep).
            stopped(stream, gate.shown if student_left and not gate.help else "")


class LiveAnswer(StreamingResponse):
    """Runs one answer and, if the student stops it or closes the app, stops the
    model too: the connection to it is closed, so no more is written or billed.

    open_stream() starts the model and returns the SDK's stream manager.
    finish(message) turns the finished message into what /ask returns.
    stopped(stream, shown) is called when it ended early; `shown` is what the
        student had read, or "" when there is nothing worth keeping.
    trouble(error) gives the sentence the student reads.
    """

    def __init__(self, open_stream, finish, stopped, trouble, headers=None):
        self._events = _events(open_stream, finish, stopped, trouble)
        super().__init__(iterate_in_threadpool(self._events), media_type="text/event-stream", headers={
            # Every hop is told to pass the pieces on as they come: a proxy that
            # collects or compresses them turns this back into one long wait.
            "Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no", **(headers or {})})

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            # Not left to the garbage collector: until this runs the model goes
            # on writing. In a thread, because closing also writes to the database.
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(self._events.close)
