"""Market valuation of holdings from NAV history. All money is Decimal; API output is strings.

Cost basis in Phase 4 is the *statement-reported* Invested Value (MF Central's own cost for the
units still held). FIFO lots from our own ledger replace it in Phase 5; until then a holding whose
ledger units no longer equal the statement units is flagged `cost_basis_stale` instead of guessed."""

from bisect import bisect_right
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.foundation import FamilyMember
from app.models.ledger import (
    Amc,
    CasReportedHolding,
    Folio,
    Holding,
    ImportBatch,
    MutualFundScheme,
    Platform,
    Transaction,
)
from app.models.market import NavHistory
from app.services.nav_service import STALE_AFTER_DAYS

Q2 = Decimal("0.01")
ZERO = Decimal(0)


def _s(v: Decimal | None) -> str | None:
    return None if v is None else str(v.quantize(Q2))


def _pct(num: Decimal, den: Decimal) -> str | None:
    return None if not den else str((num / den * 100).quantize(Q2))


def _latest_navs(db: Session, scheme_ids: list) -> dict:
    """scheme_id -> (nav, nav_date, source). nav_history first, scheme master latest as fallback."""
    out: dict = {}
    if not scheme_ids:
        return out
    for sid, nav, d in db.execute(
        select(NavHistory.scheme_id, NavHistory.nav, NavHistory.nav_date)
        .where(NavHistory.scheme_id.in_(scheme_ids), NavHistory.is_current)
        .distinct(NavHistory.scheme_id)
        .order_by(NavHistory.scheme_id, NavHistory.nav_date.desc())
    ):
        out[sid] = (nav, d, "AMFI_HISTORY")
    for sid, nav, d in db.execute(
        select(
            MutualFundScheme.id, MutualFundScheme.latest_nav, MutualFundScheme.latest_nav_date
        ).where(MutualFundScheme.id.in_(scheme_ids))
    ):
        if nav is not None and d is not None and (sid not in out or d > out[sid][1]):
            out[sid] = (nav, d, "AMFI_LATEST")
    return out


def _statement(db: Session, holding_ids: list) -> dict:
    """holding_id -> latest confirmed statement line (units, invested, value, as_of)."""
    if not holding_ids:
        return {}
    rows = db.execute(
        select(CasReportedHolding.holding_id, CasReportedHolding.units, CasReportedHolding.invested_value,
               CasReportedHolding.current_value, CasReportedHolding.as_of_date)
        .join(ImportBatch, ImportBatch.id == CasReportedHolding.batch_id)
        .where(CasReportedHolding.holding_id.in_(holding_ids), ImportBatch.status == "CONFIRMED")
        .distinct(CasReportedHolding.holding_id)
        .order_by(CasReportedHolding.holding_id, CasReportedHolding.as_of_date.desc().nullslast(), ImportBatch.confirmed_at.desc())
    ).all()  # fmt: skip
    return {h: {"units": u, "invested": i, "value": v, "as_of": d} for h, u, i, v, d in rows}


