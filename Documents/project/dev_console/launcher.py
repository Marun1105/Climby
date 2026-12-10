"""Run the developer console and a disposable, offline Climby preview."""
import asyncio
from contextlib import nullcontext
import hmac
import os
from pathlib import Path
import secrets
import signal
import socket
import sys
import tempfile

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
import uvicorn

PROJECT = Path(__file__).resolve().parent.parent
CONSOLE = Path(__file__).resolve().parent
FRONTEND = PROJECT / "frontend"


def refuse_network(*_args, **_kwargs):
    raise OSError("Network access is disabled in the isolated developer preview")


def lock_environment(database):
    """Do this before importing any application module, including dotenv."""
    # Windows OpenSSL/DLL loading needs the ordinary OS variables; drop anything secret-looking.
    secret_parts = ("KEY", "SECRET", "TOKEN", "PASS", "CRED", "URL", "URI", "DATABASE", "DSN",
                    "AUTH", "SID", "TWILIO", "RESEND", "ANTHROPIC", "GOOGLE", "SMTP", "GITHUB")
    keep = {k: v for k, v in os.environ.items()
            if not any(part in k.upper() for part in secret_parts)}
    os.environ.clear()
    home = str(database.parent)  # fake home so no real credentials/config are read
    os.environ.update({
        "HOME": home,
        "USERPROFILE": home,
        "APPDATA": home,
        "LOCALAPPDATA": home,
        "DATABASE_URL": f"sqlite:///{database.as_posix()}",
        "JWT_SECRET": secrets.token_urlsafe(48),
        "ANTHROPIC_API_KEY": "offline-demo-not-a-real-key",
        "PYTHON_DOTENV_DISABLED": "1",
    })
    socket.socket.connect = refuse_network
    socket.socket.connect_ex = refuse_network
    socket.socket.sendto = refuse_network
    if hasattr(socket.socket, "sendmsg"):
        socket.socket.sendmsg = refuse_network
    socket.create_connection = refuse_network
    socket.getaddrinfo = refuse_network
    socket.gethostbyname = refuse_network
    socket.gethostbyname_ex = refuse_network
    socket.gethostbyaddr = refuse_network


def listen():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(128)
    sock.setblocking(False)
    return sock


