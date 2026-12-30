# test_crew.py — Crew: setting up, the age rule, friends, blocks, holds.
#
# Run:  python -m pytest test_crew.py -q
import os
import tempfile
from datetime import date, datetime, timedelta, timezone

_tmp_db = os.path.join(tempfile.mkdtemp(), "crew.db")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_tmp_db}")
os.environ.setdefault("JWT_SECRET", "test-secret")
os.environ.setdefault("TRUSTED_PROXY_HOPS", "0")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import crew  # noqa: E402
import holds  # noqa: E402
import rate_limit  # noqa: E402
from conftest import phone_for_test_account  # noqa: E402
import server  # noqa: E402
from db import SessionLocal  # noqa: E402
import json  # noqa: E402
import email_service  # noqa: E402
from models import (FamilyLink, FocusSession, HoldEntry, ParentCheck, SafetySignal, SocialProfile, Task,  # noqa: E402
                    User, UserReport)

client = TestClient(server.app)
TINY_JPEG = ("data:image/jpeg;base64,/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP////////////////////////////////"
             "//////////////////////////////////////////////////////wgALCAABAAEBAREA/8QAFBABAAAAAAAAAAAA"
             "AAAAAAAAAP/aAAgBAQABPxA=")


def _login(email, role="student"):
    rate_limit._hits.clear()
    client.post("/auth/register", json={"accept_terms": True, 
        "display_name": email.split("@")[0].title(), "email": email,
        "phone": phone_for_test_account(email), "password": "testpass123",
    })
    db = SessionLocal()
    user = db.query(User).filter(User.email == email).first()
    user.is_email_verified = True
    user.is_phone_verified = True
    user.role = role
    db.commit()
    uid = user.id
    db.close()
    res = client.post("/auth/login", json={"email": email, "password": "testpass123"})
    return uid, {"Authorization": f"Bearer {res.json()['token']}"}


def _confirmed_parent(kid, email):
    """The parent check a child under 14 already passed: this address said yes."""
    db = SessionLocal()
    db.add(ParentCheck(student_id=kid, purpose="account", parent_email=email.upper(), link_hash=os.urandom(16).hex(),
                       code="1234", expires_at=datetime.now(timezone.utc) + timedelta(days=1),
                       confirmed_at=datetime.now(timezone.utc)))
    db.commit(); db.close()


def _year(age):
    # born in January, so the age is the same all year
    return date.today().year - age


def _setup(h, username, age=14):
    rate_limit._hits.clear()
    return client.post("/crew/profile", json={"birth_year": _year(age), "birth_month": 1, "username": username}, headers=h)


def _friends(ha, hb, b_name, a_name):
    assert client.post("/crew/requests", json={"username": b_name}, headers=ha).json()["status"] == "sent"
    assert client.post("/crew/requests/accept", json={"username": a_name}, headers=hb).json()["status"] == "friends"


# ---------------------------------------------------------------------------
# setting up
# ---------------------------------------------------------------------------

def test_crew_asks_to_be_set_up_first():
    _, h = _login("crew-new@example.com")
    assert client.get("/crew", headers=h).json()["needs"] == "setup"


def test_setting_up_opens_friends():
    _, h = _login("crew-setup@example.com")
    res = _setup(h, "Setup.One")
    assert res.status_code == 200
    data = res.json()
    assert data["needs"] is None
    assert data["me"]["username"] == "setup.one"        # stored in lower case
    assert data["friends"] == [] and data["me"]["holds_total"] == 0


def test_usernames_are_checked_and_unique():
    _, h1 = _login("crew-u1@example.com")
    _, h2 = _login("crew-u2@example.com")
    for bad in ("ab", "-dash", "has space", "climby", "end.", "a..b"):
        assert _setup(h1, bad).status_code in (400, 422), bad
    assert _setup(h1, "taken_name").status_code == 200
    assert _setup(h2, "TAKEN_NAME").status_code == 409


def test_the_birth_date_is_set_once_and_must_be_plausible():
    _, h = _login("crew-birth@example.com")
    assert client.post("/crew/profile", json={"birth_year": _year(3), "birth_month": 1, "username": "baby_one"},
                       headers=h).status_code == 400
    assert _setup(h, "birth_once", age=14).status_code == 200
    # PRI-03: the age lives on the account now. Friends ignores a different
    # one sent later, and the account refuses to change it.
    client.post("/crew/profile", json={"birth_year": _year(18), "birth_month": 1, "username": "birth_once"}, headers=h)
    assert client.get("/account/age", headers=h).json()["age"] == 14
    again = client.post("/account/birth", json={"birth_year": _year(18), "birth_month": 1}, headers=h)
    assert again.status_code == 409


def test_crew_is_for_students():
    _, h = _login("crew-parent-role@example.com", role="parent")
    assert client.get("/crew", headers=h).json()["needs"] == "role"
    assert _setup(h, "parent_x").status_code == 403


# ---------------------------------------------------------------------------
# the age rule
# ---------------------------------------------------------------------------

def test_under_the_age_a_linked_parent_has_to_say_yes():
    kid, hk = _login("crew-kid@example.com")
    parent, hp = _login("crew-kid-parent@example.com", role="parent")
    res = _setup(hk, "little_one", age=crew.PARENT_APPROVAL_UNDER - 2)
    assert res.json()["needs"] == "parent"
    assert res.json()["has_parent"] is False

    db = SessionLocal()
    db.add(FamilyLink(parent_user_id=parent, student_user_id=kid))
    db.commit(); db.close()
    assert client.get("/crew", headers=hk).json()["has_parent"] is True

    # a parent account the child's parent check never confirmed can't say yes:
    # it could be the child's own second account
    listed = client.get("/crew/approvals", headers=hp).json()
    assert listed == [{"student_id": kid, "needs_approval": True, "approved": False, "can_approve": False}]
    res = client.post("/crew/approvals", json={"student_id": kid, "allow": True}, headers=hp)
    assert res.status_code == 403 and res.json()["detail"] == {"needs": "parent_email"}

    _confirmed_parent(kid, "crew-kid-parent@example.com")   # case doesn't matter
    listed = client.get("/crew/approvals", headers=hp).json()
    assert listed == [{"student_id": kid, "needs_approval": True, "approved": False, "can_approve": True}]
    assert client.post("/crew/approvals", json={"student_id": kid, "allow": True}, headers=hp).status_code == 200
    assert client.get("/crew", headers=hk).json()["needs"] is None

    # unlinking the parent takes the approval with it
    db = SessionLocal()
    db.query(FamilyLink).filter(FamilyLink.student_user_id == kid).delete()
    db.commit(); db.close()
    assert client.get("/crew", headers=hk).json()["needs"] == "parent"


