from tests.conftest import run_alembic


def test_upgrade_downgrade_upgrade_roundtrip(scratch_db_url):
    for args in (["upgrade", "head"], ["downgrade", "base"], ["upgrade", "head"]):
        r = run_alembic(scratch_db_url, *args)
        assert r.returncode == 0, f"{args}: {r.stderr}"


def test_models_match_migrations_no_drift(scratch_db_url):
    run_alembic(scratch_db_url, "upgrade", "head")
    r = run_alembic(scratch_db_url, "check")
    assert r.returncode == 0, r.stdout + r.stderr