def make_apps(console_port, preview_port, backend_port, key):
    import security
    from db import SessionLocal
    from sqlalchemy import func, or_
    from models import Classroom, ClassroomMember, FamilyLink, FocusSession, Task, User
    from schemas import UserOut
    from server import app as climby

    console_origin = f"http://127.0.0.1:{console_port}"
    preview_origin = f"http://127.0.0.1:{preview_port}"
    backend_origin = f"http://127.0.0.1:{backend_port}"
    console = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    preview = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    backend = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    def secure(app, host, allowed_origin=None):
        @app.middleware("http")
        async def boundary(request, call_next):
            if request.headers.get("host") != host:
                return PlainTextResponse("Invalid host", status_code=400)
            origin = request.headers.get("origin")
            if origin and origin != allowed_origin:
                return PlainTextResponse("Invalid origin", status_code=403)
            response = await call_next(request)
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "no-referrer"
            return response

    secure(console, f"127.0.0.1:{console_port}", console_origin)
    secure(preview, f"127.0.0.1:{preview_port}", preview_origin)
    secure(backend, f"127.0.0.1:{backend_port}", preview_origin)

    @console.middleware("http")
    async def authorize(request, call_next):
        if request.url.path.startswith("/api/"):
            provided = request.headers.get("x-console-key", "")
            if not provided.isascii() or not hmac.compare_digest(provided, key):
                return JSONResponse({"detail": "Console authorization required"}, status_code=401)
            origin = request.headers.get("origin")
            if origin != console_origin and not (origin is None and request.method == "GET"):
                return JSONResponse({"detail": "Invalid origin"}, status_code=403)
        return await call_next(request)

    @console.middleware("http")
    async def console_policy(request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; base-uri 'none'; "
            f"frame-src {preview_origin}; frame-ancestors 'none'"
        )
        return response

    @console.get("/")
    def console_index():
        return FileResponse(CONSOLE / "index.html")

    @console.get("/api/status")
    def status():
        return {"preview_origin": preview_origin, "environment": "isolated-demo"}

    @console.get("/api/users")
    def users():
        with SessionLocal() as db:
            rows = db.query(User).order_by(User.role, User.display_name).all()
            return [{"id": u.id, "name": u.display_name, "email": u.email,
                     "role": u.role, "created_at": u.created_at} for u in rows]

    @console.get("/api/metrics")
    def metrics():
        with SessionLocal() as db:
            return {
                "users": db.query(User).count(),
                "tasks": db.query(Task).count(),
                "completed_tasks": db.query(Task).filter(Task.done.is_(True)).count(),
                "focus_seconds": db.query(func.coalesce(func.sum(FocusSession.duration_seconds), 0)).scalar(),
                "focus_sessions": db.query(FocusSession).count(),
                "classes": db.query(Classroom).count(),
                "family_links": db.query(FamilyLink).count(),
            }

    @console.get("/api/users/{user_id}")
    def user_details(user_id: str):
        with SessionLocal() as db:
            user = db.get(User, user_id)
            if user is None:
                return JSONResponse({"detail": "Demo user not found"}, status_code=404)
            return {
                "id": user.id, "name": user.display_name, "email": user.email,
                "role": user.role, "created_at": user.created_at,
                "email_verified": user.is_email_verified,
                "tasks": db.query(Task).filter(Task.user_id == user_id).count(),
                "completed_tasks": db.query(Task).filter(
                    Task.user_id == user_id, Task.done.is_(True)).count(),
                "focus_sessions": db.query(FocusSession).filter(FocusSession.user_id == user_id).count(),
                "focus_seconds": db.query(func.coalesce(func.sum(FocusSession.duration_seconds), 0)).filter(
                    FocusSession.user_id == user_id).scalar(),
                "family_links": db.query(FamilyLink).filter(
                    or_(FamilyLink.parent_user_id == user_id, FamilyLink.student_user_id == user_id)).count(),
                "classes_owned": db.query(Classroom).filter(Classroom.teacher_user_id == user_id).count(),
                "classes_joined": db.query(ClassroomMember).filter(ClassroomMember.student_user_id == user_id).count(),
            }

    @console.post("/api/preview-session/{user_id}")
    def preview_session(user_id: str):
        with SessionLocal() as db:
            user = db.get(User, user_id)
            if user is None:
                return JSONResponse({"detail": "Demo user not found"}, status_code=404)
            return {"token": security.create_access_token(user.id, user.token_version),
                    "user": UserOut.model_validate(user).model_dump(mode="json")}

    @console.get("/assets/inter.woff2")
    def inter():
        return FileResponse(FRONTEND / "fonts" / "inter-latin-wght-normal.woff2")

    console.mount("/assets", StaticFiles(directory=CONSOLE / "assets"), name="assets")

    @preview.middleware("http")
    async def preview_policy(request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-eval' "
            "'sha256-yfXRsbPogFlz+YLz1I3RWkDSvR3u2cHzHXT8Qem/wCU=' "
            "'sha256-cDK2thzqj8AxFRV87i8J5i6yXlNd0J1NnTzfShUyqkQ='; "
            "style-src 'self' 'unsafe-inline'; font-src 'self'; "
            "img-src 'self' data: blob:; media-src 'self' blob:; "
            f"connect-src 'self' data: {backend_origin}; "
            "worker-src 'none'; child-src 'none'; object-src 'none'; "
            f"base-uri 'self'; form-action 'self'; frame-ancestors {console_origin}"
        )
        return response

    @preview.get("/")
    def preview_index():
        html = (FRONTEND / "index.html").read_text(encoding="utf-8")
        html = html.replace("http://127.0.0.1:8000", backend_origin)
        html = html.replace("</body>", '<script src="/preview-bridge.js"></script></body>')
        return HTMLResponse(html)

    @preview.get("/config.js")
    def config():
        return PlainTextResponse(f"window.CLIMBY_BACKEND = '{backend_origin}';",
                                 media_type="application/javascript")

    @preview.get("/preview-bridge.js")
    def bridge():
        source = (CONSOLE / "preview-bridge.js").read_text(encoding="utf-8")
        return PlainTextResponse(source.replace("__CONSOLE_ORIGIN__", console_origin),
                                 media_type="application/javascript")

    preview.mount("/", StaticFiles(directory=FRONTEND), name="frontend")

    @backend.middleware("http")
    async def offline_services(request, call_next):
        path = request.url.path
        blocked = ("/ask", "/read", "/ai", "/planner", "/tts", "/papers",
                   "/auth/google", "/auth/register", "/auth/forgot-password",
                   "/auth/reset-password", "/auth/resend", "/auth/verify",
                   "/auth/phone", "/devices")
        if request.method != "OPTIONS" and any(
            path == prefix or path.startswith(prefix + "/") for prefix in blocked
        ):
            return JSONResponse({"detail": "Unavailable in the offline demo"},
                                status_code=503, headers={
                                    "Access-Control-Allow-Origin": preview_origin,
                                    "Access-Control-Allow-Headers": "*",
                                    "Access-Control-Allow-Methods": "*",
                                })
        return await call_next(request)

    backend.mount("/", climby)
    return console, preview, backend