def test_a_parent_whose_role_changed_loses_the_view_and_the_yes():
    """SEC-18: reads and an earlier yes both check the parent role again."""
    kid, hk = _login("crew-kid18@example.com")
    parent, hp = _login("crew-kid18-parent@example.com", role="parent")
    _setup(hk, "little_eighteen", age=crew.PARENT_APPROVAL_UNDER - 2)
    _confirmed_parent(kid, "crew-kid18-parent@example.com")
    db = SessionLocal()
    db.add(FamilyLink(parent_user_id=parent, student_user_id=kid))
    db.commit(); db.close()
    assert client.post("/crew/approvals", json={"student_id": kid, "allow": True}, headers=hp).status_code == 200
    assert client.get("/crew", headers=hk).json()["needs"] is None
    assert client.get("/family/students", headers=hp).status_code == 200

    db = SessionLocal()
    db.query(User).filter(User.id == parent).update({User.role: "teacher"})
    db.commit(); db.close()
    for path in ("/family/students", "/crew/approvals"):
        res = client.get(path, headers=hp)
        assert res.status_code == 403 and res.json()["detail"] == {"needs": "parent"}, path
    assert client.get("/crew", headers=hk).json()["needs"] == "parent"


def test_only_a_linked_parent_can_approve():
    kid, hk = _login("crew-kid2@example.com")
    _, stranger = _login("crew-stranger-parent@example.com", role="parent")
    _setup(hk, "little_two", age=crew.PARENT_APPROVAL_UNDER - 1)
    assert client.post("/crew/approvals", json={"student_id": kid, "allow": True}, headers=stranger).status_code == 404


def test_approval_needs_the_confirmed_parent_even_after_linking():
    kid, hk = _login("crew-kid5@example.com")
    parent, hp = _login("crew-kid5-parent@example.com", role="parent")
    _setup(hk, "little_five", age=crew.PARENT_APPROVAL_UNDER - 1)
    _confirmed_parent(kid, "crew-kid5-parent@example.com")
    db = SessionLocal()
    db.add(FamilyLink(parent_user_id=parent, student_user_id=kid))
    db.query(User).filter(User.id == parent).update({User.role: "student"})
    db.commit(); db.close()
    res = client.post("/crew/approvals", json={"student_id": kid, "allow": True}, headers=hp)
    assert res.status_code == 403 and res.json()["detail"] == {"needs": "parent"}

    # a withdrawn yes no longer makes this address the confirmed parent
    db = SessionLocal()
    db.query(User).filter(User.id == parent).update({User.role: "parent"})
    db.query(ParentCheck).filter(ParentCheck.student_id == kid).update(
        {ParentCheck.withdrawn_at: datetime.now(timezone.utc)})
    db.commit(); db.close()
    res = client.post("/crew/approvals", json={"student_id": kid, "allow": True}, headers=hp)
    assert res.status_code == 403 and res.json()["detail"] == {"needs": "parent_email"}
    assert client.get("/crew", headers=hk).json()["needs"] == "parent"


def test_a_young_student_cannot_be_found_before_approval():
    _, hk = _login("crew-kid3@example.com")
    _, ho = _login("crew-older3@example.com")
    _setup(hk, "hidden_kid", age=crew.PARENT_APPROVAL_UNDER - 1)
    _setup(ho, "older_three")
    assert client.get("/crew/search?q=hidden", headers=ho).json() == []
    assert client.post("/crew/requests", json={"username": "hidden_kid"}, headers=ho).status_code == 404


# ---------------------------------------------------------------------------
# friends
# ---------------------------------------------------------------------------

def test_a_request_and_an_accept_make_friends_both_ways():
    _, ha = _login("crew-fa@example.com")
    _, hb = _login("crew-fb@example.com")
    _setup(ha, "friend_a"); _setup(hb, "friend_b")
    assert client.get("/crew", headers=hb).json()["incoming"] == []
    assert client.post("/crew/requests", json={"username": "@Friend_B"}, headers=ha).json()["status"] == "sent"
    incoming = client.get("/crew", headers=hb).json()["incoming"]
    assert [p["username"] for p in incoming] == ["friend_a"]
    assert client.post("/crew/requests/accept", json={"username": "friend_a"}, headers=hb).json()["status"] == "friends"
    assert [p["username"] for p in client.get("/crew", headers=ha).json()["friends"]] == ["friend_b"]
    assert [p["username"] for p in client.get("/crew", headers=hb).json()["friends"]] == ["friend_a"]
    assert client.get("/crew", headers=hb).json()["incoming"] == []


def test_asking_back_is_saying_yes():
    _, ha = _login("crew-ma@example.com")
    _, hb = _login("crew-mb@example.com")
    _setup(ha, "mutual_a"); _setup(hb, "mutual_b")
    client.post("/crew/requests", json={"username": "mutual_b"}, headers=ha)
    assert client.post("/crew/requests", json={"username": "mutual_a"}, headers=hb).json()["status"] == "friends"


def test_search_finds_by_username_but_shows_strangers_no_numbers():
    _, ha = _login("crew-sa@example.com")
    sb, hb = _login("crew-sb@example.com")
    _setup(ha, "searcher_a"); _setup(hb, "zebra_found")
    db = SessionLocal()
    holds.award(db, sb, "solved", "q1", 3)
    db.commit(); db.close()
    found = client.get("/crew/search?q=zebra_found", headers=ha).json()
    assert [p["username"] for p in found] == ["zebra_found"]
    # the first letters are enough (Design 1), from three
    assert [p["username"] for p in client.get("/crew/search?q=zeb", headers=ha).json()] == ["zebra_found"]
    assert found[0]["holds_total"] == 0 and found[0]["live"] is False
    assert client.get("/crew/search?q=ze", headers=ha).json() == []          # three letters at least
    assert client.get("/crew/search?q=%25", headers=ha).json() == []         # no wildcards


def test_a_block_is_total_and_silent():
    _, ha = _login("crew-ba@example.com")
    _, hb = _login("crew-bb@example.com")
    _setup(ha, "blocker_a"); _setup(hb, "blocked_b")
    _friends(ha, hb, "blocked_b", "blocker_a")
    assert client.post("/crew/block", json={"username": "blocked_b"}, headers=ha).status_code == 200
    assert client.get("/crew", headers=ha).json()["friends"] == []
    assert client.get("/crew", headers=hb).json()["friends"] == []
    assert client.get("/crew/search?q=blocker", headers=hb).json() == []
    assert client.get("/crew/search?q=blocked", headers=ha).json() == []
    assert client.post("/crew/requests", json={"username": "blocker_a"}, headers=hb).status_code == 404


