# client_errors.py — the app tells the server when it breaks (GAP-03).
#
# frontend/errors.js sends a script error's message, file and line here. The
# server writes one scrubbed log line and keeps nothing else: no table, no
# account, no address. So there is nothing to export, delete or keep for a
# set time, and the privacy policy's retention table needs no new row; the
# line ages out of Render's logs with everything else.
import logging
import re

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

import rate_limit

router = APIRouter(tags=["client-errors"])
log = logging.getLogger("climby.client")

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_LONG_NUMBER = re.compile(r"\+?\d[\d ()-]{6,}\d")
_TOKENISH = re.compile(r"[A-Za-z0-9_-]{24,}")
_URL = re.compile(r"\b(https?|app)://[^\s'\")]+")
_KINDS = {"error", "promise"}


def scrub(text: str, limit: int = 300) -> str:
    """No address, phone, code or link survives, whatever the browser put in
    the message (an error can quote the value that broke it)."""
    text = _URL.sub(lambda m: m.group(0).split("?")[0].split("#")[0], text or "")
    text = _EMAIL.sub("[email]", text)
    text = _LONG_NUMBER.sub("[number]", text)
    text = _TOKENISH.sub("[…]", text)
    return " ".join(text.split())[:limit]


class ClientError(BaseModel):
    kind: str = Field("error", max_length=10)
    message: str = Field(..., max_length=600)
    file: str = Field("", max_length=120)
    line: int = Field(0, ge=0, le=10_000_000)
    column: int = Field(0, ge=0, le=10_000_000)
    app_version: str = Field("", max_length=40)
    platform: str = Field("", max_length=40)
    view: str = Field("", max_length=40)


@router.post("/client-errors", status_code=204)
def client_error(body: ClientError, request: Request) -> Response:
    # One broken page can fire in a loop; a few reports tell all there is.
    rate_limit.enforce(request, "client-errors", max_calls=20, window_seconds=3600,
                       message="Too many error reports.")
    file = re.sub(r"[^A-Za-z0-9._-]", "", re.split(r"[?#]", body.file)[0].rsplit("/", 1)[-1])[:60]
    log.warning(
        "client %s: %s (%s:%d:%d) app=%s on=%s view=%s",
        body.kind if body.kind in _KINDS else "error",
        scrub(body.message),
        file or "?", body.line, body.column,
        scrub(body.app_version, 40), scrub(body.platform, 40),
        re.sub(r"[^a-z0-9-]", "", body.view.lower())[:30],
    )
    return Response(status_code=204)
