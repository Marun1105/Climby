# test_usage.py — the ceiling on what the AI can cost in a day.
#
# Run:  python -m pytest test_usage.py -q
from datetime import date  # noqa: E402
import os
import tempfile

_tmp_db = os.path.join(tempfile.mkdtemp(), "usage.db")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp_db}"
os.environ["JWT_SECRET"] = "test-secret"
os.environ["TRUSTED_PROXY_HOPS"] = "0"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from conftest import admin_stats, phone_for_test_account  # noqa: E402
import rate_limit  # noqa: E402
import server  # noqa: E402
import usage  # noqa: E402
from db import SessionLocal  # noqa: E402

client = TestClient(server.app)


@pytest.fixture(autouse=True)
def _signed_in_by_default(request):
    """ClimbAI answers only signed-in students (decision 8). A guest is a
    request with headers={"Authorization": ""}."""
    from conftest import ask_as_a_student
    yield from ask_as_a_student(client, request)


class _Usage:
    input_tokens = 700
    output_tokens = 300


class _Block:
    type = "text"
    text = "Answer."


class _Resp:
    content = [_Block()]
    usage = _Usage()


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    rate_limit._hits.clear()
    db = SessionLocal()
    db.query(usage.AiUsage).delete()
    db.commit()
    db.close()
    monkeypatch.setattr(server.client.messages, "create", lambda **kwargs: _Resp())
    monkeypatch.setattr(server.client.beta.messages, "create", lambda **kwargs: _Resp())
    monkeypatch.setattr(usage, "DAILY_TOKEN_CAP", 3_000_000)
    yield


def _ask():
    return client.post("/ask", json={"images": [], "question": "What is 7x8?", "lang": "en"})


def test_every_answer_is_counted_in_tokens_not_calls():
    assert _ask().status_code == 200
    assert _ask().status_code == 200
    db = SessionLocal()
    today = usage.today(db)
    db.close()
    assert today["calls"] == 2
    assert today["tokens"] == 2000, "input and output tokens, both"


def test_the_cap_refuses_kindly_and_spends_nothing_more(monkeypatch):
    monkeypatch.setattr(usage, "DAILY_TOKEN_CAP", 1500)
    assert _ask().status_code == 200          # 1000 used, under the cap
    assert _ask().status_code == 200          # 2000 used — this call was allowed because we check before
    res = _ask()                              # now over: refused
    assert res.status_code == 429
    assert "taking a rest" in res.json()["detail"]
    db = SessionLocal()
    assert usage.today(db)["calls"] == 2, "the refused call spent nothing"
    db.close()


def test_the_refusal_speaks_the_students_language(monkeypatch):
    monkeypatch.setattr(usage, "DAILY_TOKEN_CAP", 1)
    _ask()
    res = client.post("/ask", json={"images": [], "question": "Колко е 7 по 8?", "lang": "bg"})
    assert res.status_code == 429
    assert "почива" in res.json()["detail"]


def test_the_planner_shares_the_same_budget(monkeypatch):
    monkeypatch.setattr(usage, "DAILY_TOKEN_CAP", 1)
    _ask()  # spends the day
    res = client.post("/plan", json={"tasks": [{"text": "Read chapter 3"}], "lang": "en"})
    assert res.status_code == 429


def test_a_cap_of_zero_means_no_cap(monkeypatch):
    monkeypatch.setattr(usage, "DAILY_TOKEN_CAP", 0)
    for _ in range(3):
        assert _ask().status_code == 200


def test_healthz_shows_the_days_spend():
    _ask()
    body = admin_stats(client)
    assert body["ai_today"]["calls"] == 1 and body["ai_today"]["tokens"] == 1000
    assert body["ai_today"]["cap"] == 3_000_000


def test_a_bad_cap_value_falls_back_instead_of_breaking_boot(monkeypatch):
    for bad in ("", "  ", "three million", "3_000_000 "):
        monkeypatch.setenv("AI_DAILY_TOKEN_CAP", bad)
        assert usage._cap_from_env() in (3_000_000,), bad
    monkeypatch.setenv("AI_DAILY_TOKEN_CAP", "1,500,000")
    assert usage._cap_from_env() == 1_500_000


