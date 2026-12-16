from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import current_family
from app.db.session import get_db
from app.domain.allocation import GENERAL
from app.models.foundation import Family
from app.services.allocation_service import AllocationService
from app.services.goals_service import GoalsService

router = APIRouter(tags=["goals"])
Num = Annotated[Decimal | str, Field(description="Decimal as a string, e.g. '12.5'")]


class GoalIn(BaseModel):
    name: str | None = None
    kind: str | None = None  # TARGET (default) or OPEN
    planned_mix: dict[str, str] | None = None
    category: str | None = None
    priority: int | None = None
    notes: str | None = None
    status: str | None = None
    owner_member_id: str | None = None
    beneficiary_ids: list[str] | None = None
    target_amount_today: Num | None = None
    target_date: str | None = None
    inflation_mode: str | None = None
    inflation_rate: Num | None = None
    expected_return_conservative: Num | None = None
    expected_return_base: Num | None = None
    expected_return_optimistic: Num | None = None
    sip_step_up_pct: Num | None = None
    planned_monthly_sip: Num | None = None

    def given(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)


class MoveIn(BaseModel):
    holding_id: str
    units: Num | None = None
    percent: Num | None = None
    source: str = GENERAL  # GENERAL or a goal id (for allocations)
    to_goal_id: str | None = None  # for transfers; omit or "GENERAL" to release
    reason: str | None = None


class ContributionIn(BaseModel):
    kind: str = "PLANNED"
    amount: Num
    contribution_date: str | None = None
    member_id: str | None = None
    note: str | None = None


def _g(db: Session, fam: Family) -> GoalsService:
    return GoalsService(db, fam.id)


def _a(db: Session, fam: Family) -> AllocationService:
    return AllocationService(db, fam.id)


@router.get("/goals")
def list_goals(
    include_archived: bool = False,
    db: Session = Depends(get_db),
    fam: Family = Depends(current_family),
) -> dict:
    return {"items": _g(db, fam).list_goals(include_archived), "summary": _g(db, fam).summary()}


@router.post("/goals", status_code=201)
def create_goal(
    body: GoalIn, db: Session = Depends(get_db), fam: Family = Depends(current_family)
) -> dict:
    return _g(db, fam).create(body.given())


@router.get("/goals/{goal_id}")
def get_goal(
    goal_id: str, db: Session = Depends(get_db), fam: Family = Depends(current_family)
) -> dict:
    return _g(db, fam).detail(goal_id)


@router.put("/goals/{goal_id}")
def update_goal(
    goal_id: str, body: GoalIn, db: Session = Depends(get_db), fam: Family = Depends(current_family)
) -> dict:
    return _g(db, fam).update(goal_id, body.given())


@router.delete("/goals/{goal_id}")
def archive_goal(
    goal_id: str, db: Session = Depends(get_db), fam: Family = Depends(current_family)
) -> dict:
    return _g(db, fam).archive(goal_id)


@router.post("/goals/{goal_id}/allocations")
def allocate(
    goal_id: str, body: MoveIn, db: Session = Depends(get_db), fam: Family = Depends(current_family)
) -> dict:
    _g(db, fam).get(goal_id)
    return _a(db, fam).move(
        body.holding_id, body.source, goal_id, body.units, body.percent, body.reason
    )


@router.post("/goals/{goal_id}/transfers")
def transfer(
    goal_id: str, body: MoveIn, db: Session = Depends(get_db), fam: Family = Depends(current_family)
) -> dict:
    _g(db, fam).get(goal_id)
    return _a(db, fam).move(
        body.holding_id, goal_id, body.to_goal_id or GENERAL, body.units, body.percent, body.reason
    )


@router.post("/goals/{goal_id}/release")
def release(
    goal_id: str, body: MoveIn, db: Session = Depends(get_db), fam: Family = Depends(current_family)
) -> dict:
    _g(db, fam).get(goal_id)
    return _a(db, fam).move(
        body.holding_id, goal_id, GENERAL, body.units, body.percent, body.reason
    )


@router.get("/goals/{goal_id}/history")
def goal_history(
    goal_id: str, db: Session = Depends(get_db), fam: Family = Depends(current_family)
) -> dict:
    g = _g(db, fam).get(goal_id)
    return {"items": _a(db, fam).history(goal_id=g.id)}


@router.get("/goals/{goal_id}/contributions")
def contributions(
    goal_id: str, db: Session = Depends(get_db), fam: Family = Depends(current_family)
) -> dict:
    return {"items": _g(db, fam).contributions(goal_id)}


@router.post("/goals/{goal_id}/contributions", status_code=201)
def add_contribution(
    goal_id: str,
    body: ContributionIn,
    db: Session = Depends(get_db),
    fam: Family = Depends(current_family),
) -> dict:
    return _g(db, fam).add_contribution(goal_id, body.model_dump())
