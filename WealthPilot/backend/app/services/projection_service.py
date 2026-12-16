"""Goal projections (three scenarios), wealth gap, saved snapshots, and the stand-alone calculator."""

from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ServiceError
from app.domain.projection import (
    COMPOUNDING,
    PROJECTION_VERSION,
    effective_annual,
    fd_future_value,
    fv_lump,
    fv_sip,
    money,
    monthly_rate,
    months_between,
    project_goal,
    required_sip,
    sip_paid,
    yearly_path,
)
from app.models.foundation import AuditLog, Family
from app.models.projections import GoalProjection
from app.services.goals_service import GoalsService

ZERO = Decimal(0)
SCENARIOS = ("CONSERVATIVE", "BASE", "OPTIMISTIC")
# Placeholders to be confirmed by the family: return, and how far inflation sits from the goal's own rate.
DEFAULTS = {
    "CONSERVATIVE": {"return": "0.08", "inflation_offset": "0.01"},
    "BASE": {"return": "0.10", "inflation_offset": "0"},
    "OPTIMISTIC": {"return": "0.12", "inflation_offset": "-0.01"},
}
_TARGET_FIELD = {
    "CONSERVATIVE": "expected_return_conservative",
    "BASE": "expected_return_base",
    "OPTIMISTIC": "expected_return_optimistic",
}


def _dec(v, name: str, lo: Decimal, hi: Decimal) -> Decimal:
    try:
        d = Decimal(str(v))
    except Exception:  # noqa: BLE001
        raise ServiceError("BAD_VALUE", f"{name} must be a number", 422) from None
    if not (lo <= d <= hi):
        raise ServiceError("BAD_VALUE", f"{name} must be between {lo} and {hi}", 422)
    return d


