# test_web_security.py — the CORS allowlist (SEC-09) and response headers (SEC-20).
import os
import tempfile

_tmp_db = os.path.join(tempfile.mkdtemp(), "web.db")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp_db}"
os.environ.setdefault("JWT_SECRET", "test-secret-test-secret-test-secret")

from fastapi.testclient import TestClient  # noqa: E402

import server  # noqa: E402
import web_security  # noqa: E402

client = TestClient(server.app)

PREFLIGHT = {"Access-Control-Request-Method": "POST",
             "Access-Control-Request-Headers": "authorization,content-type"}


def test_the_desktop_app_may_call_the_api():
    res = client.options("/auth/login", headers={"Origin": "app://climby", **PREFLIGHT})
    assert res.status_code == 200
    assert res.headers["access-control-allow-origin"] == "app://climby"


def test_any_other_site_may_not():
    for origin in ("https://evil.example", "null", "app://climby.evil.example"):
        res = client.options("/auth/login", headers={"Origin": origin, **PREFLIGHT})
        assert res.status_code == 400, origin
        assert "access-control-allow-origin" not in res.headers
        plain = client.get("/healthz", headers={"Origin": origin})
        assert "access-control-allow-origin" not in plain.headers


def test_a_local_frontend_works_only_outside_production(monkeypatch):
    assert web_security.origin_allowed("http://localhost:5500")
    assert web_security.origin_allowed("http://127.0.0.1:5500")
    assert not web_security.origin_allowed("http://localhost.example.com")
    monkeypatch.setenv("RENDER", "true")
    assert web_security.allowed_origin_regex() is None
    assert not web_security.origin_allowed("http://localhost:5500")
    assert web_security.origin_allowed("app://climby")


def test_extra_origins_never_reopen_everything(monkeypatch):
    monkeypatch.setenv("CORS_EXTRA_ORIGINS", "https://climby.example, *, null")
    assert web_security.allowed_origins() == ["app://climby", "https://climby.example"]


def test_every_response_carries_the_security_headers():
    for res in (client.get("/healthz"), client.get("/no-such-page"),
                client.options("/auth/login", headers={"Origin": "https://evil.example", **PREFLIGHT})):
        assert res.headers["x-content-type-options"] == "nosniff"
        assert res.headers["referrer-policy"] == "no-referrer"
        assert res.headers["x-frame-options"] == "DENY"
        assert "frame-ancestors 'none'" in res.headers["content-security-policy"]
        assert res.headers["strict-transport-security"].startswith("max-age=")


def test_signed_in_answers_are_not_cached():
    res = client.get("/auth/me", headers={"Authorization": "Bearer nonsense"})
    assert res.headers["cache-control"] == "no-store"
    assert "no-store" not in client.get("/healthz").headers.get("cache-control", "")


def test_a_rejected_origin_is_logged_once(caplog):
    with caplog.at_level("WARNING", logger="climby.web"):
        for _ in range(3):
            client.get("/healthz", headers={"Origin": "https://once.example"})
    assert sum("once.example" in r.message for r in caplog.records) == 1
