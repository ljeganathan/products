from datetime import date

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_family, member_scope
from app.core.errors import ServiceError
from app.db.session import get_db
from app.models.foundation import Family, FamilyMember
from app.models.ledger import Amc, Folio, Holding, MutualFundScheme, Platform, Transaction
from app.services import overview as overview_service
from app.services import valuation

router = APIRouter(tags=["portfolio"])


class PlatformIn(BaseModel):
    platform_id: str | None


@router.get("/platforms")
def platforms(db: Session = Depends(get_db)) -> dict:
    rows = db.execute(select(Platform).where(Platform.is_active).order_by(Platform.name)).scalars()
    return {"items": [{"id": str(p.id), "code": p.code, "name": p.name} for p in rows]}


@router.get("/portfolio/holdings")
def holdings(
    include_exited: bool = False,
    member_id: str | None = None,
    db: Session = Depends(get_db),
    family: Family = Depends(current_family),
    members: frozenset | None = Depends(member_scope),
) -> dict:
    q = (select(Holding, MutualFundScheme, Folio, FamilyMember, Amc, Platform)
         .join(MutualFundScheme, MutualFundScheme.id == Holding.scheme_id)
         .join(Folio, Folio.id == Holding.folio_id).join(FamilyMember, FamilyMember.id == Holding.member_id)
         .join(Amc, Amc.id == MutualFundScheme.amc_id).outerjoin(Platform, Platform.id == Holding.platform_id)
         .where(Holding.family_id == family.id))  # fmt: skip
    if not include_exited:
        q = q.where(Holding.status == "ACTIVE")
    if member_id:
        q = q.where(Holding.member_id == member_id)
    if members is not None:
        q = q.where(Holding.member_id.in_(members))
    items = []
    for h, s, f, m, a, p in db.execute(
        q.order_by(FamilyMember.display_name, MutualFundScheme.display_name)
    ):
        items.append({
            "id": str(h.id), "member": m.display_name, "member_id": str(m.id), "pan_masked": f"XXXXXX{m.pan_last4}" if m.pan_last4 else None,
            "scheme": s.display_name, "amc": a.name, "isin": s.isin_growth, "asset_class": s.asset_class,
            "folio_masked": f"XXXXXXX{f.folio_last4}", "units": str(h.units), "status": h.status,
            "platform": p.name if p else None, "platform_id": str(p.id) if p else None, "platform_source": h.platform_source,
            "first_txn_date": h.first_txn_date.isoformat() if h.first_txn_date else None,
        })  # fmt: skip
    return {"items": items}


@router.patch("/portfolio/holdings/{holding_id}/platform")
def set_platform(
    holding_id: str,
    body: PlatformIn,
    db: Session = Depends(get_db),
    family: Family = Depends(current_family),
) -> dict:
    h = db.execute(
        select(Holding).where(Holding.id == holding_id, Holding.family_id == family.id)
    ).scalar_one_or_none()
    if h is None:
        raise ServiceError("HOLDING_NOT_FOUND", "Holding not found", 404)
    if body.platform_id and not db.get(Platform, body.platform_id):
        raise ServiceError("PLATFORM_NOT_FOUND", "Platform not found", 404)
    h.platform_id, h.platform_source = body.platform_id, ("USER" if body.platform_id else "UNSET")
    db.commit()
    return {
        "id": str(h.id),
        "platform_id": str(h.platform_id) if h.platform_id else None,
        "platform_source": h.platform_source,
    }


@router.get("/portfolio/transactions")
def transactions(
    member_id: str | None = None, holding_id: str | None = None, txn_type: str | None = None, platform_id: str | None = None,
    date_from: date | None = None, date_to: date | None = None, include_voided: bool = False,
    limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
    db: Session = Depends(get_db), family: Family = Depends(current_family),
    members: frozenset | None = Depends(member_scope),
) -> dict:  # fmt: skip
    q = (select(Transaction, MutualFundScheme.display_name, FamilyMember.display_name, Folio.folio_last4)
         .join(Holding, Holding.id == Transaction.holding_id).join(MutualFundScheme, MutualFundScheme.id == Holding.scheme_id)
         .join(Folio, Folio.id == Holding.folio_id).join(FamilyMember, FamilyMember.id == Transaction.member_id)
         .where(Transaction.family_id == family.id))  # fmt: skip
    if members is not None:
        q = q.where(Transaction.member_id.in_(members))
    if not include_voided:
        q = q.where(Transaction.status == "ACTIVE")
    for col, val in (
        (Transaction.member_id, member_id),
        (Transaction.holding_id, holding_id),
        (Transaction.txn_type, txn_type),
        (Holding.platform_id, platform_id),
    ):
        if val:
            q = q.where(col == val)
    if date_from:
        q = q.where(Transaction.txn_date >= date_from)
    if date_to:
        q = q.where(Transaction.txn_date <= date_to)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = db.execute(
        q.order_by(Transaction.txn_date.desc(), Transaction.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return {"total": total, "items": [{
        "id": str(t.id), "date": t.txn_date.isoformat(), "type": t.txn_type, "scheme": sn, "member": mn,
        "folio_masked": f"XXXXXXX{l4}", "units": str(t.units), "nav": str(t.nav) if t.nav is not None else None,
        "amount": str(t.gross_amount), "net_cash_flow": str(t.net_cash_flow), "is_cash_flow": t.is_cash_flow,
        "description": t.original_description, "status": t.status, "batch_id": str(t.import_batch_id) if t.import_batch_id else None,
    } for t, sn, mn, l4 in rows]}  # fmt: skip


def _public(items: list[dict]) -> list[dict]:
    return [{k: v for k, v in i.items() if not k.startswith("_")} for i in items]


@router.get("/portfolio/valuation")
def valuation_list(
    include_exited: bool = False,
    member_id: str | None = None,
    db: Session = Depends(get_db),
    family: Family = Depends(current_family),
    members: frozenset | None = Depends(member_scope),
) -> dict:
    return {
        "items": _public(
            valuation.holdings_valuation(db, family.id, include_exited, member_id, members)
        )
    }


@router.get("/portfolio/summary")
def portfolio_summary(
    db: Session = Depends(get_db),
    family: Family = Depends(current_family),
    members: frozenset | None = Depends(member_scope),
) -> dict:
    return valuation.summary(db, family.id, members)


@router.get("/portfolio/value-history")
def value_history(
    db: Session = Depends(get_db),
    family: Family = Depends(current_family),
    members: frozenset | None = Depends(member_scope),
) -> dict:
    return valuation.value_history(db, family.id, members=members)


@router.get("/portfolio/overview")
def portfolio_overview(
    db: Session = Depends(get_db),
    family: Family = Depends(current_family),
    members: frozenset | None = Depends(member_scope),
) -> dict:
    """Mutual funds and fixed deposits together: the dashboard's headline numbers."""
    return overview_service.overview(db, family.id, members)
