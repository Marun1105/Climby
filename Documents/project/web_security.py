# web_security.py — who may call the API from a browser, and the headers every
# response carries (SEC-09, SEC-20).
import logging
import os
import re

log = logging.getLogger("climby.web")

# The desktop app loads its pages from app://climby and Chromium sends that as
# the Origin (checked with Electron 43 and the app's own scheme settings).
# Any other site a child has open could otherwise spend ClimbAI calls and send
# emails in the child's name. "null" (file:// pages, sandboxed frames) is
# never allowed.
APP_ORIGIN = "app://climby"


def is_production() -> bool:
    return bool(os.environ.get("RENDER")) or os.environ.get("CLIMBY_ENV") == "production"


def allowed_origins() -> list[str]:
    extra = [o.strip() for o in os.environ.get("CORS_EXTRA_ORIGINS", "").split(",")]
    return [APP_ORIGIN] + [o for o in extra if o and o != "null" and o != "*"]


def allowed_origin_regex() -> str | None:
    # Development only: the frontend on a local port (python -m http.server).
    if is_production():
        return None
    return r"http://(localhost|127\.0\.0\.1)(:\d+)?"


def origin_allowed(origin: str) -> bool:
    if origin in allowed_origins():
        return True
    pattern = allowed_origin_regex()
    return bool(pattern and re.fullmatch(pattern, origin))


_SECURITY_HEADERS = [
    (b"strict-transport-security", b"max-age=31536000; includeSubDomains"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
    (b"content-security-policy", b"frame-ancestors 'none'"),
]


class SecurityHeadersMiddleware:
    """Adds the headers above to every response, without replacing any a
    route set itself. A response to a signed-in request is also marked
    no-store, so a shared computer's cache keeps no one's answers or data.
    Rejected origins are logged, once each per process, so a client that
    stops working shows up in Render's logs."""

    def __init__(self, app):
        self.app = app
        self._logged: set[str] = set()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_headers = dict(scope.get("headers") or [])
        signed_in = b"authorization" in request_headers
        origin = request_headers.get(b"origin", b"").decode("latin-1")
        if origin and origin not in self._logged and not origin_allowed(origin) \
                and not _same_origin(origin, request_headers):
            self._logged.add(origin)
            log.warning("CORS: refused origin %s", origin[:100])

        async def with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                present = {name.lower() for name, _ in headers}
                for name, value in _SECURITY_HEADERS:
                    if name not in present:
                        headers.append((name, value))
                if signed_in and b"cache-control" not in present:
                    headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, with_headers)


def _same_origin(origin: str, request_headers: dict) -> bool:
    host = request_headers.get(b"host", b"").decode("latin-1")
    return bool(host) and origin.split("://", 1)[-1] == host
