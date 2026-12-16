"""Tests run against a throwaway PostgreSQL database created from the same server as DATABASE_URL.
The dev database is never touched."""

import os
import subprocess
import sys
import uuid

import psycopg
import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _admin_conninfo(url) -> str:
    return (
        f"host={url.host} port={url.port or 5432} user={url.username} "
        f"password={url.password} dbname=postgres"
    )


def run_alembic(db_url: str, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "DATABASE_URL": db_url}
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
    )


@pytest.fixture(scope="session")
def scratch_db_url():
    base = make_url(os.environ["DATABASE_URL"])
    name = f"wp_test_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(_admin_conninfo(base), autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    url = base.set(database=name).render_as_string(hide_password=False)
    yield url
    with psycopg.connect(_admin_conninfo(base), autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture(scope="session")
def migrated_url(scratch_db_url):
    result = run_alembic(scratch_db_url, "upgrade", "head")
    assert result.returncode == 0, result.stderr
    return scratch_db_url


@pytest.fixture
def db(migrated_url):
    engine = create_engine(migrated_url, future=True)
    with Session(engine) as session:
        yield session
        session.rollback()
    engine.dispose()