class ProjectionService:
    def __init__(self, db: Session, family_id, user_id=None):
        self.db, self.family_id, self.user_id = db, family_id, user_id
        self.goals = GoalsService(db, family_id, user_id)

    # ------------------------------------------------------------------ family defaults
    def settings(self) -> dict:
        fam = self.db.get(Family, self.family_id)
        saved = (fam.settings or {}).get("scenarios") or {}
        out = {}
        for sc in SCENARIOS:
            out[sc] = {**DEFAULTS[sc], **(saved.get(sc) or {})}
        return {
            "scenarios": out,
            "is_default": not saved,
            "note": "Assumptions you can change. They are not predictions.",
        }

    def set_settings(self, data: dict) -> dict:
        clean = {}
        for sc in SCENARIOS:
            row = (data.get("scenarios") or {}).get(sc)
            if row is None:
                continue
            clean[sc] = {
                "return": str(_dec(row.get("return"), f"{sc} return", Decimal("-0.5"), Decimal(1))),
                "inflation_offset": str(
                    _dec(
                        row.get("inflation_offset", "0"),
                        f"{sc} inflation offset",
                        Decimal("-0.2"),
                        Decimal("0.2"),
                    )
                ),
            }
        merged = {**(self.settings()["scenarios"]), **clean}
        r = {sc: Decimal(merged[sc]["return"]) for sc in SCENARIOS}
        if not (r["CONSERVATIVE"] <= r["BASE"] <= r["OPTIMISTIC"]):
            raise ServiceError(
                "BAD_VALUE", "Returns must go from Conservative up to Base up to Optimistic", 422
            )
        fam = self.db.get(Family, self.family_id)
        fam.settings = {**(fam.settings or {}), "scenarios": merged}
        self.db.add(
            AuditLog(family_id=self.family_id, user_id=self.user_id, entity_type="family", entity_id=str(fam.id),
                     action="scenario_defaults", after=merged)
        )  # fmt: skip
        self.db.commit()
        return self.settings()

    # ------------------------------------------------------------------ projection
    def _one(
        self, summ: dict, target, sip_override: Decimal | None, today: date, defaults: dict
    ) -> dict:
        months = months_between(today, target.target_date)
        fds = summ["fixed_deposits"]
        fd_now = sum((Decimal(f["value_today"]) for f in fds), ZERO)
        allocated = Decimal(summ["allocated_value"])
        mf_value = allocated - fd_now
        sip = sip_override if sip_override is not None else (target.planned_monthly_sip or ZERO)
        step = target.sip_step_up_pct or ZERO
        inflate = target.inflation_mode == "INFLATION_ADJUSTED"
        results, assumptions = {}, {}
        for sc in SCENARIOS:
            ret = getattr(target, _TARGET_FIELD[sc])
            ret = ret if ret is not None else Decimal(defaults[sc]["return"])
            infl = target.inflation_rate + Decimal(defaults[sc]["inflation_offset"])
            # deposits keep their own rate (renewed at the same rate); the rest follows the scenario
            fixed_fv = sum(
                (
                    fd_future_value(Decimal(f["value_today"]), Decimal(f["effective_rate"]), months)
                    for f in fds
                ),
                ZERO,
            )
            p = project_goal(
                allocated=mf_value, fixed_fv=fixed_fv, target_today=target.target_amount_today, months=months,
                annual_return=ret, inflation=infl, inflate=inflate, monthly_sip=sip, step_up=step,
            )  # fmt: skip
            results[sc] = {
                k: (str(v) if isinstance(v, Decimal) else v) for k, v in p.__dict__.items()
            }
            assumptions[sc] = {"return": str(ret), "inflation": str(infl), "inflation_mode": target.inflation_mode,
                               "monthly_sip": str(sip), "step_up": str(step), "months": months,
                               "fixed_deposit_fv": str(money(fixed_fv)), "engine": PROJECTION_VERSION}  # fmt: skip
        overdue = target.target_date < today and summ["status"] == "ACTIVE"
        return {
            "goal_id": summ["id"], "name": summ["name"], "category": summ["category"], "status": summ["status"],
            "target_amount_today": str(target.target_amount_today), "target_date": target.target_date.isoformat(),
            "months_left": months, "overdue": overdue, "allocated_value": str(money(allocated)),
            "of_which_fixed_deposits": str(money(fd_now)), "monthly_sip": str(sip), "step_up_pct": str(step),
            "sip_is_what_if": sip_override is not None, "missing_nav": summ["missing_nav"],
            "scenarios": results, "assumptions": assumptions,
        }  # fmt: skip

    def _rows(self, only_goal=None, sip_override: Decimal | None = None) -> list[dict]:
        goals = [self.goals.get(only_goal)] if only_goal else None
        listed = [self.goals.detail(g.id) for g in goals] if goals else [self.goals.detail(x["id"]) for x in self.goals.list_goals() if x["kind"] == "TARGET" and x["status"] == "ACTIVE"]  # fmt: skip
        defaults = self.settings()["scenarios"]
        today = date.today()
        out = []
        for summ in listed:
            if summ["kind"] != "TARGET":
                raise ServiceError(
                    "NOT_DATED",
                    "Projections need a goal with a target date. Open-ended buckets are not projected.",
                    422,
                )
            target = self.goals.current_target(UUID(summ["id"]))
            if target is None or target.target_date is None:
                continue
            out.append(self._one(summ, target, sip_override, today, defaults))
        return out

    def goal_projection(self, goal_id, monthly_sip=None) -> dict:
        sip = (
            _dec(monthly_sip, "monthly_sip", ZERO, Decimal("100000000000"))
            if monthly_sip not in (None, "")
            else None
        )
        rows = self._rows(goal_id, sip)
        if not rows:
            raise ServiceError("NO_TARGET", "This goal has no target to project", 422)
        row = rows[0]
        row["history"] = self.history(goal_id)
        row["defaults"] = self.settings()["scenarios"]
        return row

    def summary(self) -> dict:
        rows = self._rows()
        base = [r["scenarios"]["BASE"] for r in rows]
        zero = Decimal(0)
        by_status = {"ON_TRACK": 0, "NEEDS_ATTENTION": 0, "OFF_TRACK": 0}
        for b in base:
            by_status[b["status"]] += 1
        rows.sort(key=lambda r: -Decimal(r["scenarios"]["BASE"]["wealth_gap"]))
        return {
            "as_of": date.today().isoformat(), "goals": rows, "count": len(rows), "by_status": by_status,
            "totals": {
                "future_target": str(sum((Decimal(b["future_target"]) for b in base), zero)),
                "projected_corpus": str(sum((Decimal(b["projected_corpus"]) for b in base), zero)),
                "wealth_gap": str(sum((Decimal(b["wealth_gap"]) for b in base), zero)),
                "extra_monthly": str(sum((Decimal(b["extra_monthly"]) for b in base), zero)),
                "planned_monthly_sip": str(sum((Decimal(r["monthly_sip"]) for r in rows), zero)),
            },
            "defaults": self.settings(), "label": "Estimates under stated assumptions, not predictions or advice.",
        }  # fmt: skip

    # ------------------------------------------------------------------ snapshots (immutable history)
    def snapshot(self) -> dict:
        saved = skipped = 0
        for r in self._rows():
            target = self.goals.current_target(UUID(r["goal_id"]))
            for sc in SCENARIOS:
                res = r["scenarios"][sc]
                dup = self.db.execute(
                    select(GoalProjection.id).where(
                        GoalProjection.goal_id == UUID(r["goal_id"]), GoalProjection.as_of == date.today(),
                        GoalProjection.scenario == sc, GoalProjection.assumptions == r["assumptions"][sc],
                        GoalProjection.allocated_value == Decimal(r["allocated_value"]),
                    )
                ).first()  # fmt: skip
                if dup:
                    skipped += 1
                    continue
                self.db.add(
                    GoalProjection(
                        goal_id=UUID(r["goal_id"]), goal_target_id=target.id, as_of=date.today(), scenario=sc,
                        assumptions=r["assumptions"][sc], allocated_value=Decimal(r["allocated_value"]),
                        future_target=Decimal(res["future_target"]), projected_corpus=Decimal(res["projected_corpus"]),
                        wealth_gap=Decimal(res["wealth_gap"]), required_sip=Decimal(res["required_sip"]),
                        extra_monthly=Decimal(res["extra_monthly"]), engine_version=PROJECTION_VERSION,
                    )
                )  # fmt: skip
                saved += 1
        self.db.add(
            AuditLog(family_id=self.family_id, user_id=self.user_id, entity_type="projection", entity_id="snapshot",
                     action="snapshot", after={"saved": saved, "skipped_identical": skipped})
        )  # fmt: skip
        self.db.commit()
        return {"saved": saved, "skipped_identical": skipped, "as_of": date.today().isoformat()}

    def history(self, goal_id, scenario: str = "BASE") -> list[dict]:
        g = self.goals.get(goal_id)
        rows = self.db.execute(
            select(GoalProjection).where(GoalProjection.goal_id == g.id, GoalProjection.scenario == scenario)
            .order_by(GoalProjection.as_of, GoalProjection.created_at)
        ).scalars()  # fmt: skip
        return [
            {"as_of": r.as_of.isoformat(), "allocated_value": str(r.allocated_value), "future_target": str(r.future_target),
             "projected_corpus": str(r.projected_corpus), "wealth_gap": str(r.wealth_gap), "required_sip": str(r.required_sip),
             "extra_monthly": str(r.extra_monthly), "engine": r.engine_version}
            for r in rows
        ]  # fmt: skip


