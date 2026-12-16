from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.orm import Session


def _alembic_ini() -> Path | None:
    """Next to the source tree in development; in the production image the package is installed
    elsewhere and alembic.ini sits in the working directory (/app)."""
    for p in (Path(__file__).resolve().parents[2] / "alembic.ini", Path.cwd() / "alembic.ini"):
        if p.is_file():
            return p
    return None


def expected_migration_head() -> str | None:
    ini = _alembic_ini()
    if ini is None:
        return None
    cfg = Config(str(ini))
    cfg.set_main_option("script_location", str(ini.parent / "alembic"))
    return ScriptDirectory.from_config(cfg).get_current_head()


def check_readiness(db: Session) -> dict:
    """DB reachable and migrated to the code's head revision."""
    db.execute(text("SELECT 1"))
    server_version = db.execute(text("SHOW server_version")).scalar_one()
    current = db.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
    expected = expected_migration_head()
    return {
        "database": "ok",
        "postgres_version": server_version,
        "migration_current": current,
        "migration_expected": expected,
        "migrations_up_to_date": current == expected,
    }
