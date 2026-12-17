"""Fixed deposits entered by hand: accrual estimate, maturity, assignment to a goal or bucket."""

from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ServiceError
from app.domain.projection import (
    COMPOUNDING,
    effective_annual,
    fd_value_on,
    implied_effective,
    money,
)
from app.models.foundation import AuditLog, FamilyMember
from app.models.goals import InvestmentGoal
from app.models.projections import FixedDeposit

ZERO = Decimal(0)


def _date(v, name: str) -> date:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v))
    except ValueError:
        raise ServiceError("BAD_VALUE", f"{name} must be a date (YYYY-MM-DD)", 422) from None


def _num(v, name: str, lo: Decimal, hi: Decimal) -> Decimal:
    try:
        d = Decimal(str(v))
    except Exception:  # noqa: BLE001
        raise ServiceError("BAD_VALUE", f"{name} must be a number", 422) from None
    if not (lo <= d <= hi):
        raise ServiceError("BAD_VALUE", f"{name} must be between {lo} and {hi}", 422)
    return d


def effective_rate_of(fd: FixedDeposit) -> Decimal:
    """The bank's printed maturity amount wins over the nominal rate (it already includes the bank's own day count)."""
    if fd.maturity_amount is not None:
        r = implied_effective(fd.principal, fd.maturity_amount, fd.start_date, fd.maturity_date)
        if r is not None:
            return r
    return effective_annual(fd.interest_rate, fd.compounding)


def value_of(fd: FixedDeposit, as_of: date) -> Decimal:
    return fd_value_on(fd.principal, effective_rate_of(fd), fd.start_date, fd.maturity_date, as_of)