# ---------------------------------------------------------------------- calculator (no portfolio data)
def calculate(data: dict) -> dict:
    """mode FD | SIP | LUMPSUM. `rate` is a percent a year (as people say it), `compare_rate` an optional second one."""
    mode = (data.get("mode") or "").upper()
    if mode not in ("FD", "SIP", "LUMPSUM"):
        raise ServiceError("BAD_VALUE", "mode must be FD, SIP or LUMPSUM", 422)
    amount = _dec(data.get("amount"), "amount", Decimal("0.01"), Decimal("100000000000"))
    rate = _dec(data.get("rate"), "rate", Decimal(-50), Decimal(100)) / 100
    years = _dec(data.get("years", 0), "years", ZERO, Decimal(60))
    months = int(
        years * 12 + (_dec(data.get("extra_months", 0), "extra_months", ZERO, Decimal(11)))
    )
    if months < 1:
        raise ServiceError("BAD_VALUE", "Enter a period of at least one month", 422)
    comp = data.get("compounding", "quarterly")
    if mode == "FD" and comp not in COMPOUNDING:
        raise ServiceError("BAD_VALUE", f"compounding must be one of {', '.join(COMPOUNDING)}", 422)
    step = _dec(data.get("step_up", 0), "step_up", ZERO, Decimal(100)) / 100
    infl = (
        _dec(data["inflation"], "inflation", Decimal(-50), Decimal(100)) / 100
        if data.get("inflation") not in (None, "")
        else None
    )

    def run(kind: str, annual: Decimal, nominal_fd: bool) -> dict:
        eff = effective_annual(annual, comp) if nominal_fd else annual
        if kind == "SIP":
            invested, value = sip_paid(amount, months, step), fv_sip(amount, eff, months, step)
        else:
            invested, value = amount, fv_lump(amount, eff, months)
        out = {
            "invested": str(money(invested)), "maturity_value": str(money(value)), "gain": str(money(value - invested)),
            "gain_pct": str(money((value - invested) / invested * 100)), "effective_rate": str(eff.quantize(Decimal("0.000001"))),
        }  # fmt: skip
        if infl is not None:
            real = value / (1 + infl) ** (Decimal(months) / 12)
            out["in_todays_money"] = str(money(real))
        return out

    kind = "SIP" if mode == "SIP" else "LUMP"
    primary = run(kind, rate, mode == "FD")
    res = {
        "mode": mode,
        "months": months,
        "primary": primary,
        "label": "Estimate on the numbers you entered. Not a promise; tax is not included.",
    }
    path_years = (months + 11) // 12
    res["path"] = [
        {"year": p["year"], "invested": str(p["invested"]), "value": str(p["value"])}
        for p in yearly_path(kind if kind == "SIP" else "LUMP", amount, effective_annual(rate, comp) if mode == "FD" else rate, path_years, step)
    ]  # fmt: skip
    if data.get("compare_rate") not in (None, ""):
        cmp_rate = _dec(data["compare_rate"], "compare_rate", Decimal(-50), Decimal(100)) / 100
        res["compare"] = run(kind, cmp_rate, False)
        res["compare_path"] = [
            {"year": p["year"], "invested": str(p["invested"]), "value": str(p["value"])}
            for p in yearly_path(kind, amount, cmp_rate, path_years, step)
        ]  # fmt: skip
        res["difference"] = str(
            money(Decimal(res["compare"]["maturity_value"]) - Decimal(primary["maturity_value"]))
        )
    if data.get("target") not in (None, ""):
        tgt = _dec(data["target"], "target", Decimal("0.01"), Decimal("100000000000000"))
        eff = effective_annual(rate, comp) if mode == "FD" else rate
        lump_now = ZERO if mode == "SIP" else amount
        need = required_sip(tgt, fv_lump(lump_now, eff, months), eff, months, step)
        res["needed_monthly_sip"] = str(money(need))
        res["monthly_rate"] = str(monthly_rate(eff).quantize(Decimal("0.00000001")))
    return res
