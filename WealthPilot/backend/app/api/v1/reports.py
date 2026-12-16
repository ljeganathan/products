from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import current_family, member_scope, require_owner
from app.core.errors import ServiceError
from app.db.session import get_db
from app.models.foundation import Family
from app.services import audit_view, exports
from app.services.auth_service import Principal
from app.services.capital_gains import CapitalGainsService

router = APIRouter(tags=["reports"])
Db = Annotated[Session, Depends(get_db)]
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class TaxRuleIn(BaseModel):
    asset_class: str
    effective_from: date
    long_term_months: int
    stcg_rate: str | None = None
    ltcg_rate: str | None = None
    ltcg_exempt_per_fy: str | None = None
    note: str | None = None


@router.get("/reports/capital-gains")
def capital_gains(
    db: Db,
    fy: str | None = None,
    family: Family = Depends(current_family),
    members=Depends(member_scope),
):
    return CapitalGainsService(db, family.id, members=members).report(fy)


@router.get("/reports/tax-rules")
def tax_rules(db: Db, family: Family = Depends(current_family)):
    return {"items": CapitalGainsService(db, family.id).list_rules()}


@router.put("/reports/tax-rules")
def save_tax_rule(body: TaxRuleIn, db: Db, p: Principal = Depends(require_owner)):
    return CapitalGainsService(db, p.family.id, p.user.id if p.user else None).save_rule(
        body.model_dump(mode="json")
    )


@router.delete("/reports/tax-rules/{rule_id}")
def delete_tax_rule(rule_id: UUID, db: Db, p: Principal = Depends(require_owner)):
    CapitalGainsService(db, p.family.id, p.user.id if p.user else None).delete_rule(rule_id)
    return {"ok": True}


@router.get("/reports/export/{kind}")
def export(
    kind: str,
    db: Db,
    fy: str | None = None,
    family: Family = Depends(current_family),
    members=Depends(member_scope),
):
    if kind == "holdings":
        data = exports.holdings_xlsx(db, family.id, members)
    elif kind == "transactions":
        data = exports.transactions_xlsx(db, family.id, members)
    elif kind == "capital-gains":
        data = exports.capital_gains_xlsx(db, family.id, members, fy)
    else:
        raise ServiceError("NOT_FOUND", "Unknown export", 404)
    name = f"wealthpilot-{kind}-{date.today().isoformat()}.xlsx"
    return Response(
        data,
        media_type=XLSX,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/audit-log")
def audit_log(
    db: Db,
    entity_type: str | None = None,
    action: str | None = None,
    user_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    p: Principal = Depends(require_owner),
):
    return audit_view.list_events(
        db, p.family.id, entity_type, action, user_id, date_from, date_to, limit, offset
    )