def test_a_bookkeeping_failure_never_discards_a_bought_answer(monkeypatch):
    def boom(db, resp, share=1):
        raise RuntimeError("database hiccup")
    monkeypatch.setattr(usage, "_record", boom)
    res = _ask()
    assert res.status_code == 200 and res.json()["answer"] == "Answer."


def test_a_call_refused_for_budget_does_not_charge_the_hour(monkeypatch):
    monkeypatch.setattr(usage, "DAILY_TOKEN_CAP", 1)
    _ask()  # spends the day
    hits_before = sum(len(v) for k, v in rate_limit._hits.items() if k.startswith("ask:"))
    rows_before = rate_limit.count("ask")
    for _ in range(5):
        assert _ask().status_code == 429
    hits_after = sum(len(v) for k, v in rate_limit._hits.items() if k.startswith("ask:"))
    assert hits_after == hits_before, "refused-for-budget calls must not count against the hourly quota"
    assert rate_limit.count("ask") == rows_before, "nor against the shared one"


def test_the_brake_stays_in_front_of_the_database(monkeypatch):
    """A flood from one address is stopped in memory, not with a query each."""
    queries = []
    real_check = usage.check
    monkeypatch.setattr(usage, "check", lambda db, lang="en": (queries.append(1), real_check(db, lang))[1])
    for _ in range(30):            # a signed-in student's hour
        assert _ask().status_code == 200
    seen = len(queries)
    for _ in range(5):             # over quota: refused by the brake alone
        assert _ask().status_code == 429
    assert len(queries) == seen, "a rate-limited call must never reach the database"


def test_a_history_save_failure_never_discards_a_bought_answer(monkeypatch):
    import server as srv
    _, h = _signed_in()
    # break only the history write: patch ScanHistory to explode on construction
    monkeypatch.setattr(srv, "ScanHistory", lambda **kw: (_ for _ in ()).throw(RuntimeError("database hiccup")))
    res = client.post("/ask", json={"images": [], "question": "What is 7x8?", "lang": "en"}, headers=h)
    assert res.status_code == 200 and res.json()["answer"] == "Answer."


def test_recording_failures_are_visible_in_healthz(monkeypatch):
    def boom(db, resp, share=1):
        raise RuntimeError("database hiccup")
    monkeypatch.setattr(usage, "_record", boom)
    before = admin_stats(client)["ai_today"]["record_failures"]
    _ask()
    assert admin_stats(client)["ai_today"]["record_failures"] == before + 1


def _signed_in():
    email = "usage-user@example.com"
    client.post("/auth/register", json={"accept_terms": True, 
        "display_name": "U", "email": email, "phone": phone_for_test_account(email),
        "password": "testpass123",
    })
    from models import User
    db = SessionLocal()
    u = db.query(User).filter(User.email == email).first()
    u.is_email_verified = True
    # PRI-03: a student of 16, who needs no parent's yes for ClimbAI
    u.birth_year, u.birth_month = date.today().year - 16, 1
    u.is_phone_verified = True
    db.commit()
    uid = u.id
    db.close()
    rate_limit._hits.clear()
    res = client.post("/auth/login", json={"email": email, "password": "testpass123"})
    return uid, {"Authorization": f"Bearer {res.json()['token']}"}


def test_cached_tokens_are_counted_too():
    """The fixed system prompt is cached, so most of a question's input arrives
    as cache tokens. They used to be left out of the day's total entirely."""
    class U:
        input_tokens = 100
        output_tokens = 200
        cache_creation_input_tokens = 1000
        cache_read_input_tokens = 5000

    class R:
        usage = U()

    assert usage.billable_tokens(R()) == 100 + 200 + 1000 + 500


