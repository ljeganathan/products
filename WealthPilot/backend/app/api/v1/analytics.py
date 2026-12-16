from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import current_family, member_scope
from app.core.errors import ServiceError
from app.db.session import get_db
from app.models.foundation import Family
from app.services import analytics

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/returns-summary")
def returns_summary(
    scope: str = "family",
    id: str | None = None,
    as_of: date | None = None,
    db: Session = Depends(get_db),
    family: Family = Depends(current_family),
    members: frozenset | None = Depends(member_scope),
) -> dict:
    return analytics.returns_summary(db, family.id, scope, id, as_of, members)


@router.get("/fd-comparison")
def fd_comparison(
    scope: str = "family",
    id: str | None = None,
    fd_rate: str = Query("0.07"),
    compounding: str = "quarterly",
    as_of: date | None = None,
    db: Session = Depends(get_db),
    family: Family = Depends(current_family),
    members: frozenset | None = Depends(member_scope),
) -> dict:
    try:
        rate = Decimal(fd_rate)
    except InvalidOperation:
        raise ServiceError("BAD_RATE", "fd_rate must be a decimal such as 0.07", 422) from None
    return analytics.fd_comparison(db, family.id, scope, id, rate, compounding, as_of, members)


@router.get("/holdings")
def holdings(
    db: Session = Depends(get_db),
    family: Family = Depends(current_family),
    members: frozenset | None = Depends(member_scope),
) -> dict:
    return {"items": analytics.holdings_table(db, family.id, members)}


@router.get("/trailing")
def trailing(
    db: Session = Depends(get_db),
    family: Family = Depends(current_family),
    members: frozenset | None = Depends(member_scope),
) -> dict:
    return {"items": analytics.trailing_returns(db, family.id, members)}


@router.get("/concentration")
def concentration(
    db: Session = Depends(get_db),
    family: Family = Depends(current_family),
    members: frozenset | None = Depends(member_scope),
) -> dict:
    return analytics.concentration_report(db, family.id, members)


@router.get("/realised")
def realised(
    db: Session = Depends(get_db),
    family: Family = Depends(current_family),
    members: frozenset | None = Depends(member_scope),
) -> dict:
    return analytics.realised_report(db, family.id, members)
