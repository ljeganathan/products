from collections.abc import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

_settings = get_settings()

engine = create_engine(_settings.database_url, pool_pre_ping=True, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request; services own commit/rollback."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@event.listens_for(Session, "before_flush")
def _attribute_audit_rows(session: Session, _ctx, _instances) -> None:
    """Audit rows written while handling a signed-in request name that user, without every service having to pass it."""
    uid = session.info.get("user_id")
    if uid is None:
        return
    from app.models.foundation import AuditLog

    for obj in session.new:
        if isinstance(obj, AuditLog) and obj.user_id is None:
            obj.user_id = uid