def test_the_blocked_list_shows_only_your_own_blocks_and_unblock_lifts_them():
    """GAP-01: a block could not be undone, and nobody could see whom they had blocked."""
    _, ha = _login("crew-bla@example.com")
    _, hb = _login("crew-blb@example.com")
    _, hc = _login("crew-blc@example.com")
    _setup(ha, "list_a"); _setup(hb, "list_b"); _setup(hc, "list_c")
    _friends(ha, hb, "list_b", "list_a")
    client.post("/crew/block", json={"username": "list_b"}, headers=ha)
    client.post("/crew/block", json={"username": "list_a"}, headers=hc)
    mine = client.get("/crew/blocked", headers=ha).json()
    assert [(p["username"], p["name"]) for p in mine] == [("list_b", "Crew-Blb")]
    assert client.get("/crew/blocked", headers=hb).json() == [], "being blocked is never shown"
    assert client.get("/crew/search?q=list_c", headers=ha).json() == [], "c's block on a still holds"

    assert client.post("/crew/unblock", json={"username": "@List_B"}, headers=ha).json() == {"status": "ok"}
    assert client.get("/crew/blocked", headers=ha).json() == []
    assert [p["username"] for p in client.get("/crew/search?q=list_b", headers=ha).json()] == ["list_b"]
    assert client.get("/crew", headers=ha).json()["friends"] == [], "unblocking does not restore the friendship"
    # someone else's block cannot be lifted from the blocked side
    client.post("/crew/unblock", json={"username": "list_c"}, headers=ha)
    assert [p["username"] for p in client.get("/crew/blocked", headers=hc).json()] == ["list_a"]


def test_unblock_does_not_say_whether_a_username_exists():
    _, h = _login("crew-bln@example.com")
    _setup(h, "list_n")
    assert client.post("/crew/unblock", json={"username": "no_such_person"}, headers=h).json() == {"status": "ok"}


def _reports(reporter_id):
    db = SessionLocal()
    try:
        return db.query(UserReport).filter(UserReport.reporter_id == reporter_id).all()
    finally:
        db.close()


def test_one_tap_files_a_report_with_its_context_and_blocks(monkeypatch):
    """How apps up to 1.2.0 do it: the tap files it, with what the child could
    see, how they were connected and what passed between them, and blocks."""
    mail = []
    monkeypatch.setenv("SUPPORT_INBOX", "inbox@example.com")
    monkeypatch.setattr(email_service, "send_email", lambda to, s, h, t="": to == "inbox@example.com" and mail.append(t))
    ida, ha = _login("crew-ra@example.com")
    idb, hb = _login("crew-rb@example.com")
    _setup(ha, "rep_a"); _setup(hb, "rep_b")
    _friends(ha, hb, "rep_b", "rep_a")
    client.post("/crew/cheer", json={"username": "rep_a"}, headers=hb)
    res = client.post("/crew/report", json={"username": "rep_b", "screen": "crew-card", "app_version": "web v55"}, headers=ha)
    assert res.status_code == 200 and res.json()["blocked"] is True and res.json()["id"]
    [row] = _reports(ida)
    assert (row.reported_id, row.relation, row.screen, row.reason, row.taps) == (idb, "friend", "crew-card", None, 1)
    assert json.loads(row.snapshot)["username"] == "rep_b"
    whats = [(e["what"], e["by"]) for e in json.loads(row.interactions)]
    assert ("cheer", "them") in whats and ("became_friends", "both") in whats
    assert client.get("/crew", headers=ha).json()["friends"] == [], "blocked as well"
    assert [p["username"] for p in client.get("/crew/blocked", headers=ha).json()] == ["rep_b"]
    assert len(mail) == 1 and "@rep_b" in mail[0] and "Connection: friends" in mail[0]
    assert "From: their card in Friends" in mail[0] and "crew" not in mail[0].replace("Crew-R", "").lower()

    # the reason comes after, and only from the reporter
    assert client.patch(f"/crew/report/{row.id}", json={"reason": "mean"}, headers=ha).json()["reason"] == "mean"
    assert client.patch(f"/crew/report/{row.id}", json={"reason": "mean"}, headers=hb).status_code == 404
    assert client.patch(f"/crew/report/{row.id}", json={"reason": "rude"}, headers=ha).status_code == 422


def test_the_form_sends_the_reason_and_the_words_at_once(monkeypatch):
    mail = []
    monkeypatch.setenv("SUPPORT_INBOX", "inbox@example.com")
    monkeypatch.setattr(email_service, "send_email", lambda to, s, h, t="": to == "inbox@example.com" and mail.append(t))
    ida, ha = _login("crew-rg@example.com")
    _, hb = _login("crew-rh@example.com")
    _setup(ha, "rep_g"); _setup(hb, "rep_h")
    body = {"username": "rep_h", "block": False, "reason": "threats", "note": "  He said he will wait for me  "}
    assert client.post("/crew/report", json=body, headers=ha).json()["blocked"] is False
    assert "Reason: Threats" in mail[0] and "He said he will wait for me" in mail[0] and "second email" not in mail[0]

    # the same again: nothing new to email; then new words the same day
    client.post("/crew/report", json=body, headers=ha)
    assert len(mail) == 1
    client.post("/crew/report", json={**body, "reason": "mean", "note": "And again today"}, headers=ha)
    [row] = _reports(ida)
    assert (row.reason, row.note, row.taps) == ("mean", "He said he will wait for me\n\nAnd again today", 3)
    assert len(mail) == 2 and "And again today" in mail[1] and "Reason: Mean or bullying" in mail[1]

    client.post("/crew/report", json={**body, "reason": "mean", "note": "again"}, headers=ha)
    assert len(mail) == 3, "words that happen to be part of the last ones are still new"
    [row] = _reports(ida)

    [mine] = client.get("/account/export", headers=ha).json()["friends"]["reports_made"]
    assert mine["note"] == row.note
    assert "And again" not in client.get("/account/export", headers=hb).text
    for bad in ({"reason": "rude"}, {"note": "x" * (crew.MAX_REPORT_NOTE + 1)}):
        assert client.post("/crew/report", json={**body, **bad}, headers=ha).status_code == 422


def test_a_second_tap_the_same_day_counts_on_the_same_report():
    ida, ha = _login("crew-rc@example.com")
    _, hb = _login("crew-rd@example.com")
    _setup(ha, "rep_c"); _setup(hb, "rep_d")
    first = client.post("/crew/report", json={"username": "rep_d", "block": False}, headers=ha).json()
    second = client.post("/crew/report", json={"username": "@REP_D", "block": False}, headers=ha).json()
    assert first["id"] == second["id"] and second["blocked"] is False
    [row] = _reports(ida)
    assert row.taps == 2 and row.relation == "stranger"
    assert client.get("/crew/blocked", headers=ha).json() == [], "block: false leaves them unblocked"


def test_reports_say_nothing_about_who_exists_and_are_not_shown_to_the_reported():
    ida, ha = _login("crew-re@example.com")
    _, hb = _login("crew-rf@example.com")
    _setup(ha, "rep_e"); _setup(hb, "rep_f")
    assert client.post("/crew/report", json={"username": "nobody_here"}, headers=ha).json() == \
        {"status": "ok", "id": None, "blocked": False}
    client.post("/crew/report", json={"username": "rep_f"}, headers=ha)
    mine = client.get("/account/export", headers=ha).json()["friends"]["reports_made"]
    theirs = client.get("/account/export", headers=hb).json()["friends"]
    assert [r["about"] for r in mine] == ["Crew-Rf"]
    assert theirs["reports_made"] == [] and "rep_e" not in json.dumps(theirs)