class FDService:
    def __init__(self, db: Session, family_id, user_id=None, members: frozenset | None = None):
        self.db, self.family_id, self.user_id, self.members = db, family_id, user_id, members

    # ------------------------------------------------------------------ helpers
    def get(self, fd_id) -> FixedDeposit:
        try:
            key = UUID(str(fd_id))
        except ValueError:
            raise ServiceError("NOT_FOUND", "Fixed deposit not found", 404) from None
        fd = self.db.get(FixedDeposit, key)
        if fd is None or fd.family_id != self.family_id:
            raise ServiceError("NOT_FOUND", "Fixed deposit not found", 404)
        return fd

    def _member(self, member_id) -> FamilyMember:
        try:
            m = self.db.get(FamilyMember, UUID(str(member_id)))
        except ValueError:
            m = None
        if m is None or m.family_id != self.family_id:
            raise ServiceError("NOT_FOUND", "Family member not found", 404)
        return m

    def _goal(self, goal_id) -> InvestmentGoal:
        try:
            g = self.db.get(InvestmentGoal, UUID(str(goal_id)))
        except ValueError:
            g = None
        if g is None or g.family_id != self.family_id or g.status == "ARCHIVED":
            raise ServiceError("NOT_FOUND", "Goal or bucket not found", 404)
        return g

    def view(
        self, fd: FixedDeposit, as_of: date | None = None, goal_names: dict | None = None
    ) -> dict:
        as_of = as_of or date.today()
        r_eff = effective_rate_of(fd)
        now = value_of(fd, as_of)
        matured_value = value_of(fd, fd.maturity_date)
        if fd.status == "CLOSED":
            state = "CLOSED"
        elif as_of >= fd.maturity_date:
            state = "MATURED"  # money is due: close it here once it has been paid out or renewed
        else:
            state = "ACTIVE"
        names = goal_names if goal_names is not None else {}
        gid = fd.goal_id
        return {
            "id": str(fd.id), "bank": fd.bank, "label": fd.label, "member_id": str(fd.member_id), "goal_id": str(gid) if gid else None,
            "goal_name": names.get(gid) if gid else None, "principal": str(fd.principal),
            "interest_rate": str(fd.interest_rate), "compounding": fd.compounding,
            "start_date": fd.start_date.isoformat(), "maturity_date": fd.maturity_date.isoformat(),
            "maturity_amount_stated": str(fd.maturity_amount) if fd.maturity_amount is not None else None,
            "effective_rate": str(r_eff.quantize(Decimal("0.000001"))),
            "value_today": str(money(now)), "interest_so_far": str(money(now - fd.principal)),
            "maturity_value": str(money(matured_value)), "interest_at_maturity": str(money(matured_value - fd.principal)),
            "days_to_maturity": (fd.maturity_date - as_of).days, "state": state, "status": fd.status,
            "closed_on": fd.closed_on.isoformat() if fd.closed_on else None,
            "source": fd.source, "account_last4": fd.account_last4,
            "closed_amount": str(fd.closed_amount) if fd.closed_amount is not None else None, "notes": fd.notes,
            "_value": now, "_r_eff": r_eff,
        }  # fmt: skip

    def _names(self) -> dict:
        return {
            g.id: g.name
            for g in self.db.execute(
                select(InvestmentGoal).where(InvestmentGoal.family_id == self.family_id)
            ).scalars()
        }

    # ------------------------------------------------------------------ reads
    def _scoped(self, q):
        return q if self.members is None else q.where(FixedDeposit.member_id.in_(self.members))

    def active_by_goal(self, goal_ids: list, as_of: date | None = None) -> dict:
        """goal_id -> [view] for FDs still holding money (ACTIVE or matured-but-not-closed)."""
        if not goal_ids:
            return {}
        out: dict = {}
        for fd in self.db.execute(
            select(FixedDeposit).where(
                FixedDeposit.family_id == self.family_id,
                FixedDeposit.status == "ACTIVE",
                FixedDeposit.goal_id.in_(goal_ids),
            )
        ).scalars():
            out.setdefault(fd.goal_id, []).append(self.view(fd, as_of))
        return out

    def total_value(self, as_of: date | None = None) -> Decimal:
        return sum(
            (
                self.view(fd, as_of)["_value"]
                for fd in self.db.execute(
                    self._scoped(
                        select(FixedDeposit).where(
                            FixedDeposit.family_id == self.family_id,
                            FixedDeposit.status == "ACTIVE",
                        )
                    )
                ).scalars()
            ),
            ZERO,
        )

    def list_deposits(self, include_closed: bool = False) -> dict:
        q = (
            select(FixedDeposit)
            .where(FixedDeposit.family_id == self.family_id)
            .order_by(FixedDeposit.maturity_date)
        )
        q = self._scoped(q)
        if not include_closed:
            q = q.where(FixedDeposit.status == "ACTIVE")
        names = self._names()
        members = {m.id: m.display_name for m in self.db.execute(select(FamilyMember).where(FamilyMember.family_id == self.family_id)).scalars()}  # fmt: skip
        items = []
        for fd in self.db.execute(q).scalars():
            v = self.view(fd, goal_names=names)
            v["member"] = members.get(fd.member_id)
            items.append(v)
        live = [i for i in items if i["status"] == "ACTIVE"]
        principal = sum((Decimal(i["principal"]) for i in live), ZERO)
        value = sum((i["_value"] for i in live), ZERO)
        maturing = [i for i in live if 0 <= i["days_to_maturity"] <= 90]
        due = [i for i in live if i["state"] == "MATURED"]
        for i in items:
            i.pop("_value"), i.pop("_r_eff")
        return {
            "items": items,
            "totals": {
                "count": len(live), "principal": str(money(principal)), "value_today": str(money(value)),
                "interest_so_far": str(money(value - principal)),
                "maturing_90_days": len(maturing), "matured_not_closed": len(due),
            },
        }  # fmt: skip

    # ------------------------------------------------------------------ writes
    def _audit(self, fd: FixedDeposit, action: str, after: dict | None = None):
        self.db.add(
            AuditLog(
                family_id=self.family_id, user_id=self.user_id, entity_type="fixed_deposit",
                entity_id=str(fd.id), action=action, after=after,
            )
        )  # fmt: skip

    def _apply(self, fd: FixedDeposit, data: dict) -> None:
        if "bank" in data:
            if not (data["bank"] or "").strip():
                raise ServiceError("BAD_VALUE", "Enter the bank or institution name", 422)
            fd.bank = data["bank"].strip()
        if "label" in data:
            fd.label = (data["label"] or "").strip() or None
        if "notes" in data:
            fd.notes = data["notes"] or None
        if "member_id" in data:
            fd.member_id = self._member(data["member_id"]).id
        if "goal_id" in data:
            fd.goal_id = (
                self._goal(data["goal_id"]).id
                if data["goal_id"] not in (None, "", "GENERAL")
                else None
            )
        if "principal" in data:
            fd.principal = _num(
                data["principal"], "principal", Decimal("0.01"), Decimal("100000000000")
            )
        if "interest_rate" in data:
            fd.interest_rate = _num(data["interest_rate"], "interest_rate", ZERO, Decimal("1"))
        if "compounding" in data:
            if data["compounding"] not in COMPOUNDING:
                raise ServiceError(
                    "BAD_VALUE", f"compounding must be one of {', '.join(COMPOUNDING)}", 422
                )
            fd.compounding = data["compounding"]
        if "start_date" in data:
            fd.start_date = _date(data["start_date"], "start_date")
        if "maturity_date" in data:
            fd.maturity_date = _date(data["maturity_date"], "maturity_date")
        if "maturity_amount" in data:
            v = data["maturity_amount"]
            fd.maturity_amount = (
                None
                if v in (None, "")
                else _num(v, "maturity_amount", Decimal("0.01"), Decimal("100000000000"))
            )
        if fd.maturity_date <= fd.start_date:
            raise ServiceError("BAD_VALUE", "The maturity date must be after the start date", 422)
        if fd.maturity_amount is not None and fd.maturity_amount < fd.principal:
            raise ServiceError(
                "BAD_VALUE", "The maturity amount cannot be less than the amount deposited", 422
            )

    def create(self, data: dict) -> dict:
        for f in ("bank", "member_id", "principal", "interest_rate", "start_date", "maturity_date"):
            if data.get(f) in (None, ""):
                raise ServiceError("BAD_VALUE", f"{f} is required", 422)
        fd = FixedDeposit(
            family_id=self.family_id, member_id=self._member(data["member_id"]).id, bank="-", principal=Decimal(1),
            interest_rate=ZERO, compounding=data.get("compounding") or "quarterly",
            start_date=_date(data["start_date"], "start_date"), maturity_date=_date(data["maturity_date"], "maturity_date"),
        )  # fmt: skip
        self._apply(fd, {k: v for k, v in data.items() if k not in ("start_date", "maturity_date")})
        self.db.add(fd)
        self.db.flush()
        self._audit(fd, "create", {"bank": fd.bank, "principal": str(fd.principal)})
        self.db.commit()
        return self.view(fd, goal_names=self._names())

    def update(self, fd_id, data: dict) -> dict:
        fd = self.get(fd_id)
        if fd.status == "CLOSED":
            raise ServiceError("FD_CLOSED", "A closed deposit cannot be edited", 409)
        self._apply(fd, data)
        self._audit(fd, "update", {k: str(v) for k, v in data.items()})
        self.db.commit()
        return self.view(fd, goal_names=self._names())

    def close(self, fd_id, data: dict) -> dict:
        """Matured, paid out, renewed or broken. Keeps the record; the money stops counting."""
        fd = self.get(fd_id)
        if fd.status == "CLOSED":
            raise ServiceError("FD_CLOSED", "This deposit is already closed", 409)
        fd.status = "CLOSED"
        fd.closed_on = (
            _date(data["closed_on"], "closed_on") if data.get("closed_on") else date.today()
        )
        if data.get("closed_amount") not in (None, ""):
            fd.closed_amount = _num(
                data["closed_amount"], "closed_amount", ZERO, Decimal("100000000000")
            )
        self._audit(
            fd,
            "close",
            {"closed_on": fd.closed_on.isoformat(), "closed_amount": str(fd.closed_amount)},
        )
        self.db.commit()
        return self.view(fd, goal_names=self._names())
