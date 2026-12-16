"""Goal allocation of holding units. Every mutation: one DB transaction, the holding row locked
FOR UPDATE first, a history row per unit movement, and the DB's deferred invariant trigger as the
final guard (holding.units = goals + general - pending)."""

from collections import defaultdict
from decimal import ROUND_HALF_EVEN, Decimal
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.errors import ServiceError
from app.domain.allocation import (
    GENERAL,
    POLICIES,
    AllocationError,
    Buckets,
    mirror_distribution,
    plan_debit,
    plan_purchase,
    split_by_percent,
)
from app.models.foundation import AuditLog
from app.models.goals import (
    AllocationPending,
    AllocationPolicy,
    GeneralAllocation,
    GoalAllocation,
    GoalAllocationHistory,
    HoldingSplitRule,
    InvestmentGoal,
)
from app.models.ledger import Folio, Holding, MutualFundScheme, Transaction

U6 = Decimal("0.000001")
ACTIVE_GOAL = "ACTIVE"


def _bucket_type(key: str) -> str:
    return "GENERAL" if key == GENERAL else "GOAL"


def _goal_id(key: str):
    return None if key == GENERAL else UUID(key)


def parse_units(value, field: str = "units") -> Decimal:
    try:
        d = Decimal(str(value))
    except Exception:  # noqa: BLE001
        raise ServiceError("BAD_UNITS", f"{field} must be a number", 422) from None
    if not d.is_finite() or d <= 0:
        raise ServiceError("BAD_UNITS", f"{field} must be greater than zero", 422)
    if d != d.quantize(U6):
        raise ServiceError("BAD_UNITS", f"{field} can have at most 6 decimal places", 422)
    return d


