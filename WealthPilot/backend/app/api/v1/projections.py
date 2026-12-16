from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import current_family
from app.db.session import get_db
from app.models.foundation import Family
from app.services.fd_service import FDService
from app.services.projection_service import ProjectionService, calculate

router = APIRouter(tags=["projections"])


class FDIn(BaseModel):
    bank: str | None = None
    label: str | None = None
    member_id: str | None = None
    goal_id: str | None = None
    principal: str | None = None
    interest_rate: str | None = None  # as a fraction, 0.0715 = 7.15%
    compounding: str | None = None
    start_date: str | None = None
    maturity_date: str | None = None
    maturity_amount: str | None = None
    notes: str | None = None

    def given(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)


class FDClose(BaseModel):
    closed_on: str | None = None
    closed_amount: str | None = None


class Scenarios(BaseModel):
    scenarios: dict[str, dict[str, str]]


class CalcIn(BaseModel):
    mode: str
    amount: str
    rate: str
    years: str = "0"
    extra_months: str = "0"
    compounding: str = "quarterly"
    step_up: str = "0"
    inflation: str | None = None
    compare_rate: str | None = None
    target: str | None = None


Fam = Annotated[Family, Depends(current_family)]
Db = Annotated[Session, Depends(get_db)]


def _fd(db: Session, fam: Family) -> FDService:
    return FDService(db, fam.id)


def _p(db: Session, fam: Family) -> ProjectionService:
    return ProjectionService(db, fam.id)


@router.get("/fixed-deposits")
def list_fds(fam: Fam, db: Db, include_closed: bool = False):
    return _fd(db, fam).list_deposits(include_closed)


@router.post("/fixed-deposits", status_code=201)
def create_fd(body: FDIn, fam: Fam, db: Db):
    return _fd(db, fam).create(body.given())


@router.patch("/fixed-deposits/{fd_id}")
def update_fd(fd_id: str, body: FDIn, fam: Fam, db: Db):
    return _fd(db, fam).update(fd_id, body.given())


@router.post("/fixed-deposits/{fd_id}/close")
def close_fd(fd_id: str, body: FDClose, fam: Fam, db: Db):
    return _fd(db, fam).close(fd_id, body.model_dump(exclude_unset=True))


@router.get("/projections")
def projections_summary(fam: Fam, db: Db):
    return _p(db, fam).summary()


@router.get("/projections/settings")
def scenario_settings(fam: Fam, db: Db):
    return _p(db, fam).settings()


@router.put("/projections/settings")
def set_scenario_settings(body: Scenarios, fam: Fam, db: Db):
    return _p(db, fam).set_settings(body.model_dump())


@router.post("/projections/snapshot")
def snapshot(fam: Fam, db: Db):
    return _p(db, fam).snapshot()


@router.get("/goals/{goal_id}/projection")
def goal_projection(goal_id: str, fam: Fam, db: Db, monthly_sip: str | None = None):
    return _p(db, fam).goal_projection(goal_id, monthly_sip)


@router.post("/tools/calculator")
def calculator(body: CalcIn):
    return calculate(body.model_dump())