def holdings_valuation(
    db: Session,
    family_id,
    include_exited: bool = False,
    member_id: str | None = None,
    members: frozenset | None = None,
) -> list[dict]:
    q = (
        select(Holding, MutualFundScheme, Folio, FamilyMember, Amc, Platform)
        .join(MutualFundScheme, MutualFundScheme.id == Holding.scheme_id)
        .join(Folio, Folio.id == Holding.folio_id)
        .join(FamilyMember, FamilyMember.id == Holding.member_id)
        .join(Amc, Amc.id == MutualFundScheme.amc_id)
        .outerjoin(Platform, Platform.id == Holding.platform_id)
        .where(Holding.family_id == family_id)
        .order_by(FamilyMember.display_name, MutualFundScheme.display_name)
    )  # fmt: skip
    if not include_exited:
        q = q.where(Holding.units > 0)
    if member_id:
        q = q.where(Holding.member_id == member_id)
    if members is not None:  # a member-limited caller sees only their members, enforced here in SQL
        q = q.where(Holding.member_id.in_(members))
    rows = db.execute(q).all()
    navs = _latest_navs(db, list({s.id for _, s, *_ in rows}))
    stmt = _statement(db, [h.id for h, *_ in rows])
    today = date.today()
    out = []
    for h, s, f, m, a, p in rows:
        nav = navs.get(s.id)
        st = stmt.get(h.id)
        value = (h.units * nav[0]).quantize(Q2) if nav else None
        invested = st["invested"] if st else None
        stale_cost = bool(st) and st["units"] != h.units
        gain = (
            value - invested
            if (value is not None and invested is not None and not stale_cost and h.units > 0)
            else None
        )
        # sanity check against the statement's own value, on the statement date, when we have that NAV
        out.append({
            "id": str(h.id), "member": m.display_name, "member_id": str(m.id),
            "pan_masked": f"XXXXXX{m.pan_last4}" if m.pan_last4 else None,
            "scheme": s.display_name, "amc": a.name, "isin": s.isin_growth, "amfi_code": s.amfi_code,
            "asset_class": s.asset_class, "category": s.amfi_category,
            "folio_masked": f"XXXXXXX{f.folio_last4}", "units": str(h.units), "status": h.status,
            "platform": p.name if p else None, "platform_id": str(p.id) if p else None, "platform_source": h.platform_source,
            "nav": str(nav[0]) if nav else None, "nav_date": nav[1].isoformat() if nav else None,
            "nav_stale": bool(nav) and (today - nav[1]).days > STALE_AFTER_DAYS and h.units > 0,
            "market_value": _s(value),
            "invested": _s(invested) if h.units > 0 else None,
            "gain": _s(gain), "gain_pct": _pct(gain, invested) if gain is not None and invested else None,
            "cost_basis_stale": stale_cost,
            "statement_date": st["as_of"].isoformat() if st and st["as_of"] else None,
            "_value": value, "_invested": invested if (invested is not None and not stale_cost and h.units > 0) else None,
        })  # fmt: skip
    return out


def _group(items: list[dict], key: str) -> list[dict]:
    agg: dict = defaultdict(lambda: {"value": ZERO, "invested": ZERO, "count": 0})
    for it in items:
        if it["_value"] is None:
            continue
        g = agg[it[key]]
        g["value"] += it["_value"]
        g["invested"] += it["_invested"] or ZERO
        g["count"] += 1
    total = sum((g["value"] for g in agg.values()), ZERO)
    return sorted(
        ({"name": k, "value": _s(g["value"]), "share_pct": _pct(g["value"], total), "count": g["count"]} for k, g in agg.items()),
        key=lambda x: Decimal(x["value"]), reverse=True,
    )  # fmt: skip


def summary(db: Session, family_id, members: frozenset | None = None) -> dict:
    items = holdings_valuation(db, family_id, members=members)
    priced = [i for i in items if i["_value"] is not None]
    value = sum((i["_value"] for i in priced), ZERO)
    with_cost = [i for i in priced if i["_invested"] is not None]
    cost = sum((i["_invested"] for i in with_cost), ZERO)
    value_wc = sum((i["_value"] for i in with_cost), ZERO)
    gain = value_wc - cost
    per_member: dict = defaultdict(lambda: {"value": ZERO, "invested": ZERO, "holdings": 0})
    for i in priced:
        g = per_member[i["member"]]
        g["value"] += i["_value"]
        g["invested"] += i["_invested"] or ZERO
        g["holdings"] += 1
    nav_dates = [date.fromisoformat(i["nav_date"]) for i in priced]
    return {
        "as_of": max(nav_dates).isoformat() if nav_dates else None,
        "oldest_nav_date": min(nav_dates).isoformat() if nav_dates else None,
        "holdings_open": len(items), "holdings_priced": len(priced),
        "missing_nav": [i["scheme"] for i in items if i["_value"] is None],
        "stale_nav": [i["scheme"] for i in items if i["nav_stale"]],
        "market_value": _s(value), "invested": _s(cost), "gain": _s(gain), "gain_pct": _pct(gain, cost),
        "cost_basis_note": "Invested = cost of units held, as reported by MF Central on your statement. FIFO cost from the ledger arrives in Phase 5.",
        "excluded_from_gain": [i["scheme"] for i in priced if i["_invested"] is None],
        "by_asset_class": _group(priced, "asset_class"),
        "by_amc": _group(priced, "amc"),
        "by_member": sorted(
            ({"name": k, "value": _s(g["value"]), "invested": _s(g["invested"]), "gain": _s(g["value"] - g["invested"]),
              "gain_pct": _pct(g["value"] - g["invested"], g["invested"]), "holdings": g["holdings"],
              "share_pct": _pct(g["value"], value)} for k, g in per_member.items()),
            key=lambda x: Decimal(x["value"]), reverse=True),
        "top_holdings": [
            {"scheme": i["scheme"], "member": i["member"], "value": i["market_value"], "share_pct": _pct(i["_value"], value), "gain_pct": i["gain_pct"]}
            for i in sorted(priced, key=lambda x: x["_value"], reverse=True)[:5]
        ],
    }  # fmt: skip