def seed_demo():
    from datetime import date, timedelta
    from db import SessionLocal
    from models import FocusSession, Task, User, FamilyLink, Classroom, ClassroomMember

    with SessionLocal() as db:
        student = User(display_name="Mira Student", email="student@climbydemo.bg",
                       role="student", is_email_verified=True, is_phone_verified=True, grade=7)
        parent = User(display_name="Alex Parent", email="parent@climbydemo.bg",
                      role="parent", is_email_verified=True, is_phone_verified=True)
        teacher = User(display_name="Sam Teacher", email="teacher@climbydemo.bg",
                       role="teacher", is_email_verified=True, is_phone_verified=True)
        db.add_all([student, parent, teacher])
        db.flush()
        db.add_all([
            Task(user_id=student.id, text="Practice fractions", subject="Math",
                 deadline=date.today() + timedelta(days=1), done=False),
            Task(user_id=student.id, text="Read chapter 3", subject="Literature",
                 deadline=date.today() + timedelta(days=3), done=False),
            FocusSession(user_id=student.id, duration_seconds=1500, presence_pct=80),
            FamilyLink(parent_user_id=parent.id, student_user_id=student.id),
        ])
        classroom = Classroom(teacher_user_id=teacher.id, name="Demo class", join_code="DEMO77")
        db.add(classroom)
        db.flush()
        db.add(ClassroomMember(classroom_id=classroom.id, student_user_id=student.id))
        db.commit()


async def serve(apps, sockets):
    class LocalServer(uvicorn.Server):
        def capture_signals(self):
            return nullcontext()

    servers = [LocalServer(uvicorn.Config(app, log_level="warning", access_log=False,
                                          lifespan="on")) for app in apps]
    loop = asyncio.get_running_loop()
    stopped = asyncio.Event()
    previous = {}
    for sig in (signal.SIGINT, signal.SIGTERM):
        previous[sig] = signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stopped.set))
    tasks = [asyncio.create_task(server.serve(sockets=[sock]))
             for server, sock in zip(servers, sockets)]
    stop_task = asyncio.create_task(stopped.wait())
    try:
        done, _ = await asyncio.wait([*tasks, stop_task], return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            if task is not stop_task:
                task.result()
    finally:
        for server in servers:
            server.should_exit = True
        await asyncio.gather(*tasks, return_exceptions=True)
        stop_task.cancel()
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def main():
    sockets = [listen() for _ in range(3)]
    ports = [sock.getsockname()[1] for sock in sockets]
    key = secrets.token_urlsafe(32)
    # Windows may create its event-loop socket pair using connect().
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        with tempfile.TemporaryDirectory(prefix="climby-console-") as directory:
            lock_environment(Path(directory) / "demo.sqlite")
            apps = make_apps(*ports, key)
            from db import engine
            try:
                seed_demo()
                print(f"\nClimby developer console: http://127.0.0.1:{ports[0]}/#{key}", flush=True)
                print("Disposable demo only. Stop with Ctrl+C; demo data is deleted on exit.", flush=True)
                loop.run_until_complete(serve(apps, sockets))
            finally:
                engine.dispose()
    finally:
        loop.close()
        asyncio.set_event_loop(None)


if __name__ == "__main__":
    sys.path.insert(0, str(PROJECT))
    main()
