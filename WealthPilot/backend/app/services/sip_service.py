"""SIP schedules: infer from executed instalments, track against them, list what is due next."""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ServiceError
from app.domain.sip import (
    STOPPED_AFTER_DAYS,
    counter,
    infer,
    missed_months,
    month_key,
    next_due,
)
from app.models.foundation import AuditLog, FamilyMember
from app.models.goals import HoldingSplitRule, InvestmentGoal
from app.models.ledger import Folio, Holding, MutualFundScheme, Platform, Transaction
from app.models.sip import SipSchedule

ZERO = Decimal(0)
STATUSES = ("ACTIVE", "PAUSED", "ENDED")


def _num(v, name):
    try:
        d = Decimal(str(v))
    except Exception:  # noqa: BLE001
        raise ServiceError("BAD_VALUE", f"{name} must be a number", 422) from None
    if d <= 0 or d > Decimal("100000000"):
        raise ServiceError("BAD_VALUE", f"{name} must be more than 0", 422)
    return d


def _date(v, name):
    try:
        return v if isinstance(v, date) else date.fromisoformat(str(v))
    except ValueError:
        raise ServiceError("BAD_VALUE", f"{name} must be a date (YYYY-MM-DD)", 422) from None


class SipService:
    def __init__(self, db: Session, family_id, user_id=None, members: frozenset | None = None):
        self.db, self.family_id, self.user_id, self.members = db, family_id, user_id, members

    # ------------------------------------------------------------------ data
    def _sip_txns(self, holding_ids=None) -> dict:
        q = select(Transaction.holding_id, Transaction.txn_date, Transaction.gross_amount, Transaction.original_description).where(
            Transaction.family_id == self.family_id, Transaction.txn_type == "SIP_PURCHASE", Transaction.status == "ACTIVE"
        )  # fmt: skip
        if holding_ids is not None:
            q = q.where(Transaction.holding_id.in_(holding_ids))
        out: dict = defaultdict(list)
        for hid, d, a, desc in self.db.execute(q.order_by(Transaction.txn_date)):
            out[hid].append((d, a, desc))
        return out

    def _get(self, sip_id) -> SipSchedule:
        try:
            s = self.db.get(SipSchedule, UUID(str(sip_id)))
        except ValueError:
            s = None
        if (
            s is None
            or s.family_id != self.family_id
            or (self.members is not None and s.member_id not in self.members)
        ):
            raise ServiceError("NOT_FOUND", "SIP not found", 404)
        return s

    def _audit(self, s: SipSchedule, action: str, after: dict | None = None):
        self.db.add(AuditLog(family_id=self.family_id, user_id=self.user_id, entity_type="sip_schedule", entity_id=str(s.id), action=action, after=after))  # fmt: skip

    # ------------------------------------------------------------------ inference
    def refresh(self) -> dict:
        """Create or update inferred schedules. Never touches a schedule the user has edited, and never deletes."""
        holdings = {
            h.id: h
            for h in self.db.execute(
                select(Holding).where(Holding.family_id == self.family_id)
            ).scalars()
        }
        txns = self._sip_txns()
        existing = {
            s.holding_id: s
            for s in self.db.execute(
                select(SipSchedule).where(
                    SipSchedule.family_id == self.family_id, SipSchedule.origin == "INFERRED"
                )
            ).scalars()
        }
        created = updated = skipped_locked = too_few = 0
        today = date.today()
        for hid, rows in txns.items():
            inf = infer(rows)
            if inf is None:
                too_few += 1
                continue
            stopped = (today - inf.last_date).days > STOPPED_AFTER_DAYS
            total = inf.instalments_total
            cur = existing.get(hid)
            if cur is None:
                s = SipSchedule(
                    family_id=self.family_id, member_id=holdings[hid].member_id, holding_id=hid, amount=inf.amount,
                    day_of_month=inf.day_of_month, start_date=inf.start_date, origin="INFERRED",
                    status="ENDED" if stopped else "ACTIVE", instalments_total=total,
                    note="Worked out from your instalment history.",
                )  # fmt: skip
                self.db.add(s)
                self.db.flush()
                self._audit(s, "infer_create", {"amount": str(inf.amount), "day": inf.day_of_month})
                created += 1
            elif cur.user_locked:
                skipped_locked += 1
            else:
                cur.amount, cur.day_of_month, cur.start_date, cur.instalments_total = (
                    inf.amount,
                    inf.day_of_month,
                    inf.start_date,
                    total,
                )
                if stopped and cur.status == "ACTIVE":
                    cur.status = "ENDED"
                elif not stopped and cur.status == "ENDED":
                    cur.status = "ACTIVE"  # instalments resumed
                self._audit(cur, "infer_update", {"amount": str(inf.amount)})
                updated += 1
        self.db.commit()
        return {
            "created": created,
            "updated": updated,
            "left_alone_because_edited": skipped_locked,
            "too_few_instalments": too_few,
        }

    # ------------------------------------------------------------------ views
    def _goal_split(self, holding_ids) -> dict:
        names = {
            g.id: g.name
            for g in self.db.execute(
                select(InvestmentGoal).where(InvestmentGoal.family_id == self.family_id)
            ).scalars()
        }
        out: dict = defaultdict(list)
        for r in self.db.execute(select(HoldingSplitRule).where(HoldingSplitRule.holding_id.in_(holding_ids), HoldingSplitRule.superseded_at.is_(None))).scalars():  # fmt: skip
            out[r.holding_id].append(
                {
                    "goal_id": str(r.goal_id) if r.goal_id else None,
                    "name": names.get(r.goal_id, "General") if r.goal_id else "General",
                    "percent": f"{r.percent:f}".rstrip("0").rstrip("."),
                    "_pct": r.percent,
                }
            )
        return out

    def list_schedules(self, include_ended: bool = True) -> dict:
        q = select(SipSchedule, MutualFundScheme.display_name, FamilyMember.display_name, Folio.folio_last4, Holding.platform_id, Platform.name).join(Holding, Holding.id == SipSchedule.holding_id) \
            .outerjoin(Platform, Platform.id == Holding.platform_id).join(MutualFundScheme, MutualFundScheme.id == Holding.scheme_id).join(Folio, Folio.id == Holding.folio_id) \
            .join(FamilyMember, FamilyMember.id == SipSchedule.member_id).where(SipSchedule.family_id == self.family_id)  # fmt: skip
        if self.members is not None:
            q = q.where(SipSchedule.member_id.in_(self.members))
        rows = self.db.execute(
            q.order_by(FamilyMember.display_name, MutualFundScheme.display_name)
        ).all()
        hids = [s.holding_id for s, *_ in rows]
        txns = self._sip_txns(hids) if hids else {}
        splits = self._goal_split(hids) if hids else {}
        today = date.today()
        items = []
        for s, scheme, member, last4, plat_id, plat_name in rows:
            t = [x for x in txns.get(s.holding_id, []) if x[0] >= s.start_date - timedelta(days=7)]
            paid_months = {month_key(d) for d, _, _ in t}
            last = max((d for d, _, _ in t), default=None)
            total = s.instalments_total
            counted = counter([desc for _, _, desc in t], total) if total else None
            paid_n = (
                counted if counted else len(t)
            )  # the statement's own counter beats our count when present
            finished = bool(total and paid_n >= total)
            missed = (
                missed_months(
                    s.start_date,
                    min(today, s.end_date) if s.end_date else today,
                    s.day_of_month,
                    paid_months,
                )
                if s.status == "ACTIVE"
                else []
            )
            gap = (today - last).days if last else None
            if s.status == "ACTIVE" and finished:
                state = "COMPLETED"
            elif s.status != "ACTIVE":
                state = s.status
            elif missed:
                state = "MISSED"
            else:
                state = "ON_TRACK"
            nd = (
                next_due(s.day_of_month, today - timedelta(days=1))
                if s.status == "ACTIVE" and not finished and not (s.end_date and s.end_date < today)
                else None
            )
            items.append({
                "id": str(s.id), "holding_id": str(s.holding_id), "member_id": str(s.member_id), "member": member, "scheme": scheme, "folio_masked": f"XXXXXXX{last4}",
                "amount": str(s.amount), "frequency": s.frequency, "day_of_month": s.day_of_month, "start_date": s.start_date.isoformat(),
                "end_date": s.end_date.isoformat() if s.end_date else None, "status": s.status, "origin": s.origin, "edited": s.user_locked, "note": s.note,
                "instalments_paid": paid_n, "instalments_total": total, "instalments_left": (total - paid_n) if total else None,
                "last_instalment": last.isoformat() if last else None, "days_since_last": gap, "next_due": nd.isoformat() if nd else None,
                "days_to_next": (nd - today).days if nd else None, "missed_months": [f"{y}-{m:02d}" for y, m in missed], "state": state,
                "may_have_stopped": bool(s.status == "ACTIVE" and gap is not None and gap > STOPPED_AFTER_DAYS and not finished),
                "platform_id": str(plat_id) if plat_id else None, "platform": plat_name,
                "goes_to": [
                    {"goal_id": g["goal_id"], "name": g["name"], "percent": g["percent"], "monthly": str((s.amount * g["_pct"] / 100).quantize(Decimal("0.01")))}
                    for g in splits.get(s.holding_id, [])
                ]
                or [{"goal_id": None, "name": "General", "percent": "100", "monthly": str(s.amount)}],
            })  # fmt: skip
        if not include_ended:
            items = [i for i in items if i["state"] not in ("ENDED", "COMPLETED")]
        live = [i for i in items if i["state"] in ("ON_TRACK", "MISSED")]
        by_member: dict = defaultdict(lambda: ZERO)
        for i in live:
            by_member[i["member"]] += Decimal(i["amount"])
        by_goal: dict = {}
        for i in live:  # each SIP's monthly amount, split by where its new units are set to go
            for g in i["goes_to"]:
                row = by_goal.setdefault(
                    g["goal_id"],
                    {"goal_id": g["goal_id"], "name": g["name"], "monthly": ZERO, "sips": 0},
                )
                row["monthly"] += Decimal(g["monthly"])
                row["sips"] += 1
        return {
            "items": items,
            "totals": {
                "by_goal": sorted(
                    ({**r, "monthly": str(r["monthly"])} for r in by_goal.values()),
                    key=lambda r: (r["goal_id"] is None, -Decimal(r["monthly"])),
                ),
                "active": len(live), "monthly_outflow": str(sum((Decimal(i["amount"]) for i in live), ZERO)),
                "with_missed": sum(1 for i in live if i["state"] == "MISSED"), "may_have_stopped": sum(1 for i in items if i["may_have_stopped"]),
                "by_member": [{"member": k, "monthly": str(v)} for k, v in sorted(by_member.items())],
            },
        }  # fmt: skip

    def upcoming(self, days: int = 45) -> dict:
        today = date.today()
        out = []
        for i in self.list_schedules()["items"]:
            if i["state"] not in ("ON_TRACK", "MISSED"):
                continue
            nd = date.fromisoformat(i["next_due"]) if i["next_due"] else None
            while nd and (nd - today).days <= days:
                out.append(
                    {
                        "date": nd.isoformat(),
                        "scheme": i["scheme"],
                        "member": i["member"],
                        "amount": i["amount"],
                        "sip_id": i["id"],
                    }
                )
                nd = next_due(i["day_of_month"], nd)
        out.sort(key=lambda r: (r["date"], r["scheme"]))
        return {
            "days": days,
            "items": out,
            "total": str(sum((Decimal(r["amount"]) for r in out), ZERO)),
        }

    # ------------------------------------------------------------------ edits
    def create(self, data: dict) -> dict:
        h = (
            self.db.get(Holding, UUID(str(data.get("holding_id"))))
            if data.get("holding_id")
            else None
        )
        if (
            h is None
            or h.family_id != self.family_id
            or (self.members is not None and h.member_id not in self.members)
        ):
            raise ServiceError("NOT_FOUND", "Holding not found", 404)
        day = int(data.get("day_of_month") or 0)
        if not 1 <= day <= 31:
            raise ServiceError("BAD_VALUE", "day_of_month must be 1 to 31", 422)
        start = _date(data.get("start_date"), "start_date")
        end = _date(data["end_date"], "end_date") if data.get("end_date") else None
        if end and end < start:
            raise ServiceError("BAD_VALUE", "The end date cannot be before the start date", 422)
        s = SipSchedule(family_id=self.family_id, member_id=h.member_id, holding_id=h.id, amount=_num(data.get("amount"), "amount"), day_of_month=day,
                        start_date=start, end_date=end, origin="MANUAL", user_locked=True, note=data.get("note"),
                        instalments_total=int(data["instalments_total"]) if data.get("instalments_total") else None)  # fmt: skip
        self.db.add(s)
        self.db.flush()
        self._audit(s, "create", {"amount": str(s.amount)})
        self.db.commit()
        return {"id": str(s.id)}

    def update(self, sip_id, data: dict) -> dict:
        s = self._get(sip_id)
        if "amount" in data:
            s.amount = _num(data["amount"], "amount")
        if "day_of_month" in data:
            d = int(data["day_of_month"])
            if not 1 <= d <= 31:
                raise ServiceError("BAD_VALUE", "day_of_month must be 1 to 31", 422)
            s.day_of_month = d
        if "status" in data:
            if data["status"] not in STATUSES:
                raise ServiceError("BAD_VALUE", f"status must be one of {', '.join(STATUSES)}", 422)
            s.status = data["status"]
        if "end_date" in data:
            s.end_date = _date(data["end_date"], "end_date") if data["end_date"] else None
        if "instalments_total" in data:
            s.instalments_total = (
                int(data["instalments_total"]) if data["instalments_total"] else None
            )
        if "note" in data:
            s.note = data["note"] or None
        if s.end_date and s.end_date < s.start_date:
            raise ServiceError("BAD_VALUE", "The end date cannot be before the start date", 422)
        s.user_locked = True
        self._audit(s, "update", {k: str(v) for k, v in data.items()})
        self.db.commit()
        return {"id": str(s.id), "status": s.status}
