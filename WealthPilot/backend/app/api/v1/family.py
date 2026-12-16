from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_family, member_scope
from app.core import crypto
from app.core.errors import ServiceError
from app.db.session import get_db
from app.models.foundation import AuditLog, Family, FamilyMember

router = APIRouter(prefix="/family", tags=["family"])


class MemberIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)
    relationship: str | None = Field(None, max_length=40)
    pan: str | None = Field(None, description="Optional; stored encrypted, never returned")


def _out(m: FamilyMember) -> dict:
    return {
        "id": str(m.id), "display_name": m.display_name, "relationship": m.relationship, "is_active": m.is_active,
        "pan_masked": f"XXXXXX{m.pan_last4}" if m.pan_last4 else None, "has_pan": m.pan_hash is not None,
    }  # fmt: skip


@router.get("")
def get_family(family: Family = Depends(current_family)) -> dict:
    return {"id": str(family.id), "name": family.name, "base_currency": family.base_currency}


@router.get("/members")
def list_members(
    db: Session = Depends(get_db),
    family: Family = Depends(current_family),
    members: frozenset | None = Depends(member_scope),
) -> dict:
    q = select(FamilyMember).where(FamilyMember.family_id == family.id)
    if members is not None:
        q = q.where(FamilyMember.id.in_(members))
    rows = db.execute(q.order_by(FamilyMember.display_name)).scalars()
    return {"items": [_out(m) for m in rows]}


@router.post("/members", status_code=201)
def create_member(
    body: MemberIn, db: Session = Depends(get_db), family: Family = Depends(current_family)
) -> dict:
    m = FamilyMember(
        family_id=family.id, display_name=body.display_name.strip(), relationship=body.relationship
    )
    if body.pan:
        pan = crypto.normalise_pan(body.pan)
        if not crypto.is_valid_pan(pan):
            raise ServiceError("E_PAN_INVALID", "PAN format is invalid", 422)
        h = crypto.blind_index(pan)
        if db.execute(
            select(FamilyMember.id).where(
                FamilyMember.family_id == family.id, FamilyMember.pan_hash == h
            )
        ).first():
            raise ServiceError("MEMBER_PAN_EXISTS", "A member with this PAN already exists", 409)
        m.pan_enc, m.pan_hash, m.pan_last4 = crypto.encrypt(pan), h, pan[-4:]
    db.add(m)
    db.flush()
    db.add(
        AuditLog(
            family_id=family.id,
            entity_type="family_member",
            entity_id=str(m.id),
            action="create",
            after={"display_name": m.display_name},
        )
    )
    db.commit()
    return _out(m)
