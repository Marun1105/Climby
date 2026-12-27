# conftest.py — no test ever reaches the real Anthropic API.
#
# server.py calls load_dotenv() at import, and the project's .env holds a real
# key. So a test that forgot to stub the client did not fail: it made a real,
# billed call, slowly, and passed or failed on whatever the model happened to
# say. With every new call site that got more likely, not less.
#
# Two guards. The key is replaced before anything imports the SDK —
# load_dotenv does not override a variable that is already set. And every
# create() on the SDK raises unless the test stubbed it; a test that patches
# `server.client.messages.create` (an instance attribute) still wins over this
# class-level default, so existing stubs keep working.
import os
import hashlib

os.environ["ANTHROPIC_API_KEY"] = "sk-test-never-real"
os.environ.setdefault("ADMIN_STATS_KEY", "test-admin-key-test-admin-key")

# GAP-05: the same suite on Postgres. Each test file points DATABASE_URL at a
# SQLite file of its own before importing the app, but the engine is made once,
# by whoever imports db.py first. With CLIMBY_TEST_DATABASE_URL set, that is
# this file, so every test runs against that (empty, throwaway) Postgres
# database instead. CI's "tests on Postgres" job sets it; nothing else does.
_PG = os.environ.get("CLIMBY_TEST_DATABASE_URL")
if _PG:
    # Only a database named for it: the suite creates and deletes rows freely.
    assert _PG.rsplit("/", 1)[-1].split("?")[0].startswith("climby_test"), (
        "CLIMBY_TEST_DATABASE_URL must name a throwaway database whose name starts with climby_test"
    )
    os.environ["DATABASE_URL"] = _PG
    import db  # noqa: E402,F401  (binds the engine to Postgres now)
    import models  # noqa: E402
    models.Base.metadata.create_all(bind=db.engine)

import pytest  # noqa: E402


def phone_for_test_account(email: str) -> str:
    """Give every test account a stable, distinct phone for required-SMS flows."""
    number = int.from_bytes(hashlib.sha256(email.lower().encode()).digest()[:8], "big") % 10_000_000_000
    return f"+1{number:010d}"


class UnstubbedAnthropicCall(RuntimeError):
    pass


def _refuse(*_args, **_kwargs):
    raise UnstubbedAnthropicCall(
        "a test reached the Anthropic API without stubbing it — "
        "patch the create() or stream() it calls"
    )


@pytest.fixture(autouse=True, scope="module")
def _fresh_postgres_per_file():
    """With SQLite every test file gets its own new database file; on the
    shared Postgres database each file starts from empty tables instead, so
    two files that both sign up kid@example.com don't meet."""
    if _PG:
        import db
        import models
        from sqlalchemy import text
        names = ", ".join(f'"{t.name}"' for t in models.Base.metadata.sorted_tables)
        with db.engine.begin() as conn:
            conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture(autouse=True)
def _no_background_sweep(monkeypatch):
    """The daily retention sweep runs in a thread on the first request; in a
    test it would race the test's own database writes. test_retention.py
    calls retention.sweep() directly instead."""
    import retention
    monkeypatch.setattr(retention, "_last_started", float("inf"))
    yield


@pytest.fixture(autouse=True)
def _no_real_model_calls(monkeypatch):
    import anthropic.resources.messages.messages as plain
    import anthropic.resources.beta.messages.messages as beta
    monkeypatch.setattr(plain.Messages, "create", _refuse)
    monkeypatch.setattr(beta.Messages, "create", _refuse)
    monkeypatch.setattr(plain.Messages, "stream", _refuse)
    monkeypatch.setattr(beta.Messages, "stream", _refuse)
    yield


def student_headers(email: str) -> dict:
    """A signed-in student of 16, made straight in the database.

    ClimbAI answers only signed-in accounts (decision 8), and only students
    whose age is known (PRI-03). Tests about the tutor itself use this so
    they don't each repeat sign-up, email check and the age question.
    """
    from datetime import date, datetime, timezone
    import security
    from db import SessionLocal
    from models import User
    db = SessionLocal()
    user = db.query(User).filter(User.email == email).first()
    if user is None:
        user = User(display_name="Student", email=email, role="student", is_email_verified=True,
                    birth_year=date.today().year - 16, birth_month=1,
                    terms_accepted_at=datetime.now(timezone.utc))
        db.add(user)
        db.commit()
    token = security.create_access_token(user.id, user.token_version)
    db.close()
    return {"Authorization": f"Bearer {token}"}


def ask_as_a_student(client, request):
    """Autouse body for test files about the tutor: every request from
    `client` is signed in unless it sends its own Authorization header.
    A guest is asked for with headers={"Authorization": ""}."""
    name = "".join(ch if ch.isalnum() else "-" for ch in request.node.name)[:60]
    client.headers.update(student_headers(f"{name}@tutor.test"))
    yield
    client.headers.pop("Authorization", None)


def admin_stats(client) -> dict:
    """What the owner sees at /admin/stats (SEC-21)."""
    res = client.get("/admin/stats", headers={"X-Admin-Key": os.environ["ADMIN_STATS_KEY"]})
    assert res.status_code == 200, res.text
    return res.json()