def test_unfriend_and_decline():
    _, ha = _login("crew-ua@example.com")
    _, hb = _login("crew-ub@example.com")
    _setup(ha, "unf_a"); _setup(hb, "unf_b")
    _friends(ha, hb, "unf_b", "unf_a")
    client.post("/crew/unfriend", json={"username": "unf_b"}, headers=ha)
    assert client.get("/crew", headers=hb).json()["friends"] == []
    client.post("/crew/requests", json={"username": "unf_b"}, headers=ha)
    client.post("/crew/requests/decline", json={"username": "unf_a"}, headers=hb)
    assert client.get("/crew", headers=hb).json()["incoming"] == []
    assert client.get("/crew", headers=ha).json()["outgoing"] == []


def test_nobody_is_suggested():
    _, ha = _login("crew-fofa@example.com")
    _, hb = _login("crew-fofb@example.com")
    _, hc = _login("crew-fofc@example.com")
    _setup(ha, "fof_a"); _setup(hb, "fof_b"); _setup(hc, "fof_c")
    _friends(ha, hb, "fof_b", "fof_a")
    _friends(hb, hc, "fof_c", "fof_b")
    # a friend's friend is not offered: friends are added by a username you were told
    assert client.get("/crew", headers=ha).json()["suggested"] == []


# ---------------------------------------------------------------------------
# holds
# ---------------------------------------------------------------------------

def test_holds_pay_once_per_reason_and_ref():
    uid, h = _login("crew-holds@example.com")
    _setup(h, "holds_once")
    db = SessionLocal()
    assert holds.award(db, uid, "solved", "same-question", 3) == 3
    assert holds.award(db, uid, "solved", "same-question", 3) == 0
    db.commit(); db.close()
    me = client.get("/crew", headers=h).json()["me"]
    assert me["holds_total"] == 3 and me["holds_week"] == 3 and me["streak"] == 1


def test_a_task_done_on_time_pays_once_however_often_it_is_ticked():
    uid, h = _login("crew-task@example.com")
    task = client.post("/tasks", json={"text": "Read chapter 3", "deadline": holds.local_date().isoformat()}, headers=h).json()
    for done in (True, False, True):
        client.patch(f"/tasks/{task['id']}", json={"done": done}, headers=h)
    db = SessionLocal()
    rows = db.query(HoldEntry).filter(HoldEntry.user_id == uid, HoldEntry.reason == "on_time").all()
    db.close()
    assert [r.amount for r in rows] == [holds.ON_TIME]


def test_a_late_task_pays_nothing():
    uid, h = _login("crew-late@example.com")
    task = client.post("/tasks", json={"text": "Late one", "deadline": (date.today() - timedelta(days=2)).isoformat()},
                       headers=h).json()
    client.patch(f"/tasks/{task['id']}", json={"done": True}, headers=h)
    db = SessionLocal()
    assert db.query(HoldEntry).filter(HoldEntry.user_id == uid).count() == 0
    db.close()


def test_focus_pays_a_hold_per_quarter_hour_capped_per_day():
    uid, h = _login("crew-focus@example.com")
    rate_limit._hits.clear()
    _backdate_user(uid, hours=6)
    client.post("/focus", json={"duration_seconds": 50 * 60}, headers=h)       # 3 quarters
    _backdate_sessions(uid, hours=4)
    client.post("/focus", json={"duration_seconds": 3 * 3600}, headers=h)      # 12, capped
    db = SessionLocal()
    focus = sum(r.amount for r in db.query(HoldEntry).filter(HoldEntry.user_id == uid, HoldEntry.reason == "focus"))
    db.close()
    assert focus == holds.FOCUS_DAILY_CAP



def _backdate_user(uid, hours):
    db = SessionLocal()
    db.query(User).filter(User.id == uid).update(
        {User.created_at: datetime.now(timezone.utc) - timedelta(hours=hours)})
    db.commit(); db.close()


def _backdate_sessions(uid, hours):
    db = SessionLocal()
    db.query(FocusSession).filter(FocusSession.user_id == uid).update(
        {FocusSession.created_at: datetime.now(timezone.utc) - timedelta(hours=hours)})
    db.commit(); db.close()


def test_a_focus_session_cannot_be_longer_than_the_time_that_passed():
    """The length comes from the app; the server pays only for time it saw pass."""
    uid, h = _login("crew-focus-fake@example.com")
    rate_limit._hits.clear()
    _backdate_user(uid, hours=1)
    client.post("/focus", json={"duration_seconds": 24 * 3600}, headers=h)     # an hour has passed: 4 quarters at most
    client.post("/focus", json={"duration_seconds": 24 * 3600}, headers=h)     # and none since the last one
    db = SessionLocal()
    focus = sum(r.amount for r in db.query(HoldEntry).filter(HoldEntry.user_id == uid, HoldEntry.reason == "focus"))
    db.close()
    assert focus == 12 * holds.FOCUS_PER_5_MIN


