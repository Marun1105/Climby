# test_logs.py — the server's log lines, and the app's error reports (GAP-03).
#
# Run:  python -m pytest test_logs.py -q
import json
import logging
import os
import tempfile

_tmp_db = os.path.join(tempfile.mkdtemp(), "logs.db")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp_db}"
os.environ["JWT_SECRET"] = "test-secret"
os.environ["TRUSTED_PROXY_HOPS"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

import client_errors  # noqa: E402
import logs  # noqa: E402
import rate_limit  # noqa: E402
import server  # noqa: E402

client = TestClient(server.app)


def _json_lines(text):
    return [json.loads(line) for line in text.splitlines() if line.startswith("{")]


def test_every_response_names_its_request_and_the_log_line_carries_it(capsys):
    res = client.get("/auth/username-check", params={"username": "someone.new"})
    rid = res.headers["x-request-id"]
    assert len(rid) == 16
    access = [l for l in _json_lines(capsys.readouterr().out) if l.get("path") == "/auth/username-check"]
    assert access and access[-1]["request_id"] == rid and access[-1]["status"] == 200
    assert access[-1]["method"] == "GET" and isinstance(access[-1]["ms"], int)
    # the query string never reaches the log
    assert "someone.new" not in json.dumps(access)


def test_a_sensible_request_id_from_the_caller_is_kept_and_an_odd_one_replaced():
    assert client.get("/healthz", headers={"X-Request-ID": "retry-1234abcd"}).headers["x-request-id"] == "retry-1234abcd"
    odd = client.get("/healthz", headers={"X-Request-ID": "<script>"}).headers["x-request-id"]
    assert odd != "<script>" and len(odd) == 16


def test_secrets_in_a_path_are_masked_and_record_ids_are_not():
    assert logs.safe_path("/p/AbCdEfGhIjKlMnOpQrStUv") == "/p/…"
    assert logs.safe_path("/parent-check/off/x7Yk2_aB9-qwertyuiopas") == "/parent-check/off/…"
    uid = "0f8fad5b-d9cb-469f-a165-70867728950e"
    assert logs.safe_path(f"/tasks/{uid}") == f"/tasks/{uid}"
    assert logs.safe_path("/auth/login") == "/auth/login"
    # who writes to whom is not for the log, however short the name is
    assert logs.safe_path("/messages/with/mira") == "/messages/with/…"
    assert logs.safe_path("/messages/with/mira/read") == "/messages/with/…/read"


def test_the_keep_awake_ping_writes_no_access_line(capsys):
    capsys.readouterr()
    client.get("/healthz")
    assert not [l for l in _json_lines(capsys.readouterr().out) if l.get("path") == "/healthz"]


def test_a_line_is_json_with_the_level_and_the_error(capsys):
    capsys.readouterr()
    try:
        raise ValueError("boom")
    except ValueError:
        logging.getLogger("climby.test").exception("it broke")
    line = _json_lines(capsys.readouterr().out)[-1]
    assert line["level"] == "ERROR" and line["logger"] == "climby.test" and line["msg"] == "it broke"
    assert "ValueError: boom" in line["exc"]


def test_an_app_error_report_becomes_one_scrubbed_line(capsys):
    rate_limit._hits.clear()
    capsys.readouterr()
    res = client.post("/client-errors", json={
        "kind": "error",
        "message": "Cannot read 'x' of undefined for mila@example.com at https://climby.app/x?c=SECRETCODE123 +359 888 123 456",
        "file": "https://my-project/frontend/chat.js?v=3", "line": 120, "column": 7,
        "app_version": "web v71", "platform": "Windows, browser", "view": "tutor<b>",
    })
    assert res.status_code == 204
    line = [l for l in _json_lines(capsys.readouterr().out) if l["logger"] == "climby.client"][-1]
    msg = line["msg"]
    assert "chat.js:120:7" in msg and "view=tutorb" in msg and "app=web v71" in msg
    for leak in ("mila@example.com", "SECRETCODE123", "888 123 456", "?c=", "<b>"):
        assert leak not in msg, leak


def test_error_reports_are_limited():
    rate_limit._hits.clear()
    codes = [client.post("/client-errors", json={"message": f"e{i}"}).status_code for i in range(22)]
    assert codes.count(204) == 20 and codes[-1] == 429


def test_the_scrubber_keeps_an_ordinary_message_readable():
    assert client_errors.scrub("TypeError: t is not a function") == "TypeError: t is not a function"
