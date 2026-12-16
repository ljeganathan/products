"""Builds the only thing that is ever sent to the model: numbers and generic labels.

What is in it: portfolio totals in lakh (2 significant figures), percentages, asset-class and AMFI-category mix,
concentration, per-member shares, per-goal progress, SIP health, FD maturities.
What is never in it: member, goal, family, bank or fund names, PAN, folio, e-mail, exact amounts, dates of birth, notes.
Members and goals appear as "Member 1" / "Goal 1"; the mapping back to real names stays in this app."""

import re
import uuid
from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.privacy import lakh, pct
from app.core.errors import ServiceError
from app.models.foundation import Family, FamilyMember
from app.models.goals import InvestmentGoal
from app.services import analytics, overview, valuation
from app.services.projection_service import ProjectionService
from app.services.sip_service import SipService

ZERO = Decimal(0)
NOTE = "Amounts are in rupees lakh rounded to 2 significant figures. Percentages are rounded to 1 decimal."


def _alias_maps(db: Session, family_id) -> tuple[dict, dict]:
    """alias -> entity, in creation order so an alias never changes meaning when values move."""
    members = db.execute(
        select(FamilyMember)
        .where(FamilyMember.family_id == family_id)
        .order_by(FamilyMember.created_at, FamilyMember.id)
    ).scalars()
    goals = db.execute(
        select(InvestmentGoal)
        .where(InvestmentGoal.family_id == family_id)
        .order_by(InvestmentGoal.created_at, InvestmentGoal.id)
    ).scalars()
    return (
        {f"Member {i}": m for i, m in enumerate(members, 1)},
        {f"Goal {i}": g for i, g in enumerate(goals, 1)},
    )


def build(db: Session, family_id) -> dict:
    """Returns {"payload", "aliases", "names", "allowed"}:
    payload  what is sent;  aliases  alias -> {"type","id"} for display here;
    names    every real name that must never appear in the payload or a question;
    allowed  the generic strings we generated ourselves (skipped by the string check)."""
    ov = overview.overview(db, family_id, None)
    if Decimal(ov["total"]["value"]) <= 0:
        raise ServiceError(
            "AI_NO_DATA",
            "There is nothing to summarise yet. Import a statement or add a fixed deposit first.",
            409,
        )
    members, goals = _alias_maps(db, family_id)
    fam = db.get(Family, family_id)
    by_name_alias = {m.display_name: a for a, m in members.items()}
    goal_alias = {g.id: a for a, g in goals.items()}
    total = Decimal(ov["total"]["value"])

    try:
        ret = analytics.returns_summary(db, family_id, "family", None, None, None)
        xirr = pct(ret["xirr_pct"]) if ret.get("xirr_pct") is not None else None
        years = round(ret["holding_days"] / 365.25, 1) if ret.get("holding_days") else None
    except ServiceError:
        xirr, years = None, None

    items = [i for i in valuation.holdings_valuation(db, family_id) if i["_value"] is not None]
    mf_total = sum((i["_value"] for i in items), ZERO)
    cats: dict = defaultdict(lambda: ZERO)
    for i in items:
        cats[i["category"] or i["asset_class"]] += i["_value"]
    categories = (
        [
            {"category": k, "pct": pct(v / mf_total * 100)}
            for k, v in sorted(cats.items(), key=lambda kv: -kv[1])[:8]
        ]
        if mf_total
        else []
    )
    conc = analytics.concentration_report(db, family_id)

    fd = ov["fixed_deposits"]
    proj = ProjectionService(db, family_id).summary()
    goal_rows = []
    for r in proj["goals"]:
        b = r["scenarios"]["BASE"]
        goal_rows.append(
            {
                "alias": goal_alias.get(uuid.UUID(r["goal_id"]), "Goal ?"),
                "category": r["category"],
                "years_left": round(r["months_left"] / 12, 1),
                "status": b["status"],
                "invested_in_it_lakh": lakh(r["allocated_value"]),
                "future_target_lakh": lakh(b["future_target"]),
                "projected_lakh": lakh(b["projected_corpus"]),
                "gap_lakh": lakh(b["wealth_gap"]),
                "extra_monthly_needed_lakh": lakh(b["extra_monthly"]),
                "monthly_sip_lakh": lakh(r["monthly_sip"]),
            }
        )
    sip = SipService(db, family_id).list_schedules()["totals"]

    member_rows = [
        {"alias": by_name_alias.get(m["name"], "Member ?"), "share_pct": pct(m["share_pct"]),
         "fixed_deposit_pct_of_theirs": pct(Decimal(m["fixed_deposits"]) / Decimal(m["total"]) * 100) if Decimal(m["total"]) else None}
        for m in ov["by_member"]
    ]  # fmt: skip
    payload = {
        "note": NOTE, "as_of": ov["as_of"], "years_investing": years,
        "total_lakh": lakh(total), "mutual_funds_pct": pct(ov["total"]["mutual_funds_pct"]),
        "fixed_deposits_pct": pct(ov["total"]["fixed_deposits_pct"]), "gain_pct_on_invested": pct(ov["total"]["gain_pct"]),
        "mutual_fund_xirr_pct": xirr,
        "allocation_pct": {a["name"]: pct(a["share_pct"]) for a in ov["allocation"]},
        "mutual_funds": {
            "funds_held": ov["mutual_funds"]["holdings"], "largest_fund_pct": pct(conc.get("top1_pct")),
            "top5_funds_pct": pct(conc.get("top5_pct")), "effective_number_of_funds": conc.get("effective_funds"),
            "fund_house_flags": len([f for f in conc.get("flags", []) if "limit" in f]), "categories": categories,
        },
        "fixed_deposits": {
            "count": fd["count"], "interest_so_far_lakh": lakh(fd["interest_so_far"]),
            "maturing_in_90_days": fd["maturing_90_days"], "matured_not_closed": fd["matured_not_closed"],
        },
        "members": member_rows, "goals": goal_rows,
        "sips": {"active": sip["active"], "monthly_total_lakh": lakh(sip["monthly_outflow"]),
                 "with_missed_instalment": sip["with_missed"], "may_have_stopped": sip["may_have_stopped"]},
        "assumptions": "Goal projections use the family's own scenario assumptions (an estimate, not a prediction).",
    }  # fmt: skip

    names = {m.display_name for m in members.values()} | {g.name for g in goals.values()}
    names |= {fam.name} if fam else set()
    # a first name or surname alone identifies a person just as well as the full name
    names |= {t for m in members.values() for t in re.split(r"\W+", m.display_name) if len(t) >= 3}
    # banks and fund-house names are public, but a bank + a small FD could point at a household: not sent at all
    allowed = {"Member ?", "Goal ?", *members, *goals, *(c["category"] for c in categories), *ov_vocab(ov), *{g["category"] for g in goal_rows}, *{g["status"] for g in goal_rows}}  # fmt: skip
    aliases = {a: {"type": "member", "id": str(m.id)} for a, m in members.items()}
    aliases |= {a: {"type": "goal", "id": str(g.id)} for a, g in goals.items()}
    return {"payload": payload, "aliases": aliases, "names": names, "allowed": allowed}


def ov_vocab(ov: dict) -> set[str]:
    return {a["name"] for a in ov["allocation"]} | {NOTE, ov["as_of"], date.today().isoformat(), "Goal projections use the family's own scenario assumptions (an estimate, not a prediction)."}  # fmt: skip
