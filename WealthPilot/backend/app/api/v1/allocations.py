from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import current_family
from app.db.session import get_db
from app.models.foundation import Family
from app.services.allocation_service import AllocationService

router = APIRouter(tags=["allocations"])


class RuleItem(BaseModel):
    bucket: str = "GOAL"  # GENERAL or GOAL
    goal_id: str | None = None
    percent: Annotated[str, Field(description="decimal string")]


class RuleIn(BaseModel):
    rule: list[RuleItem] | None = None  # null/empty clears the rule


class DistItem(BaseModel):
    bucket: str  # GENERAL or GOAL
    goal_id: str | None = None
    units: str


class ResolveIn(BaseModel):
    distribution: list[DistItem]
    reason: str | None = None


class PolicyIn(BaseModel):
    rule: str
    params: dict = {}


def _a(db: Session, fam: Family) -> AllocationService:
    return AllocationService(db, fam.id)


@router.get("/allocations/holdings")
def overview(db: Session = Depends(get_db), fam: Family = Depends(current_family)) -> dict:
    return {"items": _a(db, fam).holdings_overview()}


@router.get("/allocations/holdings/{holding_id}")
def holding_split(
    holding_id: str, db: Session = Depends(get_db), fam: Family = Depends(current_family)
) -> dict:
    a = _a(db, fam)
    return {**a.holding_split(holding_id), "history": a.history(holding_id=holding_id, limit=30)}


@router.get("/allocations/pending")
def pending(db: Session = Depends(get_db), fam: Family = Depends(current_family)) -> dict:
    return {"items": _a(db, fam).pending_list()}


@router.post("/allocations/pending/{holding_id}/resolve")
def resolve(
    holding_id: str,
    body: ResolveIn,
    db: Session = Depends(get_db),
    fam: Family = Depends(current_family),
) -> dict:
    items = [
        {
            "bucket": "GENERAL" if i.bucket == "GENERAL" else (i.goal_id or ""),
            "goal_id": i.goal_id,
            "units": i.units,
        }
        for i in body.distribution
    ]
    return _a(db, fam).resolve_pending(holding_id, items, body.reason)


@router.put("/allocations/holdings/{holding_id}/split-rule")
def set_rule(
    holding_id: str,
    body: RuleIn,
    db: Session = Depends(get_db),
    fam: Family = Depends(current_family),
) -> dict:
    rule = [
        {"bucket": i.bucket, "goal_id": i.goal_id, "percent": i.percent} for i in (body.rule or [])
    ]
    return _a(db, fam).set_split_rule(holding_id, rule)


@router.post("/allocations/holdings/{holding_id}/resplit")
def resplit(
    holding_id: str, db: Session = Depends(get_db), fam: Family = Depends(current_family)
) -> dict:
    return _a(db, fam).resplit(holding_id)


@router.get("/allocation-policies")
def get_policy(db: Session = Depends(get_db), fam: Family = Depends(current_family)) -> dict:
    p = _a(db, fam).default_policy()
    db.commit()
    return {"rule": p.rule, "params": p.params, "version": p.version, "name": p.name,
            "options": [{"rule": "PROPORTIONAL", "label": "Share it out evenly (recommended)", "detail": "Every goal and General loses units in proportion to what it holds."},
                        {"rule": "GENERAL_FIRST_THEN_PENDING", "label": "Protect goals", "detail": "Take from General first; anything more waits for your decision."},
                        {"rule": "ASK", "label": "Always ask me", "detail": "Nothing changes until you decide which goal each redemption belongs to."},
                        {"rule": "NAMED_GOAL_ORDER", "label": "Use my order", "detail": "Take from the buckets in an order you choose."}]}  # fmt: skip


@router.put("/allocation-policies")
def put_policy(
    body: PolicyIn, db: Session = Depends(get_db), fam: Family = Depends(current_family)
) -> dict:
    p = _a(db, fam).set_policy(body.rule, body.params)
    return {"rule": p.rule, "params": p.params, "version": p.version}


@router.get("/allocations/integrity")
def integrity(
    db: Session = Depends(get_db),
    fam: Family = Depends(current_family),
    _: Annotated[None, Query(include_in_schema=False)] = None,
) -> dict:
    bad = _a(db, fam).check_invariants()
    return {"ok": not bad, "violations": bad}
