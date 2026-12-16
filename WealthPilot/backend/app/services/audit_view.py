"""Read side of the audit trail (owner only). The table itself is append-only."""

from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.foundation import AuditLog, FamilyAccess, User

SECRET_KEYS = {"password", "password_hash", "token", "token_hash"}


def _clean(v):
    """Defence in depth: never show anything that looks like a secret, even if one was logged."""
    if isinstance(v, dict):
        return {k: ("***" if k.lower() in SECRET_KEYS else _clean(x)) for k, x in v.items()}
    if isinstance(v, list):
        return [_clean(x) for x in v]
    return v


def list_events(
    db: Session, family_id, entity_type=None, action=None, user_id=None, date_from: date | None = None,
    date_to: date | None = None, limit: int = 50, offset: int = 0,
) -> dict:  # fmt: skip
    # events of this family, plus the sign-in events of people who have access to it (they carry no family id)
    mine = (AuditLog.family_id == family_id) | (
        AuditLog.family_id.is_(None)
        & AuditLog.user_id.in_(
            select(FamilyAccess.user_id).where(FamilyAccess.family_id == family_id)
        )
    )
    q = select(AuditLog, User.email).outerjoin(User, User.id == AuditLog.user_id).where(mine)
    if entity_type:
        q = q.where(AuditLog.entity_type == entity_type)
    if action:
        q = q.where(AuditLog.action == action)
    if user_id:
        q = q.where(AuditLog.user_id == user_id)
    if date_from:
        q = q.where(AuditLog.at >= datetime.combine(date_from, time.min).astimezone())
    if date_to:
        q = q.where(
            AuditLog.at < datetime.combine(date_to + timedelta(days=1), time.min).astimezone()
        )
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = db.execute(q.order_by(AuditLog.at.desc()).limit(limit).offset(offset)).all()
    kinds = db.execute(select(AuditLog.entity_type, AuditLog.action).where(mine).distinct()).all()
    return {
        "total": total,
        "kinds": sorted({k for k, _ in kinds}),
        "actions": sorted({a for _, a in kinds}),
        "items": [
            {
                "id": str(a.id), "at": a.at.isoformat(), "user": email, "entity_type": a.entity_type,
                "entity_id": a.entity_id, "action": a.action, "before": _clean(a.before), "after": _clean(a.after),
                "note": a.note, "ip": str(a.ip) if a.ip else None,
            }
            for a, email in rows
        ],
    }  # fmt: skip
