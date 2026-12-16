import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.main import app


def test_liveness_does_not_need_database():
    client = TestClient(app)
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


@pytest.fixture
def client(migrated_url):
    engine = create_engine(migrated_url, future=True)

    def _db():
        with Session(engine) as s:
            yield s

    app.dependency_overrides[get_db] = _db
    yield TestClient(app)
    app.dependency_overrides.clear()
    engine.dispose()


def test_readiness_ok_when_migrated(client):
    r = client.get("/api/v1/health/ready")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ready"
    assert body["migrations_up_to_date"] is True
    assert body["postgres_version"].startswith("16")


def test_readiness_503_when_database_unreachable():
    bad = create_engine("postgresql+psycopg://x:y@127.0.0.1:1/none", future=True)

    def _db():
        with Session(bad) as s:
            yield s

    app.dependency_overrides[get_db] = _db
    try:
        r = TestClient(app).get("/api/v1/health/ready")
    finally:
        app.dependency_overrides.clear()
    assert r.status_code == 503
    assert r.json()["status"] == "unavailable"
    assert "password" not in r.text.lower()  # never leak connection details