def test_cheers_pay_only_so_much_a_day_in_total():
    uid, _ = _login("crew-cheered@example.com")
    db = SessionLocal()
    got = sum(holds.on_cheer(db, f"fan-{i}", uid) for i in range(holds.CHEERS_DAILY_CAP // holds.CHEER + 5))
    db.commit(); db.close()
    assert got == holds.CHEERS_DAILY_CAP

def test_breaks_pay_twice_a_day_at_most():
    uid, h = _login("crew-break@example.com")
    got = [client.post("/crew/break", headers=h).json()["holds"] for _ in range(4)]
    assert got == [holds.BREAK, holds.BREAK, 0, 0]


def test_a_solved_question_pays_three_holds(monkeypatch):
    uid, h = _login("crew-solved@example.com")
    # PRI-03: ClimbAI needs a known age; 16 needs no parent's yes
    client.post("/account/birth", json={"birth_year": _year(16), "birth_month": 1}, headers=h)
    rate_limit._hits.clear()

    class _Block:
        type = "text"
        text = "Exactly — you got it.\n```climby-solved\n```"

    class _Resp:
        content = [_Block()]
        usage = None

    monkeypatch.setattr(server.client.beta.messages, "create", lambda **kw: _Resp())
    res = client.post("/ask", json={"images": [], "question": "Is it 56?", "lang": "en", "surface": "chat"}, headers=h)
    assert res.status_code == 200
    assert res.json()["solved"] is True
    db = SessionLocal()
    assert db.query(HoldEntry).filter(HoldEntry.user_id == uid, HoldEntry.reason == "solved").count() == 1
    db.close()


def test_cheering_a_friend_gives_them_a_hold_once_a_day():
    _, ha = _login("crew-cha@example.com")
    _, hb = _login("crew-chb@example.com")
    _, hc = _login("crew-chc@example.com")
    _setup(ha, "cheer_a"); _setup(hb, "cheer_b"); _setup(hc, "cheer_c")
    _friends(ha, hb, "cheer_b", "cheer_a")
    assert client.post("/crew/cheer", json={"username": "cheer_b"}, headers=ha).status_code == 200
    assert client.post("/crew/cheer", json={"username": "cheer_b"}, headers=ha).status_code == 409
    assert client.post("/crew/cheer", json={"username": "cheer_b"}, headers=hc).status_code == 403   # not friends
    assert client.get("/crew", headers=hb).json()["me"]["holds_total"] == holds.CHEER
    # a cheer is a gift: it keeps nobody's streak alive
    assert client.get("/crew", headers=hb).json()["me"]["streak"] == 0


def test_a_streak_day_pays_one_more():
    uid, h = _login("crew-streak@example.com")
    _setup(h, "streak_one")
    db = SessionLocal()
    yesterday = datetime.now(timezone.utc) - timedelta(days=1)
    db.add(HoldEntry(user_id=uid, amount=3, reason="solved", ref="old", created_at=yesterday))
    db.commit()
    holds.award(db, uid, "solved", "new", 3)
    db.commit(); db.close()
    me = client.get("/crew", headers=h).json()["me"]
    assert me["streak"] == 2
    assert me["holds_total"] == 3 + 3 + holds.STREAK_DAY


# ---------------------------------------------------------------------------
# live, the photo, the account
# ---------------------------------------------------------------------------

def test_a_running_focus_session_shows_live_to_friends():
    _, ha = _login("crew-la@example.com")
    _, hb = _login("crew-lb@example.com")
    _setup(ha, "live_a"); _setup(hb, "live_b")
    _friends(ha, hb, "live_b", "live_a")
    # studying invisibly is the default: nothing shows until the student says so
    client.post("/crew/live", json={"on": True}, headers=ha)
    assert client.get("/crew", headers=hb).json()["friends"][0]["live"] is False
    assert client.post("/crew/sharing", json={"live": True}, headers=ha).json()["share_live"] is True
    client.post("/crew/live", json={"on": True}, headers=ha)
    friend = client.get("/crew", headers=hb).json()["friends"][0]
    assert friend["live"] is True and friend["live_minutes"] >= 1
    client.post("/crew/live", json={"on": False}, headers=ha)
    assert client.get("/crew", headers=hb).json()["friends"][0]["live"] is False


def test_live_runs_out_without_a_heartbeat():
    uid, h = _login("crew-lo@example.com")
    _setup(h, "live_out")
    db = SessionLocal()
    p = db.get(SocialProfile, uid)
    p.live_since = datetime.now(timezone.utc) - timedelta(minutes=30)
    p.live_until = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit(); db.close()
    assert client.get("/crew", headers=h).json()["me"]["live"] is False


def test_the_photo_must_be_a_small_picture():
    _, h = _login("crew-photo@example.com")
    _setup(h, "photo_one")
    client.post("/crew/sharing", json={"photo": True}, headers=h)
    assert client.post("/crew/avatar", json={"data": TINY_JPEG}, headers=h).status_code == 200
    assert client.get("/crew", headers=h).json()["me"]["avatar"] == TINY_JPEG
    assert client.post("/crew/avatar", json={"data": "data:image/jpeg;base64,aGVsbG8="}, headers=h).status_code == 400
    assert client.post("/crew/avatar", json={"data": "javascript:alert(1)"}, headers=h).status_code == 400
    assert client.delete("/crew/avatar", headers=h).status_code == 200
    assert client.get("/crew", headers=h).json()["me"]["avatar"] is None



def test_no_photo_leaves_the_device_until_the_switch_is_on():
    """PRI-02: the profile photo went to Friends without asking."""
    _, h = _login("crew-photo-off@example.com")
    _setup(h, "photo_off")
    me = client.get("/crew", headers=h).json()["me"]
    assert me["share_photo"] is False, "off for everyone until they choose"
    assert client.post("/crew/avatar", json={"data": TINY_JPEG}, headers=h).status_code == 409
    assert client.get("/crew", headers=h).json()["me"]["avatar"] is None


def test_friends_see_the_photo_only_while_it_is_shared_and_off_deletes_it():
    a, ha = _login("crew-photo-a@example.com")
    _, hb = _login("crew-photo-b@example.com")
    _setup(ha, "photo_a"); _setup(hb, "photo_b")
    _friends(ha, hb, "photo_b", "photo_a")
    assert client.post("/crew/sharing", json={"photo": True}, headers=ha).json()["share_photo"] is True
    assert client.post("/crew/avatar", json={"data": TINY_JPEG}, headers=ha).status_code == 200
    seen = next(f for f in client.get("/crew", headers=hb).json()["friends"] if f["username"] == "photo_a")
    assert seen["avatar"] == TINY_JPEG

    assert client.post("/crew/sharing", json={"photo": False}, headers=ha).json()["share_photo"] is False
    seen = next(f for f in client.get("/crew", headers=hb).json()["friends"] if f["username"] == "photo_a")
    assert seen["avatar"] is None
    db = SessionLocal()
    try:
        assert db.get(SocialProfile, a).avatar is None, "off means no copy on the server"
    finally:
        db.close()


def test_deleting_an_account_removes_its_crew_and_keeps_the_others_working():
    a, ha = _login("crew-del-a@example.com")
    _, hb = _login("crew-del-b@example.com")
    parent, hp = _login("crew-del-parent@example.com", role="parent")
    _setup(ha, "del_a"); _setup(hb, "del_b")
    _friends(ha, hb, "del_b", "del_a")
    client.post("/crew/cheer", json={"username": "del_b"}, headers=ha)
    # a parent who approved a child, then leaves
    kid, hk = _login("crew-del-kid@example.com")
    _setup(hk, "del_kid", age=crew.PARENT_APPROVAL_UNDER - 1)
    db = SessionLocal()
    db.add(FamilyLink(parent_user_id=parent, student_user_id=kid))
    db.commit(); db.close()
    client.post("/crew/approvals", json={"student_id": kid, "allow": True}, headers=hp)

    export = client.get("/account/export", headers=ha).json()["friends"]
    assert export["set_up"] is True and export["friends"] == ["Crew-Del-B"]

    assert client.request("DELETE", "/account", json={"password": "testpass123"}, headers=ha).status_code == 200
    assert client.request("DELETE", "/account", json={"password": "testpass123"}, headers=hp).status_code == 200
    db = SessionLocal()
    assert db.get(SocialProfile, a) is None
    assert db.query(HoldEntry).filter(HoldEntry.user_id == a).count() == 0
    assert db.get(SocialProfile, kid).parent_approved_by is None
    db.close()
    assert client.get("/crew", headers=hb).json()["friends"] == []
    assert client.get("/crew", headers=hb).json()["me"]["holds_total"] == holds.CHEER     # the cheer they got stays theirs
    assert client.get("/crew", headers=hk).json()["needs"] == "parent"


# ---------------------------------------------------------------------------
# from the code review, 2026-10-18
# ---------------------------------------------------------------------------

def _boom(*a, **k):
    raise RuntimeError("holds are down")


def test_a_failing_hold_never_costs_the_tick(monkeypatch):
    _, h = _login("crew-r-tick@example.com")
    task = client.post("/tasks", json={"text": "Tick me"}, headers=h).json()
    monkeypatch.setattr(holds, "on_task_done", _boom)
    res = client.patch(f"/tasks/{task['id']}", json={"done": True}, headers=h)
    assert res.status_code == 200 and res.json()["done"] is True


def test_a_failing_hold_never_costs_the_focus_session(monkeypatch):
    uid, h = _login("crew-r-focus@example.com")
    rate_limit._hits.clear()
    monkeypatch.setattr(holds, "on_focus", _boom)
    assert client.post("/focus", json={"duration_seconds": 1800}, headers=h).status_code == 200
    db = SessionLocal()
    assert db.query(FocusSession).filter(FocusSession.user_id == uid).count() == 1
    db.close()


def test_a_failing_hold_never_costs_the_question(monkeypatch):
    from models import ScanHistory
    uid, h = _login("crew-r-solved@example.com")
    client.post("/account/birth", json={"birth_year": _year(16), "birth_month": 1}, headers=h)
    rate_limit._hits.clear()

    class _Block:
        type = "text"
        text = "Right.\n```climby-solved\n```"

    class _Resp:
        content = [_Block()]
        usage = None

    monkeypatch.setattr(server.client.beta.messages, "create", lambda **kw: _Resp())
    monkeypatch.setattr(holds, "on_solved", _boom)
    assert client.post("/ask", json={"images": [], "question": "q", "lang": "en", "surface": "chat"}, headers=h).status_code == 200
    db = SessionLocal()
    assert db.query(ScanHistory).filter(ScanHistory.user_id == uid).count() == 1
    db.close()


def test_solved_holds_are_capped_per_day():
    uid, _ = _login("crew-r-cap@example.com")
    db = SessionLocal()
    for i in range(20):
        holds.on_solved(db, uid, f"scan-{i}")
    db.commit()
    total = sum(e.amount for e in db.query(HoldEntry).filter(HoldEntry.user_id == uid))
    db.close()
    assert total == holds.SOLVED_DAILY_CAP


def test_search_is_not_crowded_out_by_accounts_outside_crew():
    _, ha = _login("crew-r-seeker@example.com")
    _setup(ha, "seeker_r")
    db = SessionLocal()
    for i in range(30):
        db.add(User(display_name="X", email=f"crowd{i}@example.com", username=f"crowd{i:02d}",
                    password_hash="x", is_email_verified=True, is_phone_verified=False))
    db.commit(); db.close()
    _, hc = _login("crew-r-real@example.com")
    _setup(hc, "crowd_real_one")
    assert [p["username"] for p in client.get("/crew/search?q=crowd_real_one", headers=ha).json()] == ["crowd_real_one"]


def test_block_does_not_say_whether_a_username_exists():
    _, h = _login("crew-r-block@example.com")
    _setup(h, "blocker_r")
    _, hx = _login("crew-r-outside@example.com")
    db = SessionLocal()
    db.query(User).filter(User.email == "crew-r-outside@example.com").update({User.username: "outside_x"})
    db.commit(); db.close()
    for name in ("outside_x", "nobody_at_all_x"):
        assert client.post("/crew/block", json={"username": name}, headers=h).json() == {"status": "ok"}
    # and someone not in Crew cannot use it at all
    assert client.post("/crew/block", json={"username": "blocker_r"}, headers=hx).status_code == 403


def test_crew_never_changes_the_username_you_sign_in_with():
    _, h = _login("crew-r-login@example.com")
    db = SessionLocal()
    db.query(User).filter(User.email == "crew-r-login@example.com").update({User.username: "Ivan2012"})
    db.commit(); db.close()
    assert _setup(h, "ivan.climbs").status_code == 409
    res = _setup(h, "ivan2012")
    assert res.status_code == 200 and res.json()["me"]["username"] == "Ivan2012"


@pytest.mark.parametrize("moment", ["2026-12-27T21:30", "2026-12-27T22:30", "2026-06-20T20:30", "2026-06-20T03:00"])
def test_a_long_streak_is_counted_in_full(monkeypatch, moment):
    """Also across a change of the clocks. Ninety moments 24 hours apart are not
    ninety days there: late in the evening two of them fall on 25 October, so
    this test failed between 23:00 and midnight for three months a year."""
    now = datetime.fromisoformat(moment).replace(tzinfo=timezone.utc)
    monkeypatch.setattr(holds, "_now", lambda: now)
    name = "streak_" + "".join(c for c in moment if c.isdigit())
    uid, h = _login(f"crew-r-{name}@example.com")
    _setup(h, name)
    db = SessionLocal()
    noon = holds.day_start() + timedelta(hours=12)
    for d in range(90):
        db.add(HoldEntry(user_id=uid, amount=1, reason="break", ref=f"d{d}", created_at=min(now, noon - timedelta(days=d))))
    db.commit(); db.close()
    assert client.get("/crew", headers=h).json()["me"]["streak"] == 90


def test_linking_again_does_not_bring_back_an_old_yes():
    kid, hk = _login("crew-r-kid@example.com")
    parent, hp = _login("crew-r-parent@example.com", role="parent")
    _setup(hk, "relink_kid", age=crew.PARENT_APPROVAL_UNDER - 2)
    _confirmed_parent(kid, "crew-r-parent@example.com")
    db = SessionLocal()
    db.add(FamilyLink(parent_user_id=parent, student_user_id=kid))
    db.commit(); db.close()
    client.post("/crew/approvals", json={"student_id": kid, "allow": True}, headers=hp)
    assert client.get("/crew", headers=hk).json()["needs"] is None
    assert client.delete(f"/family/students/{kid}", headers=hp).status_code == 200
    db = SessionLocal()
    db.add(FamilyLink(parent_user_id=parent, student_user_id=kid))
    db.commit(); db.close()
    assert client.get("/crew", headers=hk).json()["needs"] == "parent"


def test_the_friend_limit_holds_on_accept_too(monkeypatch):
    _, ha = _login("crew-r-la@example.com")
    _, hb = _login("crew-r-lb@example.com")
    _, hc = _login("crew-r-lc@example.com")
    _setup(ha, "limit_a"); _setup(hb, "limit_b"); _setup(hc, "limit_c")
    _friends(ha, hb, "limit_b", "limit_a")
    client.post("/crew/requests", json={"username": "limit_a"}, headers=hc)
    monkeypatch.setattr(crew, "MAX_FRIENDS", 1)
    assert client.post("/crew/requests/accept", json={"username": "limit_c"}, headers=ha).status_code == 409


def test_strangers_see_no_photo_no_holds_no_live():
    sa, ha = _login("crew-r-sa@example.com")
    _, hb = _login("crew-r-sb@example.com")
    _setup(ha, "stranger_a"); _setup(hb, "stranger_b")
    client.post("/crew/sharing", json={"photo": True}, headers=ha)
    client.post("/crew/avatar", json={"data": TINY_JPEG}, headers=ha)
    client.post("/crew/live", json={"on": True}, headers=ha)
    db = SessionLocal()
    holds.award(db, sa, "solved", "s1", 3)
    db.commit(); db.close()
    client.post("/crew/requests", json={"username": "stranger_b"}, headers=ha)
    seen = client.get("/crew", headers=hb).json()["incoming"][0]
    assert seen["avatar"] is None and seen["holds_total"] == 0 and seen["live"] is False
    found = client.get("/crew/search?q=stranger_a", headers=hb).json()[0]
    assert found["avatar"] is None and found["holds_total"] == 0


def test_the_counter_endpoint_counts_without_crew():
    uid, h = _login("crew-r-counter@example.com")
    db = SessionLocal()
    holds.on_solved(db, uid, "q-counter")
    db.commit(); db.close()
    assert client.get("/crew/holds", headers=h).json() == {"total": holds.SOLVED, "week": holds.SOLVED}


def test_points_and_streak_reach_friends_only_when_shared():
    ua, ha = _login("crew-pta@example.com")
    _, hb = _login("crew-ptb@example.com")
    _setup(ha, "share_a"); _setup(hb, "share_b")
    _friends(ha, hb, "share_b", "share_a")
    db = SessionLocal()
    holds.award(db, ua, "task", "share-ref", 3)
    db.commit(); db.close()
    me = client.get("/crew", headers=ha).json()["me"]
    assert me["holds_week"] == 3 and me["share_points"] is False and me["share_live"] is False
    seen = client.get("/crew", headers=hb).json()["friends"][0]
    assert seen["holds_week"] == 0 and seen["streak"] == 0 and seen["shares_points"] is False
    client.post("/crew/sharing", json={"points": True}, headers=ha)
    seen = client.get("/crew", headers=hb).json()["friends"][0]
    assert seen["holds_week"] == 3 and seen["shares_points"] is True


def test_switching_studying_now_off_hides_a_running_session_at_once():
    _, ha = _login("crew-ia@example.com")
    _, hb = _login("crew-ib@example.com")
    _setup(ha, "inv_a"); _setup(hb, "inv_b")
    _friends(ha, hb, "inv_b", "inv_a")
    client.post("/crew/sharing", json={"live": True}, headers=ha)
    client.post("/crew/live", json={"on": True}, headers=ha)
    assert client.get("/crew", headers=hb).json()["friends"][0]["live"] is True
    client.post("/crew/sharing", json={"live": False}, headers=ha)
    assert client.get("/crew", headers=hb).json()["friends"][0]["live"] is False


def test_friends_come_by_name_not_by_points():
    _, hm = _login("crew-o0@example.com")
    _setup(hm, "order_me")
    for i, name in enumerate(["zed", "amy", "kim"]):
        _, h = _login(f"crew-o{i + 1}@example.com")
        _setup(h, f"order_{name}")
        client.patch("/account/profile", json={"display_name": name.title()}, headers=h)
        _friends(hm, h, f"order_{name}", "order_me")
    names = [f["name"] for f in client.get("/crew", headers=hm).json()["friends"]]
    assert names == sorted(names, key=str.lower)


# ---------------------------------------------------------------------------
# warnings on a request (SEC-01, solutions Design 1): they inform, never block
# ---------------------------------------------------------------------------

def _grade(uid, grade, days_old=None):
    db = SessionLocal()
    u = db.get(User, uid)
    u.grade = grade
    if days_old is not None:
        u.created_at = datetime.now(timezone.utc) - timedelta(days=days_old)
    db.commit()
    db.close()


def _warning_kinds(h, username):
    incoming = client.get("/crew", headers=h).json()["incoming"]
    return {w["kind"]: w for p in incoming if p["username"] == username for w in p["warnings"]}


def test_a_request_from_a_stranger_carries_warnings_but_can_still_be_accepted():
    a, ha = _login("crew-wa@example.com")
    b, hb = _login("crew-wb@example.com")
    _setup(ha, "warn.old", age=17)
    _setup(hb, "warn.young", age=11)
    _grade(a, 11)                                # made today, by sign-up
    _grade(b, 5, days_old=400)
    # an 11-year-old needs a linked parent's yes
    p, _ = _login("crew-wparent@example.com", role="parent")
    db = SessionLocal()
    db.add(FamilyLink(parent_user_id=p, student_user_id=b))
    prof = db.get(SocialProfile, b)
    prof.parent_approved_at = datetime.now(timezone.utc)
    prof.parent_approved_by = p
    db.commit()
    db.close()

    assert client.post("/crew/requests", json={"username": "warn.young"}, headers=ha).json()["status"] == "sent"
    kinds = _warning_kinds(hb, "warn.old")
    assert set(kinds) == {"no_mutual", "new_account", "grade_gap"}
    assert kinds["new_account"]["days"] == 0
    assert kinds["grade_gap"] == {"kind": "grade_gap", "grade": 11, "mine": 5}
    # the asker's age is never sent, only that the grades are far apart
    assert "age" not in json.dumps(kinds)
    # the same warnings when the asker is found by search
    found = client.get("/crew/search", params={"q": "warn.old"}, headers=hb).json()
    assert {w["kind"] for w in found[0]["warnings"]} == set(kinds)

    # recorded for the console, from the asker's side
    db = SessionLocal()
    signals = {s.kind: s for s in db.query(SafetySignal).filter(SafetySignal.user_id == a)}
    db.close()
    assert {"request_no_mutual", "request_new_account", "request_grade_gap", "request_to_younger"} <= set(signals)
    assert signals["request_to_younger"].other_id == b
    assert json.loads(signals["request_to_younger"].detail) == {"years": 6}

    # warnings, not a wall
    assert client.post("/crew/requests/accept", json={"username": "warn.old"}, headers=hb).json()["status"] == "friends"


def test_no_warnings_between_classmates_with_a_friend_in_common():
    a, ha = _login("crew-wc1@example.com")
    b, hb = _login("crew-wc2@example.com")
    c, hc = _login("crew-wc3@example.com")
    for uid in (a, b, c):
        _grade(uid, 9, days_old=60)
    _setup(ha, "class.one", age=15)
    _setup(hb, "class.two", age=15)
    _setup(hc, "class.three", age=16)
    _friends(ha, hc, "class.three", "class.one")
    _friends(hb, hc, "class.three", "class.two")
    client.post("/crew/requests", json={"username": "class.two"}, headers=ha)
    assert _warning_kinds(hb, "class.one") == {}
    incoming = client.get("/crew", headers=hb).json()["incoming"]
    assert incoming[0]["warnings"] == [] and incoming[0]["mutual"] == 1


def test_reported_shows_only_after_two_different_people_reported(monkeypatch):
    monkeypatch.setattr(crew.support, "_notify", lambda *a, **k: None)
    bad, hbad = _login("crew-wr-bad@example.com")
    _grade(bad, 8, days_old=90)
    _setup(hbad, "rep.target", age=14)
    reporters = []
    for i in range(2):
        uid, h = _login(f"crew-wr-{i}@example.com")
        _setup(h, f"rep.by{i}", age=14)
        reporters.append(h)
    victim, hv = _login("crew-wr-v@example.com")
    _grade(victim, 8, days_old=90)
    _setup(hv, "rep.victim", age=14)

    def ask_again():
        client.post("/crew/requests/decline", json={"username": "rep.target"}, headers=hv)
        client.post("/crew/requests", json={"username": "rep.victim"}, headers=hbad)
        return _warning_kinds(hv, "rep.target")

    # reported but not blocked, so the request can still arrive
    client.post("/crew/report", json={"username": "rep.target", "screen": "crew-search", "block": False}, headers=reporters[0])
    assert "reported" not in ask_again()
    client.post("/crew/report", json={"username": "rep.target", "screen": "crew-search", "block": False}, headers=reporters[1])
    assert "reported" in ask_again()


def test_a_birth_year_that_does_not_fit_the_grade_is_noted_not_refused():
    a, ha = _login("crew-wg@example.com")
    _grade(a, 3)
    assert _setup(ha, "grade.three", age=17).status_code == 200
    db = SessionLocal()
    kinds = [s.kind for s in db.query(SafetySignal).filter(SafetySignal.user_id == a)]
    db.close()
    assert kinds == ["age_grade_mismatch"]


def test_search_by_first_letters_of_a_username_or_any_word_of_a_name():
    _, ha = _login("crew-fl-a@example.com")
    _setup(ha, "fl_seeker")
    people = (("crew-fl-1@example.com", "Martina Petrova", "tina_p"),
              ("crew-fl-2@example.com", "Ivo Markov", "ivo_mk"),
              ("crew-fl-3@example.com", "Gergana", "mart_g"))
    for email, display, uname in people:
        uid, h = _login(email)
        db = SessionLocal()
        db.get(User, uid).display_name = display
        db.commit(); db.close()
        _setup(h, uname)
    got = {p["username"] for p in client.get("/crew/search?q=mar", headers=ha).json()}
    assert got == {"tina_p", "ivo_mk", "mart_g"}       # name start, a later word, a username
    assert [p["username"] for p in client.get("/crew/search?q=@mart_g", headers=ha).json()][0] == "mart_g"
    # "_" is a letter here, not a wildcard; "%" is refused outright
    assert client.get("/crew/search?q=ti_a", headers=ha).json() == []
    assert client.get("/crew/search?q=ma%25", headers=ha).json() == []


def test_first_letter_search_shows_at_most_eight_and_hides_the_blocked_and_the_unapproved():
    _, ha = _login("crew-fl8-a@example.com")
    _setup(ha, "fl8_seeker")
    for i in range(10):
        _, h = _login(f"crew-fl8-{i}@example.com")
        _setup(h, f"many_{i:02d}")
    _, hy = _login("crew-fl8-young@example.com")
    _setup(hy, "many_young", age=crew.PARENT_APPROVAL_UNDER - 2)    # no parent's yes yet
    client.post("/crew/block", json={"username": "many_00"}, headers=ha)
    found = [p["username"] for p in client.get("/crew/search?q=many", headers=ha).json()]
    assert len(found) == 8 and "many_00" not in found and "many_young" not in found
    assert all(p["avatar"] is None and p["holds_total"] == 0 for p in client.get("/crew/search?q=many", headers=ha).json())


# ---------------------------------------------------------------------------
# a parent's no
# ---------------------------------------------------------------------------

def _young_and_linked(tag, purpose):
    kid, hk = _login(f"{tag}-kid@example.com")
    parent, hp = _login(f"{tag}-parent@example.com", role="parent")
    _setup(hk, f"{tag}_kid", age=12)
    db = SessionLocal()
    db.add(FamilyLink(parent_user_id=parent, student_user_id=kid))
    db.add(ParentCheck(student_id=kid, purpose=purpose, parent_email=f"{tag}-parent@example.com",
                       link_hash=os.urandom(16).hex(), code="1234", expires_at=datetime.now(timezone.utc),
                       confirmed_at=datetime.now(timezone.utc)))
    db.commit(); db.close()
    return kid, hk, hp


@pytest.mark.parametrize("purpose", ["friends", "account"])
def test_the_switch_in_family_really_closes_friends_and_opens_it_again(purpose):
    kid, hk, hp = _young_and_linked("off" + purpose, purpose)
    switch = lambda on: client.post("/crew/approvals", json={"student_id": kid, "allow": on}, headers=hp)
    if purpose == "account":
        assert switch(True).status_code == 200
    assert client.get("/crew", headers=hk).json()["needs"] is None

    assert switch(False).json()["approved"] is False
    assert client.get("/crew", headers=hk).json()["needs"] == "parent"
    assert client.get("/crew/approvals", headers=hp).json()[0] | {"student_id": ""} == {
        "student_id": "", "needs_approval": True, "approved": False, "can_approve": True}
    # the child cannot get round it with an inbox of their own
    res = client.post("/parent-check", json={"email": "my-second-inbox@example.com"}, headers=hk)
    assert res.status_code == 400 and "same parent" in res.json()["detail"]

    assert switch(True).status_code == 200
    assert client.get("/crew", headers=hk).json()["needs"] is None


def test_the_emailed_off_link_closes_what_the_app_switch_opened():
    import parent_check
    kid, hk, hp = _young_and_linked("offmail", "friends")
    assert client.post("/crew/approvals", json={"student_id": kid, "allow": True}, headers=hp).status_code == 200
    db = SessionLocal()
    db.query(ParentCheck).filter(ParentCheck.student_id == kid).update({ParentCheck.withdraw_hash: parent_check._hash("off-link")})
    db.commit(); db.close()
    assert client.post("/parent-check/off/off-link").status_code == 200
    assert client.get("/crew", headers=hk).json()["needs"] == "parent"
    asked = client.post("/parent-check", json={"email": "offmail-parent@example.com"}, headers=hk)
    assert asked.status_code == 201, "the same parent can be asked again"
