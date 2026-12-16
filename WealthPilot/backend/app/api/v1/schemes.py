from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ServiceError
from app.db.session import get_db
from app.models.ledger import Amc, MutualFundScheme
from app.services import scheme_master

router = APIRouter(prefix="/schemes", tags=["schemes"])


@router.get("")
def search(
    q: str = Query("", max_length=100),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> dict:
    stmt = select(MutualFundScheme.id, MutualFundScheme.display_name, MutualFundScheme.plan, MutualFundScheme.option,
                  MutualFundScheme.isin_growth, Amc.name).join(Amc, Amc.id == MutualFundScheme.amc_id)  # fmt: skip
    for tok in q.lower().split():
        stmt = stmt.where(func.lower(MutualFundScheme.display_name).contains(tok))
    rows = db.execute(stmt.order_by(MutualFundScheme.display_name).limit(limit)).all()
    return {
        "items": [
            {"id": str(i), "display_name": d, "plan": p, "option": o, "isin": isin, "amc": amc}
            for i, d, p, o, isin, amc in rows
        ]
    }


@router.get("/master/status")
def master_status(db: Session = Depends(get_db)) -> dict:
    return {"schemes": db.scalar(select(func.count()).select_from(MutualFundScheme)) or 0,
            "amcs": db.scalar(select(func.count()).select_from(Amc)) or 0}  # fmt: skip


@router.post("/master/refresh")
def refresh_master(db: Session = Depends(get_db)) -> dict:
    """Download the AMFI scheme master (official NAVAll.txt) and upsert schemes/AMCs/ISINs."""
    try:
        return scheme_master.refresh_master(db)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        raise ServiceError(
            "AMFI_REFRESH_FAILED", f"Could not load AMFI scheme master: {type(exc).__name__}", 502
        ) from exc