def value_history(
    db: Session,
    family_id,
    step_days: int = 7,
    holding_ids: list | None = None,
    members: frozenset | None = None,
) -> dict:
    """Portfolio value vs net money invested, every `step_days`. A date is plotted only when every
    holding open on that date has a NAV on or before it (no silent gaps filled with zero)."""
    q = (
        select(Transaction.holding_id, Transaction.txn_date, Transaction.units, Transaction.net_cash_flow, Transaction.is_cash_flow, Holding.scheme_id)
        .join(Holding, Holding.id == Transaction.holding_id)
        .where(Transaction.family_id == family_id, Transaction.status == "ACTIVE")
        .order_by(Transaction.txn_date)
    )  # fmt: skip
    if holding_ids is not None:
        q = q.where(Transaction.holding_id.in_(holding_ids))
    if members is not None:
        q = q.where(Transaction.member_id.in_(members))
    txns = db.execute(q).all()
    if not txns:
        return {"points": [], "skipped": 0}
    scheme_ids = list({t[5] for t in txns})
    nav_rows = defaultdict(list)
    for sid, d, v in db.execute(
        select(NavHistory.scheme_id, NavHistory.nav_date, NavHistory.nav)
        .where(NavHistory.scheme_id.in_(scheme_ids), NavHistory.is_current)
        .order_by(NavHistory.scheme_id, NavHistory.nav_date)
    ):
        nav_rows[sid].append((d, v))
    nav_dates = {sid: [d for d, _ in rows] for sid, rows in nav_rows.items()}

    by_holding: dict = defaultdict(list)
    for hid, d, u, _cf, _is, sid in txns:
        by_holding[(hid, sid)].append((d, u))
    cum_units = {}
    for key, rows in by_holding.items():
        run, dates, units = ZERO, [], []
        for d, u in rows:
            run += u
            dates.append(d)
            units.append(run)
        cum_units[key] = (dates, units)
    cf = [(d, -c) for _h, d, _u, c, is_cf, _s_ in txns if is_cf]
    cf_dates = [d for d, _ in cf]
    cf_cum, run = [], ZERO
    for _, c in cf:
        run += c
        cf_cum.append(run)

    start, today = txns[0][1], date.today()
    days = [start + timedelta(days=i) for i in range(0, (today - start).days + 1, step_days)]
    if days[-1] != today:
        days.append(today)
    points, skipped = [], 0
    for day in days:
        total, ok = ZERO, True
        for (_hid, sid), (dates, units) in cum_units.items():
            i = bisect_right(dates, day) - 1
            u = units[i] if i >= 0 else ZERO
            if u <= 0:
                continue
            nd = nav_dates.get(sid)
            j = bisect_right(nd, day) - 1 if nd else -1
            if j < 0:
                ok = False
                break
            total += u * nav_rows[sid][j][1]
        if not ok:
            skipped += 1
            continue
        k = bisect_right(cf_dates, day) - 1
        points.append(
            {
                "date": day.isoformat(),
                "value": _s(total),
                "invested": _s(cf_cum[k] if k >= 0 else ZERO),
            }
        )
    return {"points": points, "skipped": skipped}
