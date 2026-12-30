# logs.py — one JSON line per log record, each tagged with the request it
# belongs to (GAP-03). Render keeps stdout for a week and can search it; a
# line like {"level":"ERROR","request_id":"…","msg":"[ask] tutor call failed…"}
# is findable, and the request id is also in the response's X-Request-ID
# header, so a user's "it said something went wrong" can be matched to it.
#
# What never goes in a log line: query strings (the parent-check link token,
# the Google sign-in code), request bodies, Authorization headers. The access
# line below is written here instead of by uvicorn for that reason.
import contextvars
import json
import logging
import os
import re
import secrets
import sys
import time
import traceback
from datetime import datetime, timezone

_request_id: contextvars.ContextVar[str] = contextvars.ContextVar("climby_request_id", default="-")

# A caller may send its own id (a retry, a proxy); anything odd is replaced.
_GOOD_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")

log = logging.getLogger("climby.http")


# Some links carry their secret in the path itself (/p/{secret}, the phone
# pairing link, the parent-check link and its off switch). Any long random-
# looking part of a path is masked; record ids (UUIDs) and short words stay.
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_SECRETISH = re.compile(r"^[A-Za-z0-9_-]{16,}$")


# /messages/with/{username}: who writes to whom is nobody's business here.
_CHAT_WITH = re.compile(r"^(/messages/with/)[^/]+")


def safe_path(path: str) -> str:
    path = _CHAT_WITH.sub(r"\1…", path)
    parts = [("…" if _SECRETISH.match(p) and not _UUID.match(p) else p) for p in path.split("/")]
    return "/".join(parts)[:200]


def request_id() -> str:
    return _request_id.get()


class _Stdout(logging.StreamHandler):
    """Writes to whatever sys.stdout is at the time, not the one at start-up,
    so pytest's capture still sees the lines."""

    @property
    def stream(self):
        return sys.stdout

    @stream.setter
    def stream(self, _value):
        pass


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": getattr(record, "request_id", None) or _request_id.get(),
        }
        for key in ("method", "path", "status", "ms"):
            if hasattr(record, key):
                line[key] = getattr(record, key)
        if record.exc_info:
            line["exc"] = "".join(traceback.format_exception(*record.exc_info))[-4000:]
        return json.dumps(line, ensure_ascii=False)


_configured = False


def setup() -> None:
    """Called once when server.py is imported (Render's start command lives in
    its dashboard, so uvicorn flags can't be relied on). Every logger that
    already exists keeps working; they all go through this one handler."""
    global _configured
    if _configured:
        return
    _configured = True
    handler = _Stdout()
    if os.environ.get("CLIMBY_LOG_FORMAT", "json") == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(os.environ.get("LOG_LEVEL", "INFO").upper())
    # uvicorn's own lines go through the same handler; its access line is
    # replaced by ours, which leaves the query string out.
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers = []
        logging.getLogger(name).propagate = True
    logging.getLogger("uvicorn.access").disabled = True
    # Libraries that log every HTTP call they make (Resend, Anthropic, Google)
    # would put addresses and tokens in URLs into the log.
    for name in ("httpx", "httpcore", "urllib3"):
        logging.getLogger(name).setLevel(logging.WARNING)


class RequestIdMiddleware:
    """Gives every request an id, puts it on the response, and writes one
    access line: method, path (no query string), status, milliseconds."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        sent = dict(scope.get("headers") or []).get(b"x-request-id", b"").decode("latin-1")
        rid = sent if _GOOD_ID.match(sent) else secrets.token_hex(8)
        token = _request_id.set(rid)
        started = time.perf_counter()
        status = {"code": 500}

        async def tagged(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                message.setdefault("headers", [])
                message["headers"] = list(message["headers"]) + [(b"x-request-id", rid.encode())]
            await send(message)

        try:
            await self.app(scope, receive, tagged)
        except Exception:
            # Logged here, while the request id is still set; Starlette then
            # answers 500 as before.
            log.exception("unhandled error in %s %s", scope.get("method"), safe_path(scope.get("path", "")))
            raise
        finally:
            path = safe_path(scope.get("path", ""))
            if path != "/healthz":     # the keep-awake ping every 10 minutes
                log.info("%s %s %s", scope.get("method"), path, status["code"],
                         extra={"method": scope.get("method"), "path": path,
                                "status": status["code"],
                                "ms": round((time.perf_counter() - started) * 1000)})
            _request_id.reset(token)
