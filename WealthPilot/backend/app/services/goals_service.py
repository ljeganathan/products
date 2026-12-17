"""Goal CRUD (targets are versioned), goal progress from allocated units, contributions."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ServiceError
from app.domain.finance.returns import xirr
from app.models.foundation import AuditLog, FamilyMember
from app.models.goals import (
    AllocationPending,
    GoalAllocation,
    GoalContribution,
    GoalMember,
    GoalTarget,
    InvestmentGoal,
)
from app.models.ledger import Holding, MutualFundScheme
from app.services import analytics, valuation
from app.services.fd_service import FDService

Q2 = Decimal("0.01")
CATEGORIES = ("EDUCATION", "RETIREMENT", "HOME", "MARRIAGE", "EMERGENCY", "OTHER")
KINDS = ("TARGET", "OPEN")
ASSET_CLASSES = ("EQUITY", "DEBT", "HYBRID", "GOLD", "OTHER")
RATE_FIELDS = (
    "inflation_rate",
    "expected_return_conservative",
    "expected_return_base",
    "expected_return_optimistic",
    "sip_step_up_pct",
)


def _dec(v, name: str, lo=None, hi=None) -> Decimal | None:
    if v is None or v == "":
        return None
    try:
        d = Decimal(str(v))
    except Exception:  # noqa: BLE001
        raise ServiceError("BAD_VALUE", f"{name} must be a number", 422) from None
    if (lo is not None and d < lo) or (hi is not None and d > hi):
        raise ServiceError("BAD_VALUE", f"{name} must be between {lo} and {hi}", 422)
    return d


def _planned_mix(raw) -> dict | None:
    """Optional intended split by asset class; either empty or adding up to exactly 100."""
    if not raw:
        return None
    mix: dict[str, Decimal] = {}
    for cls, v in raw.items():
        if cls not in ASSET_CLASSES:
            raise ServiceError("BAD_VALUE", f"Unknown asset class '{cls}'", 422)
        d = _dec(v, f"{cls} percent", Decimal(0), Decimal(100))
        if d:
            mix[cls] = d
    if not mix:
        return None
    if sum(mix.values()) != 100:
        raise ServiceError(
            "BAD_VALUE", f"The planned mix adds up to {sum(mix.values())}%, not 100%", 422
        )
    return {k: str(v) for k, v in mix.items()}


class GoalsService:
    def __init__(self, db: Session, family_id, user_id=None):
        self.db, self.family_id, self.user_id = db, family_id, user_id

    # ------------------------------------------------------------------ helpers
    def get(self, goal_id) -> InvestmentGoal:
        try:
            g = self.db.get(InvestmentGoal, UUID(str(goal_id)))
        except ValueError:
            g = None
        if g is None or g.family_id != self.family_id:
            raise ServiceError("GOAL_NOT_FOUND", "Goal not found", 404)
        return g

    def _member(self, member_id) -> FamilyMember:
        m = self.db.get(FamilyMember, UUID(str(member_id)))
        if m is None or m.family_id != self.family_id:
            raise ServiceError("MEMBER_NOT_FOUND", "Family member not found", 404)
        return m

    def current_target(self, goal_id) -> GoalTarget | None:
        return self.db.execute(
            select(GoalTarget).where(
                GoalTarget.goal_id == goal_id, GoalTarget.superseded_at.is_(None)
            )
        ).scalar_one_or_none()

    def _target_values(self, data: dict, base: GoalTarget | None, kind: str) -> dict | None:
        """None = an OPEN bucket without an amount (no target row at all)."""

        def pick(name, default=None):
            return (
                data[name]
                if name in data
                else (getattr(base, name) if base is not None else default)
            )

        amount = _dec(
            pick("target_amount_today"),
            "target_amount_today",
            Decimal("0.01"),
            Decimal("100000000000"),
        )
        if kind == "OPEN":
            if data.get("target_date"):
                raise ServiceError("BAD_VALUE", "An open-ended bucket has no target date", 422)
            return (
                None
                if amount is None
                else {"target_amount_today": amount, "target_date": None, "inflation_mode": "FIXED"}
            )
        if amount is None:
            raise ServiceError("BAD_VALUE", "A target amount is required", 422)
        tdate = pick("target_date")
        if isinstance(tdate, str):
            tdate = date.fromisoformat(tdate) if tdate else None
        if tdate is None or tdate <= date.today():
            raise ServiceError("BAD_VALUE", "The target date must be in the future", 422)
        mode = pick("inflation_mode", "INFLATION_ADJUSTED")
        if mode not in ("FIXED", "INFLATION_ADJUSTED"):
            raise ServiceError(
                "BAD_VALUE", "inflation_mode must be FIXED or INFLATION_ADJUSTED", 422
            )
        vals = {"target_amount_today": amount, "target_date": tdate, "inflation_mode": mode}
        vals["planned_monthly_sip"] = _dec(
            pick("planned_monthly_sip"), "planned_monthly_sip", Decimal(0), Decimal("100000000000")
        )
        for f in RATE_FIELDS:
            v = _dec(
                pick(f, Decimal("0.06") if f == "inflation_rate" else None),
                f,
                Decimal("-0.5"),
                Decimal(1),
            )
            vals[f] = v if v is not None or f != "inflation_rate" else Decimal("0.06")
        return vals

    # ------------------------------------------------------------------ CRUD
    def create(self, data: dict) -> dict:
        name = (data.get("name") or "").strip()
        if not name:
            raise ServiceError("BAD_VALUE", "A goal needs a name", 422)
        category = data.get("category", "OTHER")
        if category not in CATEGORIES:
            raise ServiceError("BAD_VALUE", f"category must be one of {', '.join(CATEGORIES)}", 422)
        kind = data.get("kind") or "TARGET"
        if kind not in KINDS:
            raise ServiceError("BAD_VALUE", "kind must be TARGET or OPEN", 422)
        mix = _planned_mix(data.get("planned_mix"))
        target = self._target_values(data, None, kind)  # validate before writing anything
        owner = self._member(data["owner_member_id"]) if data.get("owner_member_id") else None
        g = InvestmentGoal(family_id=self.family_id, owner_member_id=owner.id if owner else None, name=name, category=category,
                           priority=int(data.get("priority", 3)), notes=data.get("notes"), kind=kind, planned_mix=mix)  # fmt: skip
        self.db.add(g)
        self.db.flush()
        if owner:
            self.db.add(GoalMember(goal_id=g.id, member_id=owner.id, role="OWNER"))
        for mid in data.get("beneficiary_ids") or []:
            m = self._member(mid)
            if not owner or m.id != owner.id:
                self.db.add(GoalMember(goal_id=g.id, member_id=m.id, role="BENEFICIARY"))
        if target is not None:
            self.db.add(GoalTarget(goal_id=g.id, **target))
        self.db.add(
            AuditLog(
                family_id=self.family_id,
                user_id=self.user_id,
                entity_type="goal",
                entity_id=str(g.id),
                action="create",
                after={"name": name},
            )
        )
        self.db.commit()
        return self.detail(g.id)

    def update(self, goal_id, data: dict) -> dict:
        g = self.get(goal_id)
        if "name" in data:
            if not (data["name"] or "").strip():
                raise ServiceError("BAD_VALUE", "A goal needs a name", 422)
            g.name = data["name"].strip()
        if "category" in data:
            if data["category"] not in CATEGORIES:
                raise ServiceError(
                    "BAD_VALUE", f"category must be one of {', '.join(CATEGORIES)}", 422
                )
            g.category = data["category"]
        for f in ("priority", "notes"):
            if f in data:
                setattr(g, f, data[f])
        if "kind" in data and data["kind"] != g.kind:
            raise ServiceError(
                "BAD_VALUE",
                "A goal cannot change between dated and open-ended. Create a new one and move the units.",
                422,
            )
        if "planned_mix" in data:
            g.planned_mix = _planned_mix(data["planned_mix"])
        if "status" in data:
            if data["status"] not in ("ACTIVE", "ACHIEVED"):
                raise ServiceError(
                    "BAD_VALUE",
                    "status can be set to ACTIVE or ACHIEVED (use DELETE to archive)",
                    422,
                )
            g.status = data["status"]
        if any(
            k in data
            for k in (
                "target_amount_today",
                "target_date",
                "inflation_mode",
                "planned_monthly_sip",
                *RATE_FIELDS,
            )
        ):
            cur = self.current_target(g.id)
            new = self._target_values(data, cur, g.kind)
            if cur is not None:
                cur.superseded_at = func.now()
                self.db.flush()
            if new is not None:
                self.db.add(GoalTarget(goal_id=g.id, **new))  # edits never rewrite history
        self.db.add(
            AuditLog(
                family_id=self.family_id,
                user_id=self.user_id,
                entity_type="goal",
                entity_id=str(g.id),
                action="update",
                after={k: str(v) for k, v in data.items()},
            )
        )
        self.db.commit()
        return self.detail(g.id)

    def archive(self, goal_id) -> dict:
        g = self.get(goal_id)
        held = (
            self.db.scalar(
                select(func.count())
                .select_from(GoalAllocation)
                .where(GoalAllocation.goal_id == g.id)
            )
            or 0
        )
        if held:
            raise ServiceError(
                "GOAL_HAS_UNITS",
                "This goal still holds fund units. Release them to General or move them to another goal first.",
                409,
                details=[{"holdings": held}],
            )
        fds = len(FDService(self.db, self.family_id).active_by_goal([g.id]).get(g.id, []))
        if fds:
            raise ServiceError(
                "GOAL_HAS_FDS",
                "Fixed deposits are still assigned here. Reassign or close them first.",
                409,
                details=[{"fixed_deposits": fds}],
            )
        g.status = "ARCHIVED"
        self.db.add(
            AuditLog(
                family_id=self.family_id,
                user_id=self.user_id,
                entity_type="goal",
                entity_id=str(g.id),
                action="archive",
            )
        )
        self.db.commit()
        return {"id": str(g.id), "status": g.status}

    # ------------------------------------------------------------------ progress
    def _allocated(self, goal_ids: list) -> dict:
        """goal_id -> [(holding, scheme, units)]"""
        out: dict = defaultdict(list)
        rows = self.db.execute(
            select(GoalAllocation.goal_id, GoalAllocation.units, Holding, MutualFundScheme, FamilyMember)
            .join(Holding, Holding.id == GoalAllocation.holding_id).join(MutualFundScheme, MutualFundScheme.id == Holding.scheme_id)
            .join(FamilyMember, FamilyMember.id == Holding.member_id).where(GoalAllocation.goal_id.in_(goal_ids))
        ).all()  # fmt: skip
        for gid, u, h, s, m in rows:
            out[gid].append((h, s, m, u))
        return out

    def _summarise(
        self, g: InvestmentGoal, target: GoalTarget | None, alloc: list, ctx: dict
    ) -> dict:
        navs, pending_holdings = ctx["navs"], ctx["pending"]
        value, missing, funds = Decimal(0), 0, []
        invested, value_with_cost, without_cost = Decimal(0), Decimal(0), 0
        by_class: dict = defaultdict(Decimal)
        for h, s, m, u in alloc:
            nav = navs.get(s.id)
            v = (u * nav[0]).quantize(Q2) if nav else None
            if v is None:
                missing += 1
            else:
                value += v
                by_class[s.asset_class] += v
            # cost = this bucket's proportional share of the holding's cost (units are fungible)
            held_cost = ctx["cost"].get(str(h.id))
            if v is not None and held_cost is not None and h.units:
                invested += (held_cost * u / h.units).quantize(Q2)
                value_with_cost += v
            else:
                without_cost += 1
            funds.append({"holding_id": str(h.id), "scheme": s.display_name, "member": m.display_name, "units": str(u), "asset_class": s.asset_class,
                          "share_of_holding_pct": str((u / h.units * 100).quantize(Decimal("0.01"))) if h.units else None,
                          "nav": str(nav[0]) if nav else None, "value": str(v) if v is not None else None, "pending_decision": h.id in pending_holdings})  # fmt: skip
        fds = ctx["fds"].get(g.id, [])
        for fd in fds:  # a deposit counts at its accrued value; its cost is the amount deposited
            fv = fd["_value"].quantize(Q2)
            value += fv
            invested += Decimal(fd["principal"])
            value_with_cost += fv
            by_class["DEBT"] += fv
        planned = g.planned_mix or {}
        mix = []
        for cls in ASSET_CLASSES:
            actual = (
                (by_class[cls] / value * 100).quantize(Decimal("0.01"))
                if value and cls in by_class
                else Decimal("0.00")
            )
            want = Decimal(planned[cls]) if cls in planned else None
            if actual or want:
                mix.append({"asset_class": cls, "actual_pct": str(actual), "planned_pct": str(want) if want is not None else ("0" if planned else None),
                            "drift_pct": str(actual - (want or 0)) if planned and value else None,
                            "value": str(by_class.get(cls, Decimal(0)).quantize(Q2))})  # fmt: skip
        has_cost = bool(invested)
        # Yearly return (XIRR): each fund's dated cash flows, scaled by this bucket's current share of the holding
        # (an approximation: the share is as it is today, not as it was when units were set aside), plus deposits.
        gflows: list = []
        for h, _s, _m, u in alloc:
            if h.units:
                frac = u / h.units
                gflows += [(d, a * frac) for d, a in ctx["flows"].get(h.id, [])]
        for fd in fds:
            gflows.append((date.fromisoformat(fd["start_date"]), -Decimal(fd["principal"])))
        gx = xirr(gflows + [(date.today(), value)]) if gflows and not missing and value else None
        first_flow = min((d for d, a in gflows if a < 0), default=None)
        total = ctx["portfolio_value"]
        today = date.today()
        tgt = target.target_amount_today if target else None
        days_left = (target.target_date - today).days if target and target.target_date else None
        return {
            "id": str(g.id), "name": g.name, "kind": g.kind, "category": g.category, "priority": g.priority, "status": g.status, "notes": g.notes,
            "owner_member_id": str(g.owner_member_id) if g.owner_member_id else None,
            "target": {
                "amount_today": str(tgt) if tgt else None, "date": target.target_date.isoformat() if target and target.target_date else None,
                "inflation_mode": target.inflation_mode if target else None, "inflation_rate": str(target.inflation_rate) if target else None,
                "expected_return_conservative": str(target.expected_return_conservative) if target and target.expected_return_conservative is not None else None,
                "expected_return_base": str(target.expected_return_base) if target and target.expected_return_base is not None else None,
                "expected_return_optimistic": str(target.expected_return_optimistic) if target and target.expected_return_optimistic is not None else None,
                "sip_step_up_pct": str(target.sip_step_up_pct) if target and target.sip_step_up_pct is not None else None,
                "planned_monthly_sip": str(target.planned_monthly_sip) if target and target.planned_monthly_sip is not None else None,
            },
            "allocated_value": str(value.quantize(Q2)), "funds": funds,
            "fixed_deposits": [{k: v for k, v in fd.items() if not k.startswith("_")} for fd in fds], "missing_nav": missing,
            "invested": str(invested.quantize(Q2)) if has_cost else None,
            "gain": str((value_with_cost - invested).quantize(Q2)) if has_cost else None,
            "gain_pct": str(((value_with_cost - invested) / invested * 100).quantize(Decimal("0.01"))) if has_cost else None,
            "funds_without_cost": without_cost,
            "xirr_pct": str((gx.rate * 100).quantize(Decimal("0.01"))) if gx and gx.rate is not None else None,
            "first_investment": first_flow.isoformat() if first_flow else None,
            "holder_names": sorted({m.display_name for _, _, m, _ in alloc} | {ctx["member_names"].get(fd["member_id"], "") for fd in fds} - {""}),
            "member_ids": sorted({str(m.id) for _, _, m, _ in alloc} | {fd["member_id"] for fd in fds}),
            "platform_ids": sorted({str(h.platform_id) for h, _, _, _ in alloc if h.platform_id}),
            "portfolio_share_pct": str((value / total * 100).quantize(Decimal("0.01"))) if total else None,
            "planned_mix": g.planned_mix, "mix": mix,
            "progress_pct": str((value / tgt * 100).quantize(Decimal("0.01"))) if tgt else None,
            "days_left": days_left, "overdue": bool(days_left is not None and days_left < 0 and g.status == "ACTIVE"),
            "has_pending_decision": any(f["pending_decision"] for f in funds),
        }  # fmt: skip

    def _context(self, goal_ids: list):
        holdings_alloc = self._allocated(goal_ids)
        scheme_ids = list({s.id for rows in holdings_alloc.values() for _, s, _, _ in rows})
        navs = valuation._latest_navs(self.db, scheme_ids)
        pending = set(self.db.execute(select(AllocationPending.holding_id)).scalars())
        targets = {
            t.goal_id: t
            for t in self.db.execute(
                select(GoalTarget).where(
                    GoalTarget.goal_id.in_(goal_ids), GoalTarget.superseded_at.is_(None)
                )
            ).scalars()
        }
        held = valuation.holdings_valuation(self.db, self.family_id)
        fd_service = FDService(self.db, self.family_id)
        alloc_holdings = {h.id: h for rows in holdings_alloc.values() for h, _, _, _ in rows}
        flows: dict = {}
        if alloc_holdings:
            led = analytics.Ledger(self.db, list(alloc_holdings.values()))
            for hid in alloc_holdings:
                flows[hid], _ = led.flows(date.today(), "scheme", hid)
        ctx = {
            "member_names": {
                str(i): n
                for i, n in self.db.execute(
                    select(FamilyMember.id, FamilyMember.display_name).where(
                        FamilyMember.family_id == self.family_id
                    )
                )
            },
            "flows": flows,
            "fds": fd_service.active_by_goal(goal_ids),
            "navs": navs,
            "pending": pending,
            "cost": {
                i["id"]: i["_invested"] for i in held
            },  # None when the statement cost is stale
            "portfolio_value": sum(
                (i["_value"] for i in held if i["_value"] is not None), Decimal(0)
            )
            + fd_service.total_value(),
        }
        return holdings_alloc, targets, ctx

    def list_goals(self, include_archived: bool = False) -> list[dict]:
        q = (
            select(InvestmentGoal)
            .where(InvestmentGoal.family_id == self.family_id)
            .order_by(InvestmentGoal.priority, InvestmentGoal.name)
        )
        if not include_archived:
            q = q.where(InvestmentGoal.status != "ARCHIVED")
        goals = list(self.db.execute(q).scalars())
        if not goals:
            return []
        alloc, targets, ctx = self._context([g.id for g in goals])
        return [
            {
                **self._summarise(g, targets.get(g.id), alloc.get(g.id, []), ctx),
                "funds": None,
            }
            for g in goals
        ]

    def detail(self, goal_id) -> dict:
        g = self.get(goal_id)
        alloc, targets, ctx = self._context([g.id])
        out = self._summarise(g, targets.get(g.id), alloc.get(g.id, []), ctx)
        out["members"] = [{"member_id": str(m.id), "name": m.display_name, "role": r} for m, r in self.db.execute(
            select(FamilyMember, GoalMember.role).join(GoalMember, GoalMember.member_id == FamilyMember.id).where(GoalMember.goal_id == g.id))]  # fmt: skip
        out["target_history"] = [
            {"amount_today": str(t.target_amount_today), "date": t.target_date.isoformat() if t.target_date else None, "from": t.effective_from.isoformat(), "current": t.superseded_at is None}
            for t in self.db.execute(select(GoalTarget).where(GoalTarget.goal_id == g.id).order_by(GoalTarget.effective_from.desc(), GoalTarget.superseded_at.is_(None).desc())).scalars()
        ]  # fmt: skip
        return out

    def summary(self) -> dict:
        goals = self.list_goals()
        active = [g for g in goals if g["status"] == "ACTIVE"]
        dated = [g for g in active if g["kind"] == "TARGET"]
        total_target = sum(
            (Decimal(g["target"]["amount_today"]) for g in dated if g["target"]["amount_today"]),
            Decimal(0),
        )
        total_value = sum((Decimal(g["allocated_value"]) for g in active), Decimal(0))
        return {"goals": len(goals), "active": len(active), "dated": len(dated), "open": len(active) - len(dated),
                "target_today": str(total_target.quantize(Q2)), "allocated_value": str(total_value.quantize(Q2)),
                "needs_decision": sum(1 for g in goals if g["has_pending_decision"])}  # fmt: skip

    # ------------------------------------------------------------------ contributions
    def add_contribution(self, goal_id, data: dict) -> dict:
        g = self.get(goal_id)
        kind = data.get("kind", "PLANNED")
        if kind not in ("PLANNED", "ACTUAL"):
            raise ServiceError("BAD_VALUE", "kind must be PLANNED or ACTUAL", 422)
        amount = _dec(data.get("amount"), "amount", Decimal("0.01"))
        if amount is None:
            raise ServiceError("BAD_VALUE", "amount is required", 422)
        d = data.get("contribution_date") or date.today().isoformat()
        c = GoalContribution(goal_id=g.id, member_id=self._member(data["member_id"]).id if data.get("member_id") else None, kind=kind,
                             amount=amount, contribution_date=date.fromisoformat(d) if isinstance(d, str) else d, note=data.get("note"))  # fmt: skip
        self.db.add(c)
        self.db.commit()
        return {"id": str(c.id)}

    def contributions(self, goal_id) -> list[dict]:
        g = self.get(goal_id)
        rows = self.db.execute(select(GoalContribution, FamilyMember.display_name).outerjoin(FamilyMember, FamilyMember.id == GoalContribution.member_id)
                               .where(GoalContribution.goal_id == g.id).order_by(GoalContribution.contribution_date.desc())).all()  # fmt: skip
        return [
            {
                "id": str(c.id),
                "kind": c.kind,
                "amount": str(c.amount),
                "date": c.contribution_date.isoformat(),
                "member": n,
                "note": c.note,
            }
            for c, n in rows
        ]