def test_an_empty_answer_is_an_error_not_a_blank_reply(monkeypatch):
    class Empty(_Resp):
        content = []
        stop_reason = "max_tokens"

    monkeypatch.setattr(server.client.beta.messages, "create", lambda **kw: Empty())
    res = client.post("/ask", json={"question": "What is a prime number?", "images": [], "lang": "en"})
    assert res.status_code == 502
    assert "ClimbAI" in res.json()["detail"]


class _U:
    """One usage record; whatever is not named is zero."""
    def __init__(self, **kw):
        self.input_tokens = self.output_tokens = 0
        self.__dict__.update(kw)


class _R:
    def __init__(self, model=None, **kw):
        self.model = model
        self.usage = _U(**kw)


def test_a_dearer_model_counts_for_more():
    """The budget is a sum of money written in Haiku 4.5 tokens. Sonnet costs
    twice that and Opus five times, and all three used to count the same."""
    assert usage.billable_tokens(_R("claude-haiku-4-5-20251001", input_tokens=100, output_tokens=50)) == 150
    assert usage.billable_tokens(_R("claude-sonnet-5-5", input_tokens=100, output_tokens=50)) == 300
    assert usage.billable_tokens(_R("claude-opus-5", input_tokens=100, output_tokens=50)) == 750
    for model in (server.TUTOR_MODEL, server.relay.READER_MODEL, server.relay.ADVISOR_MODEL):
        assert usage.weight(model) > 1, f"{model} is not priced"


def test_what_the_advisor_used_is_counted_at_its_own_price():
    """The totals at the top are the tutor's alone. The tutor's own steps are
    listed beside the advisor's and are already in those totals."""
    resp = _R("claude-sonnet-5-5", input_tokens=1000, output_tokens=500, iterations=[
        _U(type="message", model="claude-sonnet-5-5", input_tokens=600, output_tokens=100),
        _U(type="advisor_message", model="claude-opus-5", input_tokens=3000, output_tokens=2000),
        _U(type="message", model="claude-sonnet-5-5", input_tokens=400, output_tokens=400),
    ])
    assert usage.billable_tokens(resp) == 1500 * 2 + 5000 * 5


def test_a_web_search_is_counted():
    resp = _R("claude-sonnet-5-5", input_tokens=10, output_tokens=10, server_tool_use=_U(web_search_requests=2))
    assert usage.billable_tokens(resp) == 20 * 2 + 2 * usage.SEARCH_TOKENS


def test_the_switch_turns_climbai_off_everywhere(monkeypatch):
    """AI_OFF=1: nothing is asked of the model, by any of the routes that
    reach ClimbAI, and the refusal is not an answer the app would send again."""
    def bought(**kw):
        raise AssertionError("the model was called while switched off")
    monkeypatch.setattr(server.client.beta.messages, "create", bought)
    monkeypatch.setattr(server.reader_client.beta.messages, "create", bought)
    monkeypatch.setattr(server.planner.client.messages, "create", bought)
    monkeypatch.setattr(usage, "DAILY_TOKEN_CAP", 0)      # off means off, limit or no limit
    monkeypatch.setenv("AI_OFF", "1")
    jpeg = ("/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////"
            "////////////////////////////////////wgALCAABAAEBAREA/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgB"
            "AQABPxA=")
    for path, body in (("/ask", {"images": [], "question": "q"}), ("/read", {"images": [jpeg], "question": "q"}),
                       ("/plan", {"tasks": [{"text": "Read"}]}), ("/plan/split", {"text": "Read"})):
        res = client.post(path, json={**body, "lang": "en"})
        assert res.status_code == 429, path
        assert res.json()["detail"] == usage.OFF_MESSAGE["en"], path
    assert admin_stats(client)["ai_today"]["off"] is True


def test_the_switch_is_off_unless_someone_sets_it(monkeypatch):
    for value in ("", "0", "false", "no"):
        monkeypatch.setenv("AI_OFF", value)
        assert not usage.switched_off(), value
    for value in ("1", "true", " ON ", "yes"):
        monkeypatch.setenv("AI_OFF", value)
        assert usage.switched_off(), value
    monkeypatch.delenv("AI_OFF")
    assert not usage.switched_off()
    assert _ask().status_code == 200
