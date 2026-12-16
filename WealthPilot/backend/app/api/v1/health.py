from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app import __version__
from app.db.session import get_db
from app.services.health import check_readiness

router = APIRouter(tags=["health"])


@router.get("/health")
def liveness() -> dict:
    """Process is up. Does not touch the database."""
    return {"status": "ok", "version": __version__}


@router.get("/health/ready")
def readiness(response: Response, db: Session = Depends(get_db)) -> dict:
    """Database reachable AND schema at the expected migration head."""
    try:
        detail = check_readiness(db)
    except Exception:  # noqa: BLE001 - report not-ready, never leak internals
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "unavailable", "database": "error"}
    if not detail["migrations_up_to_date"]:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "migrations_pending", **detail}
    return {"status": "ready", **detail}
