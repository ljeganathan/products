"""Sign-in, sessions and the authorisation matrix, through the real HTTP layer on a throwaway database."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.core import security
from app.db.session import get_db
from app.main import app
from app.models.foundation import (
    AuditLog,
    AuthSession,
    Family,
    FamilyAccess,
    FamilyAccessMember,
    FamilyMember,
    User,
)
from app.services import auth_service
from tests.test_allocation_service import World

H = {"X-WP-Client": "web"}
PW = "correct horse battery"


@pytest.fixture(autouse=True)
def _reset_throttle():
    auth_service.clear_throttle()
    yield
    auth_service.clear_throttle()


@pytest.fixture
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app, base_url="http://testserver")
    app.dependency_overrides.clear()


def make_user(
    db, fam, email=None, role="OWNER", scope="ALL", members=(), password=PW, must_change=False
):
    u = User(
        email=email or f"{uuid.uuid4().hex[:8]}@example.com",
        password_hash=security.hash_password(password),
        must_change_password=must_change,
    )
    db.add(u)
    db.flush()
    a = FamilyAccess(user_id=u.id, family_id=fam.id, role=role, member_scope=scope)
    db.add(a)
    db.flush()
    for m in members:
        db.add(FamilyAccessMember(access_id=a.id, member_id=m.id))
    db.commit()
    return u


def login(client, user, password=PW):
    r = client.post(
        "/api/v1/auth/login", json={"email": user.email, "password": password}, headers=H
    )
    assert r.status_code == 200, r.text
    return client


class Family2:
    """A family with two members, each holding one fund with some transactions."""

    def __init__(self, db):
        self.w = World(db)
        self.fam = self.w.fam
        self.a = self.w.mem
        self.a.display_name = "Alice"
        self.ha = self.w.holding()
        self.b = FamilyMember(family_id=self.fam.id, display_name="Bob")
        db.add(self.b)
        db.flush()
        self.w.mem = self.b
        self.hb = self.w.holding()
        for h, mem in ((self.ha, self.a), (self.hb, self.b)):
            self.w.mem = mem
            when = datetime.now(UTC).date() - timedelta(days=200)
            self.w.run_import(
                [self.w.txn(h, when, "PURCHASE", "10", "1000")]
            )  # allocation first, as an import does
        db.commit()


@pytest.fixture
def fx(db):
    return Family2(db)


def names(resp, key="member"):
    return {i[key] for i in resp.json()["items"]}


# ------------------------------------------------------------------ passwords and hashing
def test_password_policy_and_hash():
    for bad in ("short", "password123", "aaaaaaaaaaaa", "myname.password1"):
        with pytest.raises(Exception):  # noqa: B017
            security.check_password_policy(bad, "myname@example.com")
    security.check_password_policy("tulip river lamp 42", "myname@example.com")
    h = security.hash_password("tulip river lamp 42")
    assert h.startswith("$argon2id$") and security.verify_password(h, "tulip river lamp 42")
    assert not security.verify_password(h, "wrong") and not security.verify_password(None, "x")


# ------------------------------------------------------------------ sign-in
def test_unauthenticated_requests_are_refused_everywhere(client, fx):
    for path in (
        "/api/v1/portfolio/summary",
        "/api/v1/goals",
        "/api/v1/sip",
        "/api/v1/family/members",
        "/api/v1/auth/me",
        "/api/v1/fixed-deposits",
        "/api/v1/family/access",
    ):
        assert client.get(path).status_code == 401, path
    assert client.get("/api/v1/health").status_code == 200  # liveness stays open
    assert client.get("/api/v1/auth/status").status_code == 200


def test_login_logout_and_session_cookie_flags(client, fx, db):
    u = make_user(db, fx.fam)
    r = client.post("/api/v1/auth/login", json={"email": u.email, "password": PW}, headers=H)
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/api" in cookie
    assert client.get("/api/v1/auth/me").json()["email"] == u.email
    stored = db.execute(select(AuthSession)).scalars().all()
    assert all(len(s.token_hash) == 32 for s in stored)  # a hash is stored, never the token
    assert client.post("/api/v1/auth/logout", headers=H).status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401


def test_wrong_password_gives_one_generic_message_and_locks_after_five(client, fx, db):
    u = make_user(db, fx.fam)
    msgs = set()
    for _ in range(5):
        r = client.post(
            "/api/v1/auth/login", json={"email": u.email, "password": "nope nope nope"}, headers=H
        )
        assert r.status_code == 401
        msgs.add(r.json()["title"])
    unknown = client.post(
        "/api/v1/auth/login",
        json={"email": "ghost@example.com", "password": "nope nope nope"},
        headers=H,
    )
    assert unknown.json()["title"] in msgs and len(msgs) == 1  # unknown email looks the same
    locked = client.post("/api/v1/auth/login", json={"email": u.email, "password": PW}, headers=H)
    assert (
        locked.status_code == 429 and locked.json()["code"] == "ACCOUNT_LOCKED"
    )  # even the right password is refused
    db.refresh(u)
    u.locked_until = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    assert (
        client.post(
            "/api/v1/auth/login", json={"email": u.email, "password": PW}, headers=H
        ).status_code
        == 200
    )


def test_per_address_throttle(client, fx):
    codes = [
        client.post(
            "/api/v1/auth/login", json={"email": "x@example.com", "password": "y"}, headers=H
        ).status_code
        for _ in range(12)
    ]
    assert codes[-1] == 429 and codes[0] == 401


def test_changes_need_the_client_header(client, fx, db):
    u = make_user(db, fx.fam)
    r = client.post("/api/v1/auth/login", json={"email": u.email, "password": PW})
    assert r.status_code == 403 and r.json()["code"] == "CSRF"
    login(client, u)
    assert (
        client.post("/api/v1/projections/snapshot").status_code == 403
    )  # cookie alone is not enough
    assert client.post("/api/v1/projections/snapshot", headers=H).status_code == 200


def test_session_expiry_idle_and_revocation(client, fx, db):
    u = make_user(db, fx.fam)
    login(client, u)
    s = db.execute(select(AuthSession).where(AuthSession.user_id == u.id)).scalar_one()
    s.last_used_at = datetime.now(UTC) - timedelta(hours=13)
    db.commit()
    assert client.get("/api/v1/auth/me").status_code == 401  # idle too long
    login(client, u)
    db.execute(
        text(
            "UPDATE auth_sessions SET last_used_at = now(), expires_at = now() - interval '1 second' WHERE revoked_at IS NULL"
        )
    )
    db.commit()
    assert client.get("/api/v1/auth/me").status_code == 401  # absolute lifetime over


def test_deactivated_user_loses_access_at_once(client, fx, db):
    owner = make_user(db, fx.fam)
    other = make_user(db, fx.fam, role="VIEWER")
    c2 = TestClient(app, base_url="http://testserver")
    login(c2, other)
    assert c2.get("/api/v1/portfolio/summary").status_code == 200
    login(client, owner)
    acc = [
        a for a in client.get("/api/v1/family/access").json()["items"] if a["email"] == other.email
    ][0]
    assert (
        client.patch(
            f"/api/v1/family/access/{acc['id']}", json={"is_active": False}, headers=H
        ).status_code
        == 200
    )
    assert c2.get("/api/v1/portfolio/summary").status_code == 401


def test_change_password_revokes_other_sessions_and_forced_change(client, fx, db):
    u = make_user(db, fx.fam, must_change=True)
    login(client, u)
    assert client.get("/api/v1/portfolio/summary").json()["code"] == "PASSWORD_CHANGE_REQUIRED"
    assert client.get("/api/v1/auth/me").json()["must_change_password"] is True
    other = TestClient(app, base_url="http://testserver")
    login(other, u)
    r = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": "wrong wrong wrong", "new_password": "a brand new phrase 1"},
        headers=H,
    )
    assert r.status_code == 401
    r = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": PW, "new_password": "short"},
        headers=H,
    )
    assert r.json()["code"] == "WEAK_PASSWORD"
    r = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": PW, "new_password": "a brand new phrase 1"},
        headers=H,
    )
    assert r.status_code == 200
    assert (
        client.get("/api/v1/portfolio/summary").status_code == 200
    )  # this session stays signed in
    assert other.get("/api/v1/auth/me").status_code == 401  # the other device does not


# ------------------------------------------------------------------ roles
def test_viewer_reads_but_cannot_change_anything(client, fx, db):
    v = make_user(db, fx.fam, role="VIEWER")
    login(client, v)
    assert client.get("/api/v1/goals").status_code == 200
    for method, path in (
        ("post", "/api/v1/goals"),
        ("post", "/api/v1/fixed-deposits"),
        ("post", "/api/v1/sip/refresh"),
        ("post", "/api/v1/family/members"),
        ("post", "/api/v1/projections/snapshot"),
    ):
        r = getattr(client, method)(path, json={}, headers=H)
        assert r.status_code == 403 and r.json()["code"] == "READ_ONLY", path
    assert client.get("/api/v1/family/access").json()["code"] == "OWNER_ONLY"


def test_editor_changes_data_but_cannot_manage_access(client, fx, db):
    e = make_user(db, fx.fam, role="EDITOR")
    login(client, e)
    assert client.post("/api/v1/projections/snapshot", headers=H).status_code == 200
    assert client.get("/api/v1/family/access").status_code == 403
    assert (
        client.post("/api/v1/family/access", json={"email": "z@example.com"}, headers=H).status_code
        == 403
    )


# ------------------------------------------------------------------ the authorisation matrix
SCOPED_READS = [
    "/api/v1/portfolio/holdings", "/api/v1/portfolio/valuation", "/api/v1/portfolio/transactions", "/api/v1/family/members",
    "/api/v1/sip", "/api/v1/analytics/holdings", "/api/v1/analytics/trailing", "/api/v1/analytics/realised",
]  # fmt: skip
CLOSED_TO_SCOPED = [
    "/api/v1/goals", "/api/v1/allocations/holdings", "/api/v1/allocations/pending", "/api/v1/allocation-policies", "/api/v1/fixed-deposits",
    "/api/v1/projections", "/api/v1/projections/settings", "/api/v1/imports/history", "/api/v1/nav/status", "/api/v1/nav/jobs", "/api/v1/schemes",
    "/api/v1/family/access",
]  # fmt: skip


def test_member_limited_viewer_sees_only_their_member_on_every_endpoint(client, fx, db):
    v = make_user(db, fx.fam, role="VIEWER", scope="LISTED", members=[fx.a])
    login(client, v)
    for path in SCOPED_READS:
        r = client.get(path)
        assert r.status_code == 200, (path, r.text)
        assert "Bob" not in r.text, path
    assert names(client.get("/api/v1/portfolio/holdings")) == {"Alice"}
    assert names(client.get("/api/v1/portfolio/valuation")) == {"Alice"}
    assert names(client.get("/api/v1/portfolio/transactions"), "member") == {"Alice"}
    assert names(client.get("/api/v1/family/members"), "display_name") == {"Alice"}
    assert (
        client.get("/api/v1/portfolio/holdings?member_id=" + str(fx.b.id)).json()["items"] == []
    )  # asking for Bob gets nothing
    assert (
        client.get("/api/v1/portfolio/transactions?member_id=" + str(fx.b.id)).json()["total"] == 0
    )
    assert (
        client.get(f"/api/v1/analytics/returns-summary?scope=member&id={fx.b.id}").status_code
        == 404
    )
    assert (
        client.get(f"/api/v1/analytics/returns-summary?scope=holding&id={fx.hb.id}").status_code
        == 404
    )
    summary = client.get("/api/v1/portfolio/summary").json()
    assert summary["holdings_open"] == 1
    me = client.get("/api/v1/auth/me").json()
    assert me["scoped"] and [m["name"] for m in me["visible_members"]] == ["Alice"]


def test_member_limited_viewer_is_shut_out_of_family_level_pages(client, fx, db):
    v = make_user(db, fx.fam, role="VIEWER", scope="LISTED", members=[fx.a])
    login(client, v)
    for path in CLOSED_TO_SCOPED:
        r = client.get(path)
        assert r.status_code == 403 and r.json()["code"] in ("NOT_PERMITTED", "OWNER_ONLY"), path
    assert client.post("/api/v1/goals", json={}, headers=H).status_code == 403


def test_every_route_is_either_scoped_aware_or_closed_to_scoped_users():
    """Guards the allow-list: a new endpoint must be reviewed before a member-limited viewer can reach it."""
    from app.api.deps import SCOPED_OK

    real = {path for path, ops in app.openapi()["paths"].items() if "get" in ops}
    import re

    patterns = [re.compile("^" + re.sub(r"\{[^/]+\}", "[^/]+", p) + "$") for p in real]
    unknown = {
        p for p in SCOPED_OK if p != "/api/v1/family" and not any(r.match(p) for r in patterns)
    }
    assert not unknown, unknown
    assert not any(
        "goal" in p or "allocation" in p or "import" in p or "fixed" in p or "projection" in p
        for p in SCOPED_OK
    )


def test_unlisted_owner_scope_all_sees_everyone(client, fx, db):
    o = make_user(db, fx.fam)
    login(client, o)
    assert names(client.get("/api/v1/portfolio/holdings")) == {"Alice", "Bob"}


def test_a_user_of_another_family_sees_nothing_of_this_one(client, fx, db):
    other_fam = Family(name="Other")
    db.add(other_fam)
    db.flush()
    stranger = make_user(db, other_fam)
    login(client, stranger)
    assert client.get("/api/v1/portfolio/holdings").json()["items"] == []
    assert client.get("/api/v1/family/members").json()["items"] == []
    assert client.get(f"/api/v1/goals/{uuid.uuid4()}").status_code == 404


# ------------------------------------------------------------------ owner manages access
def test_owner_grants_resets_and_removes_access(client, fx, db):
    o = make_user(db, fx.fam)
    login(client, o)
    r = client.post(
        "/api/v1/family/access",
        json={
            "email": "Relative@Example.com",
            "role": "VIEWER",
            "scope": "LISTED",
            "member_ids": [str(fx.b.id)],
            "initial_password": "temporary phrase 77",
        },
        headers=H,
    )
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    rel = TestClient(app, base_url="http://testserver")
    assert (
        rel.post(
            "/api/v1/auth/login",
            json={"email": "relative@example.com", "password": "temporary phrase 77"},
            headers=H,
        ).status_code
        == 200
    )
    assert (
        rel.get("/api/v1/portfolio/summary").json()["code"] == "PASSWORD_CHANGE_REQUIRED"
    )  # must choose their own first
    assert (
        rel.post(
            "/api/v1/auth/change-password",
            json={
                "current_password": "temporary phrase 77",
                "new_password": "my own long phrase 9",
            },
            headers=H,
        ).status_code
        == 200
    )
    assert names(rel.get("/api/v1/portfolio/holdings")) == {"Bob"}
    # widen the scope, then reset the password: their session ends
    assert (
        client.patch(
            f"/api/v1/family/access/{aid}",
            json={"member_ids": [str(fx.a.id), str(fx.b.id)]},
            headers=H,
        ).status_code
        == 200
    )
    assert names(rel.get("/api/v1/portfolio/holdings")) == {"Alice", "Bob"}
    assert (
        client.post(
            f"/api/v1/family/access/{aid}/reset-password",
            json={"new_password": "another temporary 55"},
            headers=H,
        ).status_code
        == 200
    )
    assert rel.get("/api/v1/auth/me").status_code == 401
    assert client.delete(f"/api/v1/family/access/{aid}", headers=H).status_code == 200
    assert (
        rel.post(
            "/api/v1/auth/login",
            json={"email": "relative@example.com", "password": "another temporary 55"},
            headers=H,
        ).status_code
        == 401
    )
    actions = {
        a.action
        for a in db.execute(select(AuditLog).where(AuditLog.family_id == fx.fam.id)).scalars()
    }
    assert {"grant", "update", "reset_password", "remove"} <= actions
    assert all(
        a.user_id == o.id
        for a in db.execute(select(AuditLog).where(AuditLog.action == "grant")).scalars()
    )  # the actor is recorded


def test_grant_validation(client, fx, db):
    o = make_user(db, fx.fam)
    login(client, o)
    base = {"email": "n@example.com", "initial_password": "temporary phrase 77"}
    cases = [
        (
            {"role": "EDITOR", "scope": "LISTED", "member_ids": [str(fx.a.id)]},
            422,
        ),  # limited access must be viewer
        ({"role": "VIEWER", "scope": "LISTED", "member_ids": []}, 422),  # limited to nobody
        ({"role": "VIEWER", "scope": "LISTED", "member_ids": [str(uuid.uuid4())]}, 404),
        ({"role": "BOSS"}, 422),
        ({"role": "VIEWER", "initial_password": "weak"}, 422),
        ({"role": "VIEWER", "email": "not-an-email"}, 422),
        ({"role": "VIEWER", "email": o.email}, 409),  # already has access
    ]
    for extra, code in cases:
        assert (
            client.post("/api/v1/family/access", json={**base, **extra}, headers=H).status_code
            == code
        ), extra


def test_cannot_remove_or_demote_the_last_owner(client, fx, db):
    o = make_user(db, fx.fam)
    login(client, o)
    me = client.get("/api/v1/family/access").json()["items"][0]
    for call in (
        lambda: client.delete(f"/api/v1/family/access/{me['id']}", headers=H),
        lambda: client.patch(
            f"/api/v1/family/access/{me['id']}", json={"role": "VIEWER"}, headers=H
        ),
        lambda: client.patch(
            f"/api/v1/family/access/{me['id']}", json={"is_active": False}, headers=H
        ),
    ):
        r = call()
        assert r.status_code == 409 and r.json()["code"] == "LAST_OWNER"
    second = make_user(db, fx.fam)  # with a second owner the first can step down
    assert (
        client.patch(
            f"/api/v1/family/access/{me['id']}", json={"role": "EDITOR"}, headers=H
        ).status_code
        == 200
    )
    assert second.id


def test_audit_rows_from_services_are_attributed_to_the_signed_in_user(client, fx, db):
    e = make_user(db, fx.fam, role="EDITOR")
    login(client, e)
    r = client.post(
        "/api/v1/goals", json={"name": "Audited", "category": "OTHER", "kind": "OPEN"}, headers=H
    )
    assert r.status_code in (200, 201), r.text
    row = (
        db.execute(
            select(AuditLog)
            .where(AuditLog.entity_type == "goal", AuditLog.action == "create")
            .order_by(AuditLog.at.desc())
        )
        .scalars()
        .first()
    )
    assert row.user_id == e.id


def test_audit_log_stays_append_only(db, fx):
    db.add(AuditLog(family_id=fx.fam.id, entity_type="t", action="a"))
    db.commit()
    with pytest.raises(Exception):  # noqa: B017
        db.execute(text("UPDATE audit_logs SET action = 'x'"))
    db.rollback()
