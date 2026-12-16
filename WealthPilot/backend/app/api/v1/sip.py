from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import current_family, member_scope
from app.db.session import get_db
from app.models.foundation import Family
from app.services.sip_service import SipService

router = APIRouter(prefix="/sip", tags=["sip"])
Fam = Annotated[Family, Depends(current_family)]
Scope = Annotated[frozenset | None, Depends(member_scope)]
Db = Annotated[Session, Depends(get_db)]


class SipIn(BaseModel):
    holding_id: str | None = None
    amount: str | None = None
    day_of_month: int | None = None
    start_date: str | None = None
    end_date: str | None = None
    status: str | None = None
    instalments_total: int | None = None
    note: str | None = None

    def given(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)


@router.get("")
def list_sips(fam: Fam, db: Db, members: Scope, include_ended: bool = True):
    return SipService(db, fam.id, members=members).list_schedules(include_ended)


@router.get("/upcoming")
def upcoming(fam: Fam, db: Db, members: Scope, days: int = 45):
    return SipService(db, fam.id, members=members).upcoming(min(max(days, 1), 120))


@router.post("/refresh")
def refresh(fam: Fam, db: Db):
    return SipService(db, fam.id).refresh()


@router.post("", status_code=201)
def create(body: SipIn, fam: Fam, db: Db):
    return SipService(db, fam.id).create(body.given())


@router.patch("/{sip_id}")
def update(sip_id: str, body: SipIn, fam: Fam, db: Db):
    return SipService(db, fam.id).update(sip_id, body.given())