class AllocationService:
    def __init__(self, db: Session, family_id, user_id=None):
        self.db, self.family_id, self.user_id = db, family_id, user_id
        self._cache: dict = {}  # holding_id -> Buckets (loaded under lock)
        self._rules: dict = {}
        self._policy: AllocationPolicy | None = None

    # ------------------------------------------------------------------ policy
    def default_policy(self) -> AllocationPolicy:
        if self._policy is None:
            p = self.db.execute(
                select(AllocationPolicy).where(
                    AllocationPolicy.family_id == self.family_id, AllocationPolicy.is_default
                )
            ).scalar_one_or_none()
            if p is None:  # confirmed by the owner: PROPORTIONAL is the default (docs/phase1/11)
                p = AllocationPolicy(
                    family_id=self.family_id,
                    name="Default",
                    version=1,
                    rule="PROPORTIONAL",
                    is_default=True,
                )
                self.db.add(p)
                self.db.flush()
            self._policy = p
        return self._policy

    def set_policy(
        self, rule: str, params: dict | None = None, name: str = "Default"
    ) -> AllocationPolicy:
        if rule not in POLICIES:
            raise ServiceError("BAD_POLICY", f"rule must be one of {', '.join(POLICIES)}", 422)
        params = params or {}
        if rule == "NAMED_GOAL_ORDER":
            order = params.get("order")
            if not order or not isinstance(order, list):
                raise ServiceError(
                    "BAD_POLICY",
                    "NAMED_GOAL_ORDER needs params.order: a list of GENERAL / goal ids",
                    422,
                )
            for key in order:
                if key != GENERAL:
                    self._goal(key)
        cur = self.default_policy()
        version = (self.db.scalar(select(func.max(AllocationPolicy.version)).where(
            AllocationPolicy.family_id == self.family_id, AllocationPolicy.name == name)) or 0) + 1  # fmt: skip
        cur.is_default = False
        self.db.flush()
        p = AllocationPolicy(
            family_id=self.family_id,
            name=name,
            version=version,
            rule=rule,
            params=params,
            is_default=True,
            created_by=self.user_id,
        )
        self.db.add(p)
        self.db.flush()
        self._policy = p
        self._audit("allocation_policy", p.id, "set", {"rule": rule, "version": version})
        self.db.commit()
        return p

    # ------------------------------------------------------------------ loading
    def _goal(self, goal_id, active_only: bool = False) -> InvestmentGoal:
        try:
            g = self.db.get(InvestmentGoal, UUID(str(goal_id)))
        except ValueError:
            g = None
        if g is None or g.family_id != self.family_id:
            raise ServiceError("GOAL_NOT_FOUND", "Goal not found", 404)
        if active_only and g.status != ACTIVE_GOAL:
            raise ServiceError(
                "GOAL_NOT_ACTIVE",
                f"Goal '{g.name}' is {g.status.lower()}; units can only go to active goals",
                409,
            )
        return g

    def lock_holding(self, holding_id) -> Holding:
        try:
            hid = UUID(str(holding_id))
        except ValueError:
            raise ServiceError("HOLDING_NOT_FOUND", "Holding not found", 404) from None
        h = self.db.execute(
            select(Holding)
            .where(Holding.id == hid, Holding.family_id == self.family_id)
            .with_for_update()
        ).scalar_one_or_none()
        if h is None:
            raise ServiceError("HOLDING_NOT_FOUND", "Holding not found", 404)
        return h

    def buckets(self, hid) -> Buckets:
        if hid not in self._cache:
            b = Buckets()
            for gid, u in self.db.execute(
                select(GoalAllocation.goal_id, GoalAllocation.units).where(
                    GoalAllocation.holding_id == hid
                )
            ):
                b.goals[str(gid)] = u
            b.general = self.db.scalar(
                select(GeneralAllocation.units).where(GeneralAllocation.holding_id == hid)
            ) or Decimal(0)
            b.pending = self.db.scalar(
                select(AllocationPending.units).where(AllocationPending.holding_id == hid)
            ) or Decimal(0)
            self._cache[hid] = b
        return self._cache[hid]

    def split_rule(self, hid) -> dict[str, Decimal] | None:
        if hid not in self._rules:
            rows = self.db.execute(select(HoldingSplitRule.bucket_type, HoldingSplitRule.goal_id, HoldingSplitRule.percent)
                                   .where(HoldingSplitRule.holding_id == hid, HoldingSplitRule.superseded_at.is_(None))).all()  # fmt: skip
            self._rules[hid] = {
                (GENERAL if t == "GENERAL" else str(g)): p for t, g, p in rows
            } or None
        return self._rules[hid]

    # ------------------------------------------------------------------ persistence
    def _log(
        self,
        hid,
        event,
        frm: str | None,
        to: str | None,
        units: Decimal,
        *,
        txn_id=None,
        reason=None,
        reverses=None,
        policy=False,
        detail=None,
    ):
        pol = self.default_policy() if policy else None
        self.db.add(GoalAllocationHistory(
            holding_id=hid, event_type=event,
            from_bucket_type=None if frm is None else ("PENDING" if frm == "PENDING" else _bucket_type(frm)),
            from_goal_id=None if frm in (None, GENERAL, "PENDING") else UUID(frm),
            to_bucket_type=None if to is None else ("PENDING" if to == "PENDING" else _bucket_type(to)),
            to_goal_id=None if to in (None, GENERAL, "PENDING") else UUID(to),
            units=units, policy_id=pol.id if pol else None, policy_version=pol.version if pol else None,
            caused_by_txn_id=txn_id, reverses_id=reverses, reason=reason, detail=detail or {}, actor_user_id=self.user_id,
        ))  # fmt: skip

    def flush_buckets(self, hid, caused_by_txn=None) -> None:
        """Write the in-memory buckets of one holding to the allocation tables."""
        b = self.buckets(hid)
        db = self.db
        have = {
            str(g): row
            for g, row in db.execute(
                select(GoalAllocation.goal_id, GoalAllocation).where(
                    GoalAllocation.holding_id == hid
                )
            )
        }
        for key, u in b.goals.items():
            if key in have:
                if have[key].units != u:
                    have[key].units = u
            else:
                db.add(GoalAllocation(goal_id=UUID(key), holding_id=hid, units=u))
        for key, row in have.items():
            if key not in b.goals:
                db.delete(row)
        gen = db.get(GeneralAllocation, hid)
        if gen is None:
            if b.general != 0:
                db.add(GeneralAllocation(holding_id=hid, units=b.general))
        elif gen.units != b.general:
            gen.units = b.general
        pend = db.get(AllocationPending, hid)
        if b.pending > 0:
            if pend is None:
                db.add(
                    AllocationPending(
                        holding_id=hid, units=b.pending, caused_by_txn_id=caused_by_txn
                    )
                )
            else:
                pend.units = b.pending
                if caused_by_txn:
                    pend.caused_by_txn_id = caused_by_txn
        elif pend is not None:
            db.delete(pend)
        db.flush()

    def _audit(self, entity: str, entity_id, action: str, after: dict | None = None) -> None:
        self.db.add(
            AuditLog(
                family_id=self.family_id,
                user_id=self.user_id,
                entity_type=entity,
                entity_id=str(entity_id),
                action=action,
                after=after,
            )
        )

    # ------------------------------------------------------------------ manual operations
    def _units_or_percent(self, h: Holding, units, percent) -> tuple[Decimal, Decimal | None]:
        if (units is None) == (percent is None):
            raise ServiceError("BAD_AMOUNT", "Give either units or percent, not both", 422)
        if units is not None:
            return parse_units(units), None
        try:
            pct = Decimal(str(percent))
        except Exception:  # noqa: BLE001
            raise ServiceError("BAD_AMOUNT", "percent must be a number", 422) from None
        if not (0 < pct <= 100):
            raise ServiceError("BAD_AMOUNT", "percent must be between 0 and 100", 422)
        return (h.units * pct / 100).quantize(U6, rounding=ROUND_HALF_EVEN), pct

    def move(
        self, holding_id, frm: str, to: str, units=None, percent=None, reason: str | None = None
    ) -> dict:
        """Move units between buckets (GENERAL or a goal id). ALLOCATE / RELEASE / TRANSFER by shape."""
        if frm == to:
            raise ServiceError("SAME_BUCKET", "Source and destination are the same", 422)
        h = self.lock_holding(holding_id)
        for key in (frm, to):
            if key != GENERAL:
                self._goal(key, active_only=(key == to))
        amount, pct = self._units_or_percent(h, units, percent)
        if amount <= 0:
            raise ServiceError("BAD_AMOUNT", "That percentage is too small to move any units", 422)
        b = self.buckets(h.id)
        have = b.get(frm)
        if amount > have:
            label = "General" if frm == GENERAL else self._goal(frm).name
            raise ServiceError(
                "ALLOCATION_EXCEEDS_HOLDING",
                f"Requested {amount}, available in {label} {have}",
                422,
            )
        b.add(frm, -amount)
        b.add(to, amount)
        event = "ALLOCATE" if frm == GENERAL else ("RELEASE" if to == GENERAL else "TRANSFER")
        self._log(
            h.id,
            event,
            frm,
            to,
            amount,
            reason=reason,
            detail={"percent_entered": str(pct)} if pct else {},
        )
        self.flush_buckets(h.id)
        self._audit(
            "holding_allocation", h.id, event.lower(), {"from": frm, "to": to, "units": str(amount)}
        )
        self.db.commit()
        return {
            "units": str(amount),
            "percent_of_holding": str((amount / h.units * 100).quantize(Decimal("0.0001")))
            if h.units
            else None,
        }

    def set_split_rule(self, holding_id, rule: list[dict] | None) -> dict:
        h = self.lock_holding(holding_id)
        percents: dict[str, Decimal] = {}
        for item in rule or []:
            key = (
                GENERAL
                if item.get("bucket", GENERAL) == GENERAL and not item.get("goal_id")
                else str(item["goal_id"])
            )
            if key != GENERAL:
                self._goal(key, active_only=True)
            if key in percents:
                raise ServiceError("BAD_RULE", "A bucket appears twice in the rule", 422)
            pct = Decimal(str(item["percent"]))
            if pct <= 0:
                raise ServiceError("BAD_RULE", "Each percent must be above zero", 422)
            percents[key] = pct
        if rule and sum(percents.values()) != 100:
            raise ServiceError(
                "BAD_RULE", f"Percentages add up to {sum(percents.values())}, not 100", 422
            )
        now = func.now()
        self.db.execute(
            update(HoldingSplitRule)
            .where(HoldingSplitRule.holding_id == h.id, HoldingSplitRule.superseded_at.is_(None))
            .values(superseded_at=now)
        )
        for key, pct in percents.items():
            self.db.add(
                HoldingSplitRule(
                    holding_id=h.id,
                    bucket_type=_bucket_type(key),
                    goal_id=_goal_id(key),
                    percent=pct,
                )
            )
        self._audit(
            "holding_split_rule",
            h.id,
            "set" if percents else "clear",
            {k: str(v) for k, v in percents.items()},
        )
        self.db.commit()
        return {"rule": {k: str(v) for k, v in percents.items()}}

    def resplit(self, holding_id, reason: str | None = None) -> dict:
        """Re-split ALL current units of a holding to its rule (audited moves). Refused while a decision is pending."""
        h = self.lock_holding(holding_id)
        rule = self.split_rule(h.id)
        if not rule:
            raise ServiceError("NO_RULE", "This holding has no split rule", 409)
        b = self.buckets(h.id)
        if b.pending > 0:
            raise ServiceError(
                "PENDING_DECISION", "Resolve the pending decision on this holding first", 409
            )
        target = split_by_percent(h.units, rule)
        surplus = {k: b.get(k) - target.get(k, Decimal(0)) for k in set(b.keys) | set(target)}
        givers = sorted(((k, v) for k, v in surplus.items() if v > 0), key=lambda kv: kv[0])
        takers = sorted(((k, -v) for k, v in surplus.items() if v < 0), key=lambda kv: kv[0])
        moves = 0
        for tk, need in takers:
            for i, (gk, have) in enumerate(givers):
                if need == 0:
                    break
                x = min(need, have)
                if x <= 0:
                    continue
                b.add(gk, -x)
                b.add(tk, x)
                self._log(
                    h.id, "RESPLIT", gk, tk, x, reason=reason or "Re-split to the holding's rule"
                )
                givers[i] = (gk, have - x)
                need -= x
                moves += 1
        self.flush_buckets(h.id)
        self._audit("holding_allocation", h.id, "resplit", {"moves": moves})
        self.db.commit()
        return {"moves": moves}

    def resolve_pending(
        self, holding_id, distribution: list[dict], reason: str | None = None
    ) -> dict:
        """Choose which buckets bear (part of) an unresolved debit."""
        h = self.lock_holding(holding_id)
        b = self.buckets(h.id)
        if b.pending <= 0:
            raise ServiceError("NOTHING_PENDING", "No pending decision on this holding", 409)
        total = Decimal(0)
        seen: set = set()
        for item in distribution:
            key = (
                item["bucket"]
                if item["bucket"] == GENERAL
                else str(
                    item["goal_id"] if "goal_id" in item and item["goal_id"] else item["bucket"]
                )
            )
            if key in seen:
                raise ServiceError("BAD_DISTRIBUTION", "A bucket appears twice", 422)
            seen.add(key)
            u = parse_units(item["units"])
            if key != GENERAL:
                self._goal(key)
            if u > b.get(key):
                raise ServiceError(
                    "ALLOCATION_EXCEEDS_HOLDING", f"Requested {u}, available {b.get(key)}", 422
                )
            total += u
        if total > b.pending:
            raise ServiceError(
                "BAD_DISTRIBUTION",
                f"You assigned {total} units but only {b.pending} are pending",
                422,
            )
        for item in distribution:
            key = (
                item["bucket"]
                if item["bucket"] == GENERAL
                else str(item["goal_id"] or item["bucket"])
            )
            u = parse_units(item["units"])
            b.add(key, -u)
            self._log(h.id, "PENDING_RESOLVED", key, "PENDING", u, reason=reason, policy=True)
        b.pending -= total
        self.flush_buckets(h.id)
        self._audit("holding_allocation", h.id, "resolve_pending", {"units": str(total)})
        self.db.commit()
        return {"resolved": str(total.quantize(U6)), "still_pending": str(b.pending.quantize(U6))}

    # ------------------------------------------------------------------ import hooks
    def _purchase(self, hid, units: Decimal, txn_id) -> None:
        b = self.buckets(hid)
        for key, u in plan_purchase(b, units, self.split_rule(hid)).items():
            b.add(key, u)
            self._log(
                hid,
                "AUTO_ON_PURCHASE",
                None,
                key,
                u,
                txn_id=txn_id,
                policy=True,
                reason="New units",
            )

    def _debit(self, hid, units: Decimal, txn_id) -> tuple[dict, Decimal]:
        b = self.buckets(hid)
        if units > b.holding_units:
            raise ServiceError(
                "ALLOCATION_INSUFFICIENT",
                f"A redemption of {units} units exceeds the {b.holding_units} units this holding has at that point",
                409,
            )
        pol = self.default_policy()
        debits, pend = plan_debit(b, units, pol.rule, pol.params)
        for key, u in debits.items():
            b.add(key, -u)
            self._log(hid, "AUTO_ON_REDEMPTION", key, None, u, txn_id=txn_id, policy=True)
        if pend > 0:
            b.pending += pend
            self._log(
                hid,
                "PENDING_CREATED",
                None,
                "PENDING",
                pend,
                txn_id=txn_id,
                policy=True,
                reason="Decision needed: which goal bears these units",
            )
        return debits, pend

    def apply_new_transactions(self, txns: list[Transaction], pairs: dict) -> None:
        """Called inside import confirm, before holding.units is recomputed. `pairs`: out_txn_id -> in_txn_id."""
        by_id = {t.id: t for t in txns}
        in_of = {o: by_id[i] for o, i in pairs.items() if o in by_id and i in by_id}
        paired_in = {t.id for t in in_of.values()}
        touched: dict = {}
        for t in sorted(
            (t for t in txns if t.units != 0), key=lambda t: (t.txn_date, 0 if t.units > 0 else 1)
        ):
            if t.id in paired_in:
                continue
            self.lock_holding(t.holding_id)
            if t.units > 0:
                self._purchase(t.holding_id, t.units, t.id)
            else:
                debits, pend = self._debit(t.holding_id, -t.units, t.id)
                partner = in_of.get(t.id)
                if partner is not None:
                    self.lock_holding(partner.holding_id)
                    dist = mirror_distribution(debits, pend, partner.units)
                    b = self.buckets(partner.holding_id)
                    for key, u in dist.items():
                        b.add(key, u)
                        self._log(
                            partner.holding_id,
                            "AUTO_ON_PURCHASE",
                            None,
                            key,
                            u,
                            txn_id=partner.id,
                            policy=True,
                            reason="Switch: follows the source's buckets",
                        )
                    touched[partner.holding_id] = partner.id
            touched[t.holding_id] = t.id
        for hid, txn_id in touched.items():
            self.flush_buckets(hid, txn_id)
        for t in txns:  # holdings whose rows only got a purchase etc. are already in `touched`
            if t.holding_id not in touched and t.units != 0:
                self.flush_buckets(t.holding_id, t.id)

    def reverse_for_transactions(self, txn_ids: list, holdings_names: dict | None = None) -> None:
        """Called by import rollback before units are recomputed. Refuses (409 ROLLBACK_BLOCKED) when
        later allocation decisions depend on the units being removed."""
        if not txn_ids:
            return
        db = self.db
        events = db.execute(
            select(GoalAllocationHistory).where(
                GoalAllocationHistory.caused_by_txn_id.in_(txn_ids),
                GoalAllocationHistory.event_type.in_(("AUTO_ON_PURCHASE", "AUTO_ON_REDEMPTION", "PENDING_CREATED")),
            ).order_by(GoalAllocationHistory.seq.desc())
        ).scalars().all()  # fmt: skip
        already = set(
            db.execute(
                select(GoalAllocationHistory.reverses_id).where(
                    GoalAllocationHistory.reverses_id.isnot(None)
                )
            ).scalars()
        )
        events = [e for e in events if e.id not in already]
        blocked: dict = defaultdict(list)
        with_events = {e.caused_by_txn_id for e in events}
        touched: set = set()
        for e in events:
            self.lock_holding(e.holding_id)
            b = self.buckets(e.holding_id)
            key = str(e.to_goal_id) if e.to_goal_id else GENERAL
            fkey = str(e.from_goal_id) if e.from_goal_id else GENERAL
            try:
                if e.event_type == "AUTO_ON_PURCHASE":
                    b.add(key, -e.units)
                    self._log(
                        e.holding_id,
                        "REVERSAL",
                        key,
                        None,
                        e.units,
                        txn_id=e.caused_by_txn_id,
                        reverses=e.id,
                        reason="Import rolled back",
                    )
                elif e.event_type == "AUTO_ON_REDEMPTION":
                    b.add(fkey, e.units)
                    self._log(
                        e.holding_id,
                        "REVERSAL",
                        None,
                        fkey,
                        e.units,
                        txn_id=e.caused_by_txn_id,
                        reverses=e.id,
                        reason="Import rolled back",
                    )
                else:  # PENDING_CREATED
                    if b.pending < e.units:
                        raise AllocationError(
                            "PENDING_RESOLVED", "pending decision already resolved"
                        )
                    b.pending -= e.units
                    self._log(
                        e.holding_id,
                        "REVERSAL",
                        "PENDING",
                        None,
                        e.units,
                        txn_id=e.caused_by_txn_id,
                        reverses=e.id,
                        reason="Import rolled back",
                    )
            except AllocationError as exc:
                blocked[e.holding_id].append(exc.message)
            touched.add(e.holding_id)
        # transactions imported before allocation existed have no events: net them against GENERAL
        legacy = db.execute(
            select(Transaction.holding_id, func.sum(Transaction.units))
            .where(
                Transaction.id.in_(txn_ids),
                Transaction.id.not_in(with_events or {UUID(int=0)}),
                Transaction.units != 0,
            )
            .group_by(Transaction.holding_id)
        ).all()
        for hid, net in legacy:
            self.lock_holding(hid)
            b = self.buckets(hid)
            try:
                b.add(GENERAL, -net)
                self._log(
                    hid,
                    "REVERSAL",
                    GENERAL if net > 0 else None,
                    None if net > 0 else GENERAL,
                    abs(net),
                    reason="Import rolled back (imported before allocation existed)",
                )
            except AllocationError:
                blocked[hid].append(
                    "not enough unallocated (General) units: they were allocated to goals after the import"
                )
            touched.add(hid)
        if blocked:
            names = dict(
                db.execute(
                    select(Holding.id, MutualFundScheme.display_name)
                    .join(MutualFundScheme, MutualFundScheme.id == Holding.scheme_id)
                    .where(Holding.id.in_(list(blocked)))
                ).all()
            )
            raise ServiceError(
                "ROLLBACK_BLOCKED",
                "Units from this import were already allocated to goals. Release or move them first, then roll back.",
                409,
                details=[
                    {"holding_id": str(h), "scheme": names.get(h, ""), "reasons": sorted(set(r))}
                    for h, r in blocked.items()
                ],
            )
        for hid in touched:
            self.flush_buckets(hid)

    # ------------------------------------------------------------------ views
    def holding_split(self, holding_id) -> dict:
        h = self.db.execute(
            select(Holding).where(Holding.id == holding_id, Holding.family_id == self.family_id)
        ).scalar_one_or_none()
        if h is None:
            raise ServiceError("HOLDING_NOT_FOUND", "Holding not found", 404)
        b = self.buckets(h.id)
        names = {
            str(g.id): g
            for g in self.db.execute(
                select(InvestmentGoal).where(InvestmentGoal.family_id == self.family_id)
            ).scalars()
        }

        def pct(u: Decimal):
            return str((u / h.units * 100).quantize(Decimal("0.01"))) if h.units else None

        rule = self.split_rule(h.id)
        return {
            "holding_id": str(h.id), "units": str(h.units.quantize(U6)),
            "goals": [{"goal_id": k, "name": names[k].name, "status": names[k].status, "units": str(u.quantize(U6)), "percent": pct(u)} for k, u in sorted(b.goals.items(), key=lambda kv: names[kv[0]].name)],
            "general": {"units": str(b.general.quantize(U6)), "percent": pct(b.general)},
            "pending": {"units": str(b.pending.quantize(U6)), "note": "Units goals still hold on paper that left the holding; choose which goal bears them."} if b.pending > 0 else None,
            "balanced": b.holding_units == h.units,
            "split_rule": {k: str(v) for k, v in rule.items()} if rule else None,
        }  # fmt: skip

    def holdings_overview(self) -> list[dict]:
        rows = self.db.execute(
            select(Holding, MutualFundScheme, Folio)
            .join(MutualFundScheme, MutualFundScheme.id == Holding.scheme_id).join(Folio, Folio.id == Holding.folio_id)
            .where(Holding.family_id == self.family_id, Holding.units > 0).order_by(MutualFundScheme.display_name)
        ).all()  # fmt: skip
        goals_by_h: dict = defaultdict(Decimal)
        for hid, u in self.db.execute(select(GoalAllocation.holding_id, GoalAllocation.units)):
            goals_by_h[hid] += u
        gen = dict(
            self.db.execute(select(GeneralAllocation.holding_id, GeneralAllocation.units)).all()
        )
        pend = dict(
            self.db.execute(select(AllocationPending.holding_id, AllocationPending.units)).all()
        )
        return [
            {"holding_id": str(h.id), "scheme": s.display_name, "folio_masked": f"XXXXXXX{f.folio_last4}", "units": str(h.units),
             "in_goals": str(goals_by_h.get(h.id, Decimal(0))), "general": str(gen.get(h.id, Decimal(0))), "pending": str(pend.get(h.id, Decimal(0)))}
            for h, s, f in rows
        ]  # fmt: skip

    def pending_list(self) -> list[dict]:
        rows = self.db.execute(
            select(AllocationPending, Holding, MutualFundScheme)
            .join(Holding, Holding.id == AllocationPending.holding_id).join(MutualFundScheme, MutualFundScheme.id == Holding.scheme_id)
            .where(Holding.family_id == self.family_id)
        ).all()  # fmt: skip
        return [
            {
                "holding_id": str(p.holding_id),
                "scheme": s.display_name,
                "units": str(p.units),
                "since": p.created_at.isoformat(),
                "split": self.holding_split(p.holding_id),
            }
            for p, h, s in rows
        ]

    def history(self, *, goal_id=None, holding_id=None, limit: int = 100) -> list[dict]:
        q = (
            select(GoalAllocationHistory, Holding.family_id)
            .join(Holding, Holding.id == GoalAllocationHistory.holding_id)
            .where(Holding.family_id == self.family_id)
        )
        if goal_id:
            q = q.where(
                (GoalAllocationHistory.to_goal_id == goal_id)
                | (GoalAllocationHistory.from_goal_id == goal_id)
            )
        if holding_id:
            q = q.where(GoalAllocationHistory.holding_id == holding_id)
        rows = self.db.execute(q.order_by(GoalAllocationHistory.seq.desc()).limit(limit)).all()
        goal_names = {
            g.id: g.name
            for g in self.db.execute(
                select(InvestmentGoal).where(InvestmentGoal.family_id == self.family_id)
            ).scalars()
        }
        scheme = dict(
            self.db.execute(
                select(Holding.id, MutualFundScheme.display_name)
                .join(MutualFundScheme, MutualFundScheme.id == Holding.scheme_id)
                .where(Holding.family_id == self.family_id)
            ).all()
        )

        def label(btype, gid):
            return (
                None
                if btype is None
                else (
                    "General"
                    if btype == "GENERAL"
                    else "Pending decision"
                    if btype == "PENDING"
                    else goal_names.get(gid, "Goal")
                )
            )

        return [
            {"seq": e.seq, "at": e.created_at.isoformat(), "event": e.event_type, "scheme": scheme.get(e.holding_id), "holding_id": str(e.holding_id),
             "from": label(e.from_bucket_type, e.from_goal_id), "to": label(e.to_bucket_type, e.to_goal_id), "units": str(e.units),
             "policy_version": e.policy_version, "reason": e.reason, "reversal": e.reverses_id is not None}
            for e, _ in rows
        ]  # fmt: skip

    def check_invariants(self) -> list[dict]:
        """Independent recomputation (the DB trigger is the real guard; this reports, never repairs)."""
        out = []
        goals = defaultdict(Decimal)
        for hid, u in self.db.execute(select(GoalAllocation.holding_id, GoalAllocation.units)):
            goals[hid] += u
        gen = dict(
            self.db.execute(select(GeneralAllocation.holding_id, GeneralAllocation.units)).all()
        )
        pend = dict(
            self.db.execute(select(AllocationPending.holding_id, AllocationPending.units)).all()
        )
        for hid, units in self.db.execute(
            select(Holding.id, Holding.units).where(Holding.family_id == self.family_id)
        ):
            expected = goals.get(hid, 0) + gen.get(hid, 0) - pend.get(hid, 0)
            if expected != units:
                out.append({"holding_id": str(hid), "units": str(units), "buckets": str(expected)})
        return out
