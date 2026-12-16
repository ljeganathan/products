"""First-run setup needs a database with no users, so it gets its own throwaway database."""

import uuid

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.main import app
from app.models.foundation import Family, FamilyAccess, FamilyMember, User
from app.services import auth_service
from tests.conftest import _admin_conninfo, run_alembic

H = {"X-WP-Client": "web"}


@pytest.fixture
def empty_db():
    import os

    base = make_url(os.environ["DATABASE_URL"])
    name = f"wp_setup_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(_admin_conninfo(base), autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    url = base.set(database=name).render_as_string(hide_password=False)
    assert run_alembic(url, "upgrade", "head").returncode == 0
    engine = create_engine(url, future=True)
    with Session(engine) as s:
        yield s
    engine.dispose()
    with psycopg.connect(_admin_conninfo(base), autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def test_first_run_creates_the_owner_of_the_existing_family_once(empty_db):
    auth_service.clear_throttle()
    fam = Family(name="Existing family")
    empty_db.add(fam)
    empty_db.flush()
    member = FamilyMember(family_id=fam.id, display_name="Already imported")
    empty_db.add(member)
    empty_db.commit()
    app.dependency_overrides[get_db] = lambda: empty_db
    try:
        c = TestClient(app, base_url="http://testserver")
        assert c.get("/api/v1/auth/status").json() == {"auth_enabled": True, "setup_required": True}
        assert (
            c.get("/api/v1/portfolio/summary").status_code == 401
        )  # nothing is readable before the owner exists
        assert (
            c.post(
                "/api/v1/auth/setup",
                json={"email": "owner@example.com", "password": "weak"},
                headers=H,
            ).status_code
            == 422
        )
        assert (
            c.post(
                "/api/v1/auth/setup",
                json={"email": "owner@example.com", "password": "tulip river lamp 42"},
            ).status_code
            == 403
        )  # no client header
        r = c.post(
            "/api/v1/auth/setup",
            json={"email": "owner@example.com", "password": "tulip river lamp 42"},
            headers=H,
        )
        assert r.status_code == 201 and "wp_session" in r.headers["set-cookie"]
        me = c.get("/api/v1/auth/me").json()
        assert (
            me["role"] == "OWNER" and me["family"]["name"] == "Existing family"
        )  # adopted, not a new empty family
        assert [m["name"] for m in me["visible_members"]] == ["Already imported"]
        assert empty_db.scalar(select(Family.id).where(Family.name == "My Family")) is None
        # a second attempt, even with a different email, is refused
        c2 = TestClient(app, base_url="http://testserver")
        r2 = c2.post(
            "/api/v1/auth/setup",
            json={"email": "intruder@example.com", "password": "another long phrase 8"},
            headers=H,
        )
        assert r2.status_code == 409 and r2.json()["code"] == "SETUP_DONE"
        assert c2.get("/api/v1/auth/status").json()["setup_required"] is False
        assert (
            empty_db.scalar(select(FamilyAccess.role)) == "OWNER"
            and empty_db.scalar(select(User.email)) == "owner@example.com"
        )
    finally:
        app.dependency_overrides.clear()
