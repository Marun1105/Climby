# test_smoke.py — бързи тестове, които хващат счупени основни пътища след промяна.
# Не викат Anthropic API: всичко, което би струвало пари, е подменено (monkeypatch).
#
# Пускане:  python -m pytest test_smoke.py -q
from datetime import date  # noqa: E402
import os
import tempfile

import pytest

# Базата трябва да е временна ОЩЕ преди да се внесе server.py — иначе тестовете
# биха писали в истинския climby.db.
_tmp_db = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp_db}"
os.environ["JWT_SECRET"] = "test-secret"
os.environ["TRUSTED_PROXY_HOPS"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

import email_service  # noqa: E402
import planner  # noqa: E402
import rate_limit  # noqa: E402
import server  # noqa: E402
from conftest import admin_stats  # noqa: E402

client = TestClient(server.app)


@pytest.fixture(autouse=True)
def _signed_in_by_default(request):
    """ClimbAI answers only signed-in students (decision 8). A guest is a
    request with headers={"Authorization": ""}."""
    from conftest import ask_as_a_student
    yield from ask_as_a_student(client, request)


@pytest.fixture(autouse=True)
def _clear_rate_limits():
    rate_limit._hits.clear()
    yield
    rate_limit._hits.clear()


def _made_hours_ago(email, hours=6):
    """A session cannot be longer than the account is old (focus_sessions.py)."""
    from datetime import datetime, timedelta, timezone
    from db import SessionLocal
    from models import User
    db = SessionLocal()
    db.query(User).filter(User.email == email).update(
        {User.created_at: datetime.now(timezone.utc) - timedelta(hours=hours)})
    db.commit(); db.close()


def _register_and_login(email="smoke@example.com", password="testpass123", role=None, phone_verified=True):
    client.post("/auth/register", json={"accept_terms": True, 
        "display_name": "Smoke", "email": email,
        "phone": "+1555" + str(sum(map(ord, email)) % 10_000_000).zfill(7),
        "password": password,
    })
    # кодът се хешира в базата, затова го маркираме като потвърден директно
    from db import SessionLocal
    from models import User

    db = SessionLocal()
    user = db.query(User).filter(User.email == email).first()
    user.is_email_verified = True
    # PRI-03: a student of 16, who needs no parent's yes for ClimbAI
    user.birth_year, user.birth_month = date.today().year - 16, 1
    user.is_phone_verified = phone_verified
    if role:
        user.role = role
    db.commit()
    db.close()

    res = client.post("/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_health():
    assert client.get("/").json() == {"status": "ok"}


def test_plan_with_no_tasks_skips_the_model():
    # празният списък трябва да върне готов текст, без да вика Anthropic
    res = client.post("/plan", json={"tasks": [], "lang": "bg"})
    assert res.status_code == 200
    assert "Няма чакащи задачи" in res.json()["advice"]

    res_en = client.post("/plan", json={"tasks": [], "lang": "en"})
    assert "no pending tasks" in res_en.json()["advice"]


def test_login_requires_verified_email():
    client.post("/auth/register", json={"accept_terms": True, 
        "display_name": "Unverified", "email": "unverified@example.com",
        "phone": "+15550000001", "password": "testpass123",
    })
    res = client.post("/auth/login", json={"email": "unverified@example.com", "password": "testpass123"})
    assert res.status_code == 403


def test_wrong_password_rejected():
    headers = _register_and_login("wrongpass@example.com")
    assert headers  # регистрацията мина
    res = client.post("/auth/login", json={"email": "wrongpass@example.com", "password": "notmypassword"})
    assert res.status_code == 401


def test_tasks_crud_and_isolation():
    alice = _register_and_login("alice@example.com")
    bob = _register_and_login("bob@example.com")

    created = client.post("/tasks", json={"text": "Задача 1", "subject": "Математика"}, headers=alice)
    assert created.status_code == 200
    task_id = created.json()["id"]

    assert len(client.get("/tasks", headers=alice).json()) == 1
    # чужда задача не се вижда и не може да се пипа
    assert client.get("/tasks", headers=bob).json() == []
    assert client.patch(f"/tasks/{task_id}", json={"done": True}, headers=bob).status_code == 404
    assert client.delete(f"/tasks/{task_id}", headers=bob).status_code == 404

    done = client.patch(f"/tasks/{task_id}", json={"done": True}, headers=alice)
    assert done.status_code == 200 and done.json()["done"] is True
    assert done.json()["completed_at"] is not None

    assert client.delete(f"/tasks/{task_id}", headers=alice).status_code == 200
    assert client.get("/tasks", headers=alice).json() == []


def test_protected_endpoints_require_auth():
    for method, path in [("get", "/tasks"), ("get", "/scans"), ("get", "/focus")]:
        assert getattr(client, method)(path, headers={"Authorization": ""}).status_code == 401


def test_focus_session_roundtrip_and_short_filter():
    headers = _register_and_login("focus@example.com")
    _made_hours_ago("focus@example.com")
    assert client.post("/focus", json={"duration_seconds": 1500, "focus_pct": 80}, headers=headers).status_code == 200
    # под минута не бива да влиза в статистиката
    assert client.post("/focus", json={"duration_seconds": 20}, headers=headers).status_code == 200

    listed = client.get("/focus", headers=headers).json()
    assert [s["duration_seconds"] for s in listed] == [1500]


def test_ask_saves_scan_history_for_logged_in_user(monkeypatch):
    headers = _register_and_login("scan@example.com")

    class _Block:
        type = "text"
        text = "Ето обяснението."

    class _Resp:
        content = [_Block()]

    monkeypatch.setattr(server.client.messages, "create", lambda **kwargs: _Resp())
    monkeypatch.setattr(server.client.beta.messages, "create", lambda **kwargs: _Resp())

    res = client.post("/ask", json={"images": [], "question": "Какво е това?", "lang": "bg"}, headers=headers)
    assert res.status_code == 200 and res.json()["answer"] == "Ето обяснението."

    scans = client.get("/scans", headers=headers).json()
    assert len(scans) == 1
    assert scans[0]["question"] == "Какво е това?"
    assert client.delete(f"/scans/{scans[0]['id']}", headers=headers).status_code == 200
    assert client.get("/scans", headers=headers).json() == []


def _scan_count(question: str) -> int:
    from db import SessionLocal
    from models import ScanHistory

    db = SessionLocal()
    n = db.query(ScanHistory).filter(ScanHistory.question == question).count()
    db.close()
    return n


def _stub_anthropic(monkeypatch, text="Отговор."):
    class _Block:
        type = "text"

    _Block.text = text

    class _Resp:
        content = [_Block()]

    monkeypatch.setattr(server.client.messages, "create", lambda **kwargs: _Resp())
    monkeypatch.setattr(server.client.beta.messages, "create", lambda **kwargs: _Resp())


def test_a_guest_gets_no_answer_and_nothing_is_saved(monkeypatch):
    """Decision 8: guests have no ClimbAI. The app shows them a sign-in button;
    the server refuses before anything reaches the model."""
    _stub_anthropic(monkeypatch, "Отговор за гост.")
    res = client.post("/ask", json={"images": [], "question": "Гост въпрос", "lang": "bg"}, headers={"Authorization": ""})
    assert res.status_code == 401
    assert _scan_count("Гост въпрос") == 0
    for path, body in (("/read", {"images": ["x"], "question": "q"}), ("/plan/split", {"text": "Read ch. 4"}),
                       ("/plan", {"tasks": [{"text": "Maths"}]})):
        assert client.post(path, json=body, headers={"Authorization": ""}).status_code in (401, 422), path


def test_ask_while_logged_in_is_saved(monkeypatch):
    # Ако клиентът пропусне да прати токена, отговорът пак идва — но историята
    # остава празна завинаги и никой не забелязва. Затова се проверява изрично.
    headers = _register_and_login("scan-save@example.com")
    _stub_anthropic(monkeypatch, "Отговор за влязъл ученик.")
    res = client.post(
        "/ask",
        json={"images": [], "question": "Записан въпрос", "lang": "bg"},
        headers=headers,
    )
    assert res.status_code == 200
    assert _scan_count("Записан въпрос") == 1

    listed = client.get("/scans", headers=headers)
    assert listed.status_code == 200
    assert any(s["question"] == "Записан въпрос" for s in listed.json())


def test_oversized_inputs_are_rejected_cleanly(monkeypatch):
    # Всичко тук връщаше 500: passlib пада над 4096 байта, а /ask и /plan нямаха
    # таван изобщо и се плащаха на Anthropic.
    called = []
    monkeypatch.setattr(server.client.messages, "create", lambda **kw: called.append(1))
    monkeypatch.setattr(server.client.beta.messages, "create", lambda **kw: called.append(1))

    res = client.post("/auth/register", json={"accept_terms": True, 
        "display_name": "X", "email": "big@example.com",
        "phone": "+15550000002", "password": "a" * 5000,
    })
    assert res.status_code == 422, res.text

    res = client.post("/ask", json={"images": ["x"] * 40, "question": "Здрасти", "lang": "bg"})
    assert res.status_code == 422, res.text

    res = client.post("/ask", json={"images": [], "question": "п" * 9000, "lang": "bg"})
    assert res.status_code == 422, res.text

    res = client.post("/plan", json={"tasks": [{"text": "т"} for _ in range(200)], "lang": "bg"})
    assert res.status_code == 422, res.text

    assert not called, "отхвърлена заявка не бива да стига до Anthropic"


def test_register_accepts_optional_username_and_phone():
    res = client.post("/auth/register", json={"accept_terms": True, 
        "display_name": "С име", "username": "marto.11", "email": "named@example.com",
        "phone": "+359 888 000 111", "password": "testpass123",
    })
    assert res.status_code == 200, res.text

    from db import SessionLocal
    from models import User
    db = SessionLocal()
    u = db.query(User).filter(User.email == "named@example.com").first()
    # интервалите се махат при записа, за да не минава един номер за два
    assert (u.username, u.phone) == ("marto.11", "+359888000111")
    db.close()

    # заето име
    dup = client.post("/auth/register", json={"accept_terms": True, 
        "display_name": "Друг", "username": "marto.11",
        "email": "other@example.com", "phone": "+359888000222", "password": "testpass123",
    })
    assert dup.status_code == 400

    # невалидно име и невалиден телефон не стигат до базата
    for bad in ({"username": "a b!"}, {"phone": "не-е-телефон"}):
        res = client.post("/auth/register", json={"accept_terms": True, 
            "display_name": "Х", "email": "bad@example.com",
            "phone": "+359888000333", "password": "testpass123", **bad,
        })
        assert res.status_code == 422, (bad, res.text)


def test_registration_needs_neither_phone_nor_username():
    res = client.post("/auth/register", json={"accept_terms": True, 
        "display_name": "Без", "email": "plain@example.com", "password": "testpass123",
    })
    assert res.status_code == 200, res.text
    res = client.post("/auth/register", json={"accept_terms": True, 
        "display_name": "С", "email": "plain-phone@example.com",
        "phone": "+15550000004", "password": "testpass123",
    })
    assert res.status_code == 200, res.text
    from db import SessionLocal
    from models import User
    db = SessionLocal()
    u = db.query(User).filter(User.email == "plain@example.com").first()
    assert u.username is None and u.phone is None
    assert db.query(User).filter(User.email == "plain-phone@example.com").first().phone == "+15550000004"
    db.close()


def test_login_is_rate_limited(monkeypatch):
    import auth
    monkeypatch.setattr(auth, "SIGN_INS_PER_15_MIN", 20)
    _register_and_login("brute@example.com", "testpass123")
    for _ in range(19):
        client.post("/auth/login", json={"email": "brute@example.com", "password": "wrong"})
    blocked = client.post("/auth/login", json={"email": "brute@example.com", "password": "wrong"})
    assert blocked.status_code == 429


def test_password_reset_flow_and_rate_limit(monkeypatch):
    import email_service

    _register_and_login("reset@example.com", "testpass123")

    sent = []
    monkeypatch.setattr(email_service, "send_reset_email", lambda to, code: sent.append(code))

    res = client.post("/auth/forgot-password", json={"channel": "email", "contact": "reset@example.com"})
    assert res.status_code == 200
    assert len(sent) == 1
    code = sent[0]

    # грешен код не сменя паролата
    bad = client.post("/auth/reset-password", json={
        "channel": "email", "contact": "reset@example.com", "code": "000000", "new_password": "hacked123",
    })
    assert bad.status_code == 400
    assert client.post("/auth/login", json={"email": "reset@example.com", "password": "testpass123"}).status_code == 200

    ok = client.post("/auth/reset-password", json={
        "channel": "email", "contact": "reset@example.com", "code": code, "new_password": "newpass123",
    })
    assert ok.status_code == 200, ok.text
    assert client.post("/auth/login", json={"email": "reset@example.com", "password": "newpass123"}).status_code == 200
    # кодът е за еднократна употреба
    again = client.post("/auth/reset-password", json={
        "channel": "email", "contact": "reset@example.com", "code": code, "new_password": "third123",
    })
    assert again.status_code == 400


def test_reset_password_is_rate_limited(monkeypatch):
    import auth
    monkeypatch.setattr(auth, "CODE_TRIES_PER_HOUR", 10)
    # 6-цифрен код + без лимит = акаунтът се взима с търпение и скрипт
    for _ in range(10):
        client.post("/auth/reset-password", json={
            "channel": "email", "contact": "nobody@example.com", "code": "123456", "new_password": "whatever123",
        })
    blocked = client.post("/auth/reset-password", json={
        "channel": "email", "contact": "nobody@example.com", "code": "123456", "new_password": "whatever123",
    })
    assert blocked.status_code == 429


def test_split_parses_json_array(monkeypatch):
    class _Block:
        type = "text"
        text = '["Стъпка 1", "Стъпка 2", "Стъпка 3"]'

    class _Resp:
        content = [_Block()]

    monkeypatch.setattr(planner.client.messages, "create", lambda **kwargs: _Resp())
    res = client.post("/plan/split", json={"text": "Голяма задача", "lang": "bg"})
    assert res.status_code == 200
    assert res.json()["steps"] == ["Стъпка 1", "Стъпка 2", "Стъпка 3"]


def test_split_tolerates_markdown_fence(monkeypatch):
    class _Block:
        type = "text"
        text = '```json\n["А", "Б"]\n```'

    class _Resp:
        content = [_Block()]

    monkeypatch.setattr(planner.client.messages, "create", lambda **kwargs: _Resp())
    res = client.post("/plan/split", json={"text": "Задача", "lang": "bg"})
    assert res.status_code == 200 and res.json()["steps"] == ["А", "Б"]


def test_split_rejects_empty_text():
    assert client.post("/plan/split", json={"text": "   ", "lang": "bg"}).status_code == 400


def test_register_is_rate_limited(monkeypatch):
    import auth
    monkeypatch.setattr(auth, "REGISTER_PER_HOUR", 5)
    for i in range(5):
        res = client.post("/auth/register", json={"accept_terms": True, 
            "display_name": f"RL{i}", "email": f"rl{i}@example.com",
            "phone": "+1555" + str(i).zfill(7), "password": "testpass123",
        })
        assert res.status_code == 200, res.text
    blocked = client.post("/auth/register", json={"accept_terms": True, 
        "display_name": "RL6", "email": "rl6@example.com",
        "phone": "+15550000006", "password": "testpass123",
    })
    assert blocked.status_code == 429


def test_rate_limiter_ignores_spoofed_forwarded_for(monkeypatch):
    # с 1 доверено прокси истинският адрес е най-отдясно; лявата част е под контрол на клиента
    monkeypatch.setattr(rate_limit, "TRUSTED_PROXY_HOPS", 1)

    class _Req:
        def __init__(self, xff, host="10.0.0.1"):
            self.headers = {"x-forwarded-for": xff}
            self.client = type("C", (), {"host": host})()

    assert rate_limit._client_key(_Req("1.1.1.1, 203.0.113.9")) == "203.0.113.9"
    assert rate_limit._client_key(_Req("evil, other, 203.0.113.9")) == "203.0.113.9"


def test_family_invite_link_and_progress():
    student = _register_and_login("kid@example.com")
    parent = _register_and_login("mum@example.com", role="parent")
    _made_hours_ago("kid@example.com")

    # ученикът има малко активност, за да има какво да види родителят
    t1 = client.post("/tasks", json={"text": "Готова задача"}, headers=student).json()
    client.patch(f"/tasks/{t1['id']}", json={"done": True}, headers=student)
    client.post("/tasks", json={"text": "Чакаща задача"}, headers=student)
    client.post("/focus", json={"duration_seconds": 1800, "focus_pct": 90}, headers=student)

    code = client.post("/family/invite", headers=student).json()["code"]
    assert len(code) == 6

    assert client.post("/family/link", json={"code": code}, headers=parent).status_code == 200

    students = client.get("/family/students", headers=parent).json()
    assert len(students) == 1
    s = students[0]
    assert s["display_name"] == "Smoke"
    assert s["tasks_done"] == 1 and s["tasks_pending"] == 1
    assert s["focus_minutes_7d"] == 30
    assert s["focus_streak_days"] == 1
    assert s["focus_days_7d"] == 1

    # ученикът вижда кой го следи и може да прекъсне връзката
    parents = client.get("/family/parents", headers=student).json()
    assert len(parents) == 1
    assert client.delete(f"/family/parents/{parents[0]['parent_id']}", headers=student).status_code == 200
    assert client.get("/family/students", headers=parent).json() == []


def test_family_code_cannot_be_reused_or_self_linked():
    student = _register_and_login("kid2@example.com")
    parent = _register_and_login("dad@example.com", role="parent")
    other = _register_and_login("stranger@example.com", role="parent")

    code = client.post("/family/invite", headers=student).json()["code"]
    # собственият код не върши работа за самия ученик (студентът изобщо не е родител)
    assert client.post("/family/link", json={"code": code}, headers=student).status_code == 403
    assert client.post("/family/link", json={"code": code}, headers=parent).status_code == 200
    # веднъж използван, кодът е мъртъв — трети човек не може да се закачи с него
    assert client.post("/family/link", json={"code": code}, headers=other).status_code == 400
    assert client.post("/family/link", json={"code": "ZZZZZZ"}, headers=other).status_code == 400


def test_parent_sees_only_aggregates_not_content():
    """Родителят получава числа, но никога текста на задачите или въпросите."""
    student = _register_and_login("kid3@example.com")
    parent = _register_and_login("parent3@example.com", role="parent")
    client.post("/tasks", json={"text": "ТАЙНА ЗАДАЧА"}, headers=student)

    code = client.post("/family/invite", headers=student).json()["code"]
    client.post("/family/link", json={"code": code}, headers=parent)

    body = client.get("/family/students", headers=parent).text
    assert "ТАЙНА ЗАДАЧА" not in body
    # и не може да чете чеклиста/историята на ученика през обикновените ендпойнти
    assert client.get("/tasks", headers=parent).json() == []
    assert client.get("/scans", headers=parent).json() == []


def test_only_a_parent_account_with_a_confirmed_email_can_link():
    """A classmate's account must not become a child's parent: the role has to
    be parent and the email confirmed. No SMS step: SMS is not set up, and it
    left every parent unable to link. (Approving Friends asks more; see
    test_crew.)"""
    student = _register_and_login("kid4@example.com")
    classmate = _register_and_login("classmate4@example.com")
    unconfirmed = _register_and_login("parent4-unconfirmed@example.com", role="parent", phone_verified=False)
    parent = _register_and_login("parent4@example.com", role="parent", phone_verified=False)

    from db import SessionLocal
    from models import User
    db = SessionLocal()
    db.query(User).filter(User.email == "parent4-unconfirmed@example.com").update({User.is_email_verified: False})
    db.commit(); db.close()

    code = client.post("/family/invite", headers=student).json()["code"]
    res = client.post("/family/link", json={"code": code}, headers=classmate)
    assert res.status_code == 403 and res.json()["detail"] == {"needs": "parent"}
    res = client.post("/family/link", json={"code": code}, headers=unconfirmed)
    assert res.status_code == 403 and res.json()["detail"] == {"needs": "email"}
    # neither attempt used the code up, and a parent without a phone links fine
    assert client.post("/family/link", json={"code": code}, headers=parent).status_code == 200


def test_family_endpoints_require_auth():
    guest = {"Authorization": ""}
    assert client.post("/family/invite", headers=guest).status_code == 401
    assert client.get("/family/students", headers=guest).status_code == 401
    assert client.post("/family/link", json={"code": "ABC123"}, headers=guest).status_code == 401


def test_password_minimum_length():
    res = client.post("/auth/register", json={"accept_terms": True, 
        "display_name": "Short", "email": "short@example.com",
        "phone": "+15550000007", "password": "abc",
    })
    assert res.status_code == 422


def test_the_health_check_actually_touches_the_database():
    """Проверка, която не пипа базата, казва "жив съм" и когато нищо не работи.

    На 3 септември базата изтече. Приложението падаше при вдигане, а единственият
    адрес за проверка отговаряше само за процеса — така четири дни никой не
    разбра. Затова /healthz прави "SELECT 1" и си признава.
    """
    res = client.get("/healthz")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["db"] == "ok"


def test_a_dead_database_is_reported_as_such(monkeypatch):
    """503, а не 200 — инак наблюдателят отвън мълчи точно когато трябва да звъни."""
    def refuse():
        raise RuntimeError("базата е спряна")

    monkeypatch.setattr(server.engine, "connect", refuse)
    res = client.get("/healthz")
    assert res.status_code == 503
    assert res.json()["db"] == "down"
    # Причината остава в лога — адресът е публичен.
    assert "спряна" not in res.text


# --- email delivery ----------------------------------------------------------
#
# Sending is allowed to fail without failing the request — but it must never
# fail INVISIBLY. That combination is what let registration answer "check your
# email" to people nothing had ever been sent to.

def test_a_failing_mailer_does_not_fail_registration(monkeypatch):
    """The account exists by then. An error here would be a lie about the account."""
    def refuse(payload):
        raise RuntimeError("Resend is down")

    monkeypatch.setattr(email_service, "RESEND_API_KEY", "test-key")
    monkeypatch.setattr(email_service.resend.Emails, "send", refuse)
    res = client.post("/auth/register", json={"accept_terms": True, 
        "display_name": "Mail Test", "email": "mailfail@example.com",
        "phone": "+15550000008", "password": "testpass123",
    })
    assert res.status_code == 200


def test_a_failing_mailer_is_visible_from_outside(monkeypatch):
    """/healthz has to show it, or a silent mail outage looks like a healthy app."""
    monkeypatch.setattr(email_service, "_delivery",
                        {"sent": 0, "failed": 3, "last_error": "boom"})
    assert admin_stats(client)["email"] == "failing"
    # ...but email alone must not mark the service unhealthy: waking someone at
    # night for it teaches them to ignore the alarm that matters.
    assert client.get("/healthz").status_code == 200


def test_the_resend_sandbox_wall_is_named_for_what_it_is(monkeypatch, capsys):
    """The 403 that means "nobody but you can ever receive this".

    From onboarding@resend.dev Resend only delivers to the account owner. It is
    not a transient error and no retry clears it, so the log must say what to do
    rather than print a bare exception.
    """
    def refuse(payload):
        raise RuntimeError("403 You can only send testing emails to your own email address")

    monkeypatch.setattr(email_service, "RESEND_API_KEY", "test-key")
    monkeypatch.setattr(email_service.resend.Emails, "send", refuse)
    monkeypatch.setattr(email_service, "_delivery", {"sent": 0, "failed": 0, "last_error": None})

    email_service.send_verification_email("someone-else@example.com", "123456")

    said = capsys.readouterr().out
    assert "verified in Resend" in said
    assert "RESEND_FROM" in said
    assert email_service._delivery["failed"] == 1


# --- the tutor as a conversation ------------------------------------------------

def _turn(role, text):
    return server.Turn(role=role, text=text)


def test_a_first_question_carries_the_photos():
    msgs = server._build_messages(["/9j/x"], [], "What is this?")
    assert [m["role"] for m in msgs] == ["user"]
    kinds = [b["type"] for b in msgs[0]["content"]]
    assert kinds == ["image", "text"]


def test_photos_are_attached_once_to_the_first_student_turn_only():
    """The pages are the context of the whole conversation, not of every reply.

    Sending them again on each turn would multiply the cost of a lesson by its
    length, for nothing the model does not already know.
    """
    history = [_turn("user", "Задача 3?"), _turn("assistant", "Първо: какво се търси?"),
               _turn("user", "Периметърът."), _turn("assistant", "Точно. Коя формула?")]
    msgs = server._build_messages(["/9j/x"], history, "2a + 2b")
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant", "user"]
    image_turns = [i for i, m in enumerate(msgs) if any(b["type"] == "image" for b in m["content"])]
    assert image_turns == [0]
    assert msgs[-1]["content"] == [{"type": "text", "text": "2a + 2b"}]


def test_a_history_the_api_would_reject_is_repaired():
    """Strict alternation, opening with the student: the API refuses anything else.

    The client is not trusted to get it right — two student turns in a row are
    merged, and a history that opens with the assistant loses that turn.
    """
    history = [_turn("assistant", "stray"), _turn("user", "a"), _turn("user", "b"),
               _turn("assistant", "c")]
    msgs = server._build_messages([], history, "d")
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    assert [b["text"] for b in msgs[0]["content"]] == ["a", "b"]


def test_the_conversation_is_bounded():
    """Each reply resends the whole history to Anthropic; the cap is the bill."""
    too_long = [{"role": "user", "text": "x"}] * 13
    res = client.post("/ask", json={"images": [], "question": "q", "history": too_long})
    assert res.status_code == 422


def test_the_tutor_is_told_to_teach_not_tell():
    for lang in ("bg", "en"):
        prompt = server.SYSTEM[lang]
        # the ladder of hints and one-question-at-a-time are the two rules the
        # research is clearest about; their absence would be a regression
        assert ("Стълба от подсказки" in prompt) or ("ladder of hints" in prompt)
        assert ("Един въпрос наведнъж" in prompt) or ("One question at a time" in prompt)


def test_a_blank_turn_is_dropped_before_it_reaches_the_api():
    """An empty text block is a 400 from Anthropic, not a conversation."""
    history = [_turn("user", "a"), _turn("assistant", "   "), _turn("user", "b")]
    msgs = server._build_messages([], history, "c")
    # the blank assistant turn is gone, so "a", "b" and "c" merge into one student turn
    assert [m["role"] for m in msgs] == ["user"]
    assert [b["text"] for b in msgs[0]["content"]] == ["a", "b", "c"]


def test_an_empty_question_is_refused_before_the_api():
    res = client.post("/ask", json={"images": [], "question": "", "history": []})
    assert res.status_code == 422


def test_full_solutions_mode_changes_the_prompt_not_the_teaching():
    """A choice in Settings, sent per request. Both languages carry it."""
    for lang in ("bg", "en"):
        assert "step" in server.FULL_SOLUTIONS[lang].lower() or "стъпка" in server.FULL_SOLUTIONS[lang]
    res = client.post("/ask", json={"images": [], "question": "q", "history": [], "mode": "sideways"})
    assert res.status_code == 422, "only the two modes exist"


def test_a_session_cannot_be_longer_than_the_time_that_passed():
    """The minutes a parent sees come from this number. A request made by hand
    used to be able to claim a whole day from an account made a minute ago."""
    headers = _register_and_login("too-long@example.com")
    assert client.post("/focus", json={"duration_seconds": 80000}, headers=headers).status_code == 200
    listed = client.get("/focus", headers=headers).json()
    assert listed and listed[0]["duration_seconds"] <= 200


def test_healthz_counts_where_new_accounts_stop():
    """Four counts for the last week, and no way to tell an account from them."""
    data = admin_stats(client)
    funnel = data["funnel_7d"]
    assert set(funnel) == {"signed_up", "verified", "onboarded", "asked"}
    assert all(isinstance(v, int) for v in funnel.values())
    assert funnel["signed_up"] >= funnel["verified"] >= 0
    assert funnel["signed_up"] >= funnel["asked"]


def test_the_health_check_names_a_missing_setting_but_never_a_value(monkeypatch):
    """SEC-16: the monitor learns that JWT_SECRET is missing; nobody learns the key."""
    monkeypatch.setattr(server.security, "JWT_SECRET_FROM_ENV", True)
    assert client.get("/healthz").json()["config"] == "ok"
    monkeypatch.setattr(server.security, "JWT_SECRET_FROM_ENV", False)
    body = client.get("/healthz")
    assert body.status_code == 200 and body.json()["config"] == "missing: JWT_SECRET"
    assert server.security.JWT_SECRET not in body.text


def test_a_real_server_without_jwt_secret_refuses_to_start():
    """SEC-16: with DATABASE_URL set, a missing JWT_SECRET is fatal, not a warning."""
    import subprocess, sys
    env = {k: v for k, v in os.environ.items() if k != "JWT_SECRET"}
    env["DATABASE_URL"] = "sqlite:///./never-created.db"
    run = subprocess.run([sys.executable, "-c", "import security"], cwd=os.path.dirname(__file__) or ".",
                         env=env, capture_output=True, text=True)
    assert run.returncode != 0 and "JWT_SECRET is missing" in run.stderr
    # on someone's own machine (no DATABASE_URL) it still starts, with a warning
    env.pop("DATABASE_URL")
    assert subprocess.run([sys.executable, "-c", "import security"], cwd=os.path.dirname(__file__) or ".",
                          env=env, capture_output=True, text=True).returncode == 0


def test_the_public_health_check_shows_health_not_business_numbers():
    """SEC-21: spend, sign-ups and mail delivery are not for anyone with the address."""
    body = client.get("/healthz").json()
    assert set(body) == {"status", "db", "commit", "config"}


def test_admin_stats_needs_the_key(monkeypatch):
    assert client.get("/admin/stats").status_code == 404
    assert client.get("/admin/stats", headers={"X-Admin-Key": "wrong"}).status_code == 404
    assert set(admin_stats(client)) == {"ai_today", "funnel_7d", "email", "messages"}
    # a short key on the server switches the route off rather than inviting guesses
    monkeypatch.setenv("ADMIN_STATS_KEY", "short")
    assert client.get("/admin/stats", headers={"X-Admin-Key": "short"}).status_code == 404
    monkeypatch.delenv("ADMIN_STATS_KEY")
    assert client.get("/admin/stats", headers={"X-Admin-Key": ""}).status_code == 404


def test_days_studied_this_week_counts_distinct_days_in_the_last_seven():
    """UI-16: the parent's and teacher's homes say "on 3 days this week". Two
    sessions on one day are one day; a session eight days ago is not this week,
    though it still counts towards the streak's window."""
    from datetime import datetime, timedelta, timezone
    from db import SessionLocal
    from models import FocusSession, User
    import family
    _register_and_login("weekdays@example.com")
    db = SessionLocal()
    uid = db.query(User).filter(User.email == "weekdays@example.com").one().id
    noon = datetime.now(family.APP_TZ).replace(hour=12, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    for days_ago in (0, 0, 2, 5, 8):
        db.add(FocusSession(user_id=uid, duration_seconds=1200, presence_pct=90,
                            created_at=noon - timedelta(days=days_ago)))
    db.commit()
    numbers = family._progress_by_student(db, [uid])[uid]
    db.close()
    assert numbers["focus_days_7d"] == 3
