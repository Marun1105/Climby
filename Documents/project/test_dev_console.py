"""Exercise the console as a separate process, never against a real database."""
import os
from pathlib import Path
import queue
import re
import signal
import subprocess
import sys
import threading
import time

import httpx
import pytest


@pytest.fixture(scope="module")
def console(tmp_path_factory):
    project = Path(__file__).resolve().parent
    scratch = tmp_path_factory.mktemp("console-test")
    forbidden_db = scratch / "real.sqlite"
    env = os.environ.copy()
    env.update({
        "DATABASE_URL": f"sqlite:///{forbidden_db}",
        "JWT_SECRET": "real-secret-must-not-be-used",
        "ANTHROPIC_API_KEY": "real-key-must-not-be-used",
        "RESEND_API_KEY": "real-email-key-must-not-be-used",
        "TMPDIR": str(scratch),
        "TEMP": str(scratch),
        "TMP": str(scratch),
    })
    process = subprocess.Popen(
        [sys.executable, "-u", str(project / "dev_console" / "launcher.py")],
        cwd=project, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    lines = queue.Queue()

    def collect():
        for line in process.stdout:
            lines.put(line)

    threading.Thread(target=collect, daemon=True).start()
    output = []
    match = None
    deadline = time.monotonic() + 30
    try:
        while time.monotonic() < deadline and not match:
            try:
                line = lines.get(timeout=1)
            except queue.Empty:
                if process.poll() is not None:
                    break
                continue
            output.append(line)
            match = re.search(r"(http://127\.0\.0\.1:\d+)/#([\w-]+)", line)
        assert match, f"Console did not start: {''.join(output)}"
        origin, key = match.groups()
        headers = {"X-Console-Key": key, "Origin": origin}
        with httpx.Client(timeout=5, trust_env=False) as client:
            for _ in range(100):
                try:
                    status = client.get(origin + "/api/status", headers=headers)
                    if status.status_code == 200:
                        break
                except httpx.ConnectError:
                    time.sleep(.1)
            else:
                pytest.fail("Console did not become ready")
            yield client, origin, headers, status.json(), forbidden_db
    finally:
        if process.poll() is None:
            process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
                pytest.fail("Console did not shut down cleanly")
        assert process.returncode == 0, "Console exited with an error"
        assert not forbidden_db.exists(), "The console touched an externally configured database"
        assert not list(scratch.glob("climby-console-*")), "Temporary demo data was not cleaned up"


def test_console_authorization_and_demo_users(console):
    client, origin, headers, status, _ = console
    assert status["environment"] == "isolated-demo"
    assert client.get(origin + "/api/users").status_code == 401
    assert client.get(origin + "/api/users", headers={**headers, "Origin": "https://evil.example"}).status_code == 403
    assert client.get(origin + "/api/users", headers={**headers, "Host": "evil.example"}).status_code == 400
    assert client.post(origin + "/api/preview-session/missing", headers={"X-Console-Key": headers["X-Console-Key"]}).status_code == 403
    response = client.get(origin + "/api/users", headers=headers)
    assert response.status_code == 200
    users = response.json()
    assert {user["role"] for user in users} == {"student", "parent", "teacher"}
    assert all(set(user) == {"id", "name", "email", "role", "created_at"} for user in users)


def test_preview_is_offline_and_uses_actual_demo_backend(console):
    client, origin, headers, status, _ = console
    preview = status["preview_origin"]
    html = client.get(preview + "/")
    assert html.status_code == 200
    assert "preview-bridge.js" in html.text
    policy = html.headers["content-security-policy"]
    assert "frame-ancestors " + origin in policy
    assert "worker-src 'none'" in policy
    assert "my-project-0gyk.onrender.com" not in policy
    config = client.get(preview + "/config.js").text
    backend = re.search(r"http://127\.0\.0\.1:\d+", config).group()
    assert "my-project-0gyk.onrender.com" not in config
    assert client.get(preview + "/", headers={"Host": "evil.example"}).status_code == 400
    assert client.get(backend + "/tasks", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post(backend + "/ask", headers={"Origin": preview}).status_code == 503
    user = next(u for u in client.get(origin + "/api/users", headers=headers).json() if u["role"] == "student")
    login = client.post(origin + "/api/preview-session/" + user["id"], headers=headers)
    assert login.status_code == 200
    auth = {"Authorization": "Bearer " + login.json()["token"], "Origin": preview}
    tasks = client.get(backend + "/tasks", headers=auth)
    assert tasks.status_code == 200
    assert any(task["text"] == "Practice fractions" for task in tasks.json())
    assert client.post(origin + "/api/preview-session/not-found", headers=headers).status_code == 404


def test_inspector_and_metrics_follow_demo_data(console):
    client, origin, headers, status, _ = console
    assert client.get(origin + "/api/metrics").status_code == 401
    assert client.get(origin + "/api/users/missing", headers=headers).status_code == 404
    users = client.get(origin + "/api/users", headers=headers).json()
    student = next(user for user in users if user["role"] == "student")
    parent = next(user for user in users if user["role"] == "parent")
    teacher = next(user for user in users if user["role"] == "teacher")
    details_url = origin + "/api/users/" + student["id"]
    assert client.get(details_url, headers={**headers, "Origin": "https://evil.example"}).status_code == 403
    student_details = client.get(details_url, headers=headers).json()
    assert student_details["tasks"] == 2
    assert student_details["focus_seconds"] == 1500
    assert student_details["family_links"] == 1
    assert student_details["classes_joined"] == 1
    assert "password_hash" not in student_details and "phone" not in student_details
    assert client.get(origin + "/api/users/" + parent["id"], headers=headers).json()["family_links"] == 1
    assert client.get(origin + "/api/users/" + teacher["id"], headers=headers).json()["classes_owned"] == 1
    before = client.get(origin + "/api/metrics", headers=headers).json()
    assert before == {"users": 3, "tasks": 2, "completed_tasks": 0, "focus_seconds": 1500,
                      "focus_sessions": 1, "classes": 1, "family_links": 1}

    preview = status["preview_origin"]
    config = client.get(preview + "/config.js").text
    backend = re.search(r"http://127\.0\.0\.1:\d+", config).group()
    token = client.post(origin + "/api/preview-session/" + student["id"], headers=headers).json()["token"]
    auth = {"Authorization": "Bearer " + token, "Origin": preview}
    created = client.post(backend + "/tasks", headers=auth, json={"text": "Demo task"})
    assert created.status_code == 200
    task_url = backend + "/tasks/" + created.json()["id"]
    try:
        assert client.patch(task_url, headers=auth, json={"done": True}).status_code == 200
        after = client.get(origin + "/api/metrics", headers=headers).json()
        details = client.get(details_url, headers=headers).json()
        assert (after["tasks"], after["completed_tasks"]) == (3, 1)
        assert (details["tasks"], details["completed_tasks"]) == (3, 1)
    finally:
        assert client.delete(task_url, headers=auth).status_code == 200


def test_process_refuses_outbound_connections():
    project = Path(__file__).resolve().parent
    code = """
import os
from pathlib import Path
import socket
from dev_console.launcher import lock_environment
lock_environment(Path("demo.sqlite"))
assert os.environ["ANTHROPIC_API_KEY"] == "offline-demo-not-a-real-key"
assert "RESEND_API_KEY" not in os.environ
for operation in (
    lambda: socket.getaddrinfo("example.com", 443),
    lambda: socket.socket().connect(("127.0.0.1", 1)),
    lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("127.0.0.1", 1)),
):
    try:
        operation()
    except OSError as exc:
        assert "Network access is disabled" in str(exc)
    else:
        raise AssertionError("Outbound operation was allowed")
"""
    env = {**os.environ, "RESEND_API_KEY": "real-email-key-must-not-be-used"}
    result = subprocess.run([sys.executable, "-c", code], cwd=project, env=env,
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
