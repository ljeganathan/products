"""Returns analytics over any scope of the ledger (docs/phase1/06 §2-§5, §7A).
Cash-flow signs follow the investor's perspective; paired switch legs are internal to the family
but become external flows when their partner leg is outside the chosen scope (e.g. platform)."""

from bisect import bisect_right
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ServiceError
from app.domain.finance import ENGINE_VERSION
from app.domain.finance.lots import build_lots, concentration, financial_year, quant
from app.domain.finance.returns import COMPOUNDING, Flow, cagr, effective_rate, fd_value, xirr
from app.models.foundation import FamilyMember
from app.models.ledger import (
    CasReportedHolding,
    Holding,
    ImportBatch,
    MutualFundScheme,
    Transaction,
    TransactionLink,
)
from app.models.market import NavHistory
from app.services import valuation

ZERO = Decimal(0)
SWITCH_TYPES = {"SWITCH_IN", "SWITCH_OUT", "STP_IN", "STP_OUT"}
# Statements include stamp duty (0.005%) that transaction rows omit, so a tiny gap is expected.
COST_TOLERANCE = Decimal("0.0002")
SCHEME_LIMIT = Decimal("0.25")  # concentration flags (06 §5)
AMC_LIMIT = Decimal("0.40")
PERIODS = [("1M", 30), ("3M", 91), ("6M", 182), ("1Y", 365), ("3Y", 1096), ("5Y", 1826)]


def _s(v: Decimal | None, q: str = "0.01") -> str | None:
    return None if v is None else str(v.quantize(Decimal(q)))


def _pct(v: Decimal | None) -> str | None:
    return None if v is None else str((v * 100).quantize(Decimal("0.01")))


# ----------------------------------------------------------------------------- scope
def scope_holdings(
    db: Session, family_id, scope: str, ident: str | None, members: frozenset | None = None
) -> list[Holding]:
    q = select(Holding).where(Holding.family_id == family_id)
    if members is not None:
        q = q.where(Holding.member_id.in_(members))
    if scope == "family":
        pass
    elif scope in ("member", "holding", "scheme", "platform") and ident:
        col = {
            "member": Holding.member_id,
            "holding": Holding.id,
            "scheme": Holding.scheme_id,
            "platform": Holding.platform_id,
        }[scope]
        q = q.where(col == ident)
    else:
        raise ServiceError(
            "BAD_SCOPE", "scope must be family, or member/holding/scheme/platform with an id", 422
        )
    rows = list(db.execute(q).scalars())
    if not rows:
        raise ServiceError("EMPTY_SCOPE", "Nothing found for that scope.", 404)
    return rows


class Ledger:
    """Loaded once per request for a set of holdings."""

    def __init__(self, db: Session, holdings: list[Holding]):
        self.holdings = holdings
        ids = [h.id for h in holdings]
        self.txns = db.execute(
            select(Transaction.id, Transaction.holding_id, Transaction.txn_date, Transaction.txn_type, Transaction.units,
                   Transaction.gross_amount, Transaction.net_cash_flow, Transaction.is_cash_flow)
            .where(Transaction.holding_id.in_(ids), Transaction.status == "ACTIVE").order_by(Transaction.txn_date)
        ).all()  # fmt: skip
        in_scope = {t.id for t in self.txns}
        self.paired_inside: set = set()
        if in_scope:
            for o, i in db.execute(select(TransactionLink.out_txn_id, TransactionLink.in_txn_id).where(
                    TransactionLink.out_txn_id.in_(in_scope) | TransactionLink.in_txn_id.in_(in_scope))):  # fmt: skip
                if o in in_scope and i in in_scope:
                    self.paired_inside |= {o, i}
        self.scheme_of = {h.id: h.scheme_id for h in holdings}

    def flows(self, as_of: date, level: str, holding_id=None) -> tuple[list[Flow], dict]:
        """level 'portfolio': internal switches excluded. level 'scheme': switch legs are real flows."""
        out: list[Flow] = []
        warn = {"external_switch_legs": 0}
        for t in self.txns:
            if t.txn_date > as_of or (holding_id is not None and t.holding_id != holding_id):
                continue
            if t.is_cash_flow:
                out.append((t.txn_date, t.net_cash_flow))
            elif t.txn_type in SWITCH_TYPES and (
                level == "scheme" or t.id not in self.paired_inside
            ):
                out.append((t.txn_date, -t.gross_amount))
                if level == "portfolio":
                    warn["external_switch_legs"] += 1
        return out, warn

    def units_at(self, as_of: date) -> dict:
        u: dict = defaultdict(lambda: ZERO)
        for t in self.txns:
            if t.txn_date <= as_of:
                u[t.holding_id] += t.units
        return u


def _nav_series(db: Session, scheme_ids: list) -> dict:
    rows = defaultdict(list)
    for sid, d, v in db.execute(
        select(NavHistory.scheme_id, NavHistory.nav_date, NavHistory.nav)
        .where(NavHistory.scheme_id.in_(scheme_ids), NavHistory.is_current)
        .order_by(NavHistory.scheme_id, NavHistory.nav_date)
    ):
        rows[sid].append((d, v))
    return rows


def _nav_on(series: list, day: date):
    if not series:
        return None
    i = bisect_right([d for d, _ in series], day) - 1
    return series[i] if i >= 0 else None


def default_as_of(db: Session, holdings: list[Holding]) -> date:
    navs = valuation._latest_navs(db, list({h.scheme_id for h in holdings}))
    dates = [navs[h.scheme_id][1] for h in holdings if h.units > 0 and h.scheme_id in navs]
    return max(dates) if dates else date.today()


def terminal_value(db: Session, led: Ledger, as_of: date) -> tuple[Decimal, list[str]]:
    units = led.units_at(as_of)
    series = _nav_series(db, list({led.scheme_of[h] for h, u in units.items() if u > 0}))
    total, missing = ZERO, []
    for hid, u in units.items():
        if u <= 0:
            continue
        n = _nav_on(series.get(led.scheme_of[hid], []), as_of)
        if n is None:
            missing.append(str(hid))
        else:
            total += u * n[1]
    return total, missing


# ----------------------------------------------------------------------------- returns summary
def returns_summary(
    db: Session,
    family_id,
    scope: str,
    ident: str | None,
    as_of: date | None = None,
    members: frozenset | None = None,
) -> dict:
    holdings = scope_holdings(db, family_id, scope, ident, members)
    led = Ledger(db, holdings)
    as_of = as_of or default_as_of(db, holdings)
    level = "scheme" if scope in ("holding", "scheme") else "portfolio"
    flows, warn = led.flows(as_of, level)
    value, missing = terminal_value(db, led, as_of)
    invested = sum((-a for _, a in flows if a < 0), ZERO)
    withdrawn = sum((a for _, a in flows if a > 0), ZERO)
    gain = value + withdrawn - invested
    first = min((d for d, a in flows if a < 0), default=None)
    days = (as_of - first).days if first else 0
    months = Decimal(days) / Decimal(365) * 12
    x = xirr(flows + [(as_of, value)]) if flows and not missing else None
    realised, remaining_cost = ZERO, ZERO
    by_h = defaultdict(list)
    for t in led.txns:
        if t.txn_date <= as_of:
            by_h[t.holding_id].append((t.txn_date, t.txn_type, t.units, t.gross_amount))
    for rows in by_h.values():
        b = build_lots(rows)
        realised += sum((r.gain for r in b.realised), ZERO)
        remaining_cost += b.cost
    return {
        "engine": ENGINE_VERSION, "scope": scope, "id": ident, "as_of": as_of.isoformat(),
        "first_investment": first.isoformat() if first else None, "holding_days": days,
        "invested": _s(invested), "withdrawn": _s(withdrawn), "current_value": _s(value),
        "gain": _s(gain), "gain_pct": _pct(gain / invested) if invested else None,
        "realised_gain": _s(realised), "unrealised_gain": _s(value - remaining_cost),
        "xirr_pct": _pct(x.rate) if x and x.rate is not None else None,
        "xirr_reason": ("MISSING_NAV" if missing else x.reason) if (missing or not x or x.rate is None) else None,
        "annualised": days >= 365,
        "avg_gain_per_month": _s(gain / months) if months > 0 else None,
        "avg_gain_per_day": _s(gain / Decimal(days)) if days > 0 else None,
        "warnings": ([f"{warn['external_switch_legs']} switch leg(s) have no partner in this scope and are counted as money in/out"] if warn["external_switch_legs"] else [])
        + ([f"{len(missing)} holding(s) have no NAV on {as_of}"] if missing else [])
        + ([] if days >= 365 or not days else ["Held under a year: the annual rate is not annualised meaningfully; use the absolute gain."]),
    }  # fmt: skip


# ----------------------------------------------------------------------------- FD comparison
def fd_comparison(
    db: Session,
    family_id,
    scope: str,
    ident: str | None,
    fd_rate: Decimal,
    compounding: str,
    as_of: date | None = None,
    members: frozenset | None = None,
) -> dict:
    if compounding not in COMPOUNDING:
        raise ServiceError(
            "BAD_COMPOUNDING", f"compounding must be one of {', '.join(COMPOUNDING)}", 422
        )
    if not (Decimal("0") <= fd_rate <= Decimal("0.5")):
        raise ServiceError("BAD_RATE", "FD rate must be between 0 and 0.5 (0% to 50%)", 422)
    holdings = scope_holdings(db, family_id, scope, ident, members)
    led = Ledger(db, holdings)
    as_of = as_of or default_as_of(db, holdings)
    level = "scheme" if scope in ("holding", "scheme") else "portfolio"
    flows, _ = led.flows(as_of, level)
    value, missing = terminal_value(db, led, as_of)
    r_eff = effective_rate(fd_rate, COMPOUNDING[compounding])
    fdv = fd_value(flows, as_of, r_eff)
    deposits = sum((-a for _, a in flows if a < 0), ZERO)
    withdrawals = sum((a for _, a in flows if a > 0), ZERO)
    net = deposits - withdrawals
    x = xirr(flows + [(as_of, value)]) if flows and not missing else None

    # Comparison series: every 4th weekly point, then the exact as-of day (MF value and FD value
    # at the same dates). Points are thinned by position, not by how many were kept.
    hist = valuation.value_history(db, family_id, 7, [h.id for h in holdings])
    fl = sorted(flows)
    eligible = [p for p in hist["points"] if date.fromisoformat(p["date"]) < as_of]
    series = [
        {
            "date": p["date"],
            "mf_value": p["value"],
            "fd_value": _s(fd_value(fl, date.fromisoformat(p["date"]), r_eff)),
        }
        for i, p in enumerate(eligible)
        if i % 4 == 0
    ]
    series.append({"date": as_of.isoformat(), "mf_value": _s(value), "fd_value": _s(fdv)})
    return {
        "engine": ENGINE_VERSION, "as_of": as_of.isoformat(), "scope": scope, "id": ident,
        "fd_rate_pct": _pct(fd_rate), "compounding": compounding, "fd_effective_rate_pct": str((r_eff * 100).quantize(Decimal("0.0001"))),
        "deposits": _s(deposits), "withdrawals": _s(withdrawals), "net_invested": _s(net),
        "mf_value": _s(value), "mf_gain": _s(value - net), "mf_xirr_pct": _pct(x.rate) if x and x.rate is not None else None,
        "fd_value": _s(fdv), "fd_gain": _s(fdv - net), "excess_over_fd": _s(value - fdv),
        "beat_fd": (value - fdv) > 0, "missing_nav": len(missing),
        "series": series,
        "notes": ["Past performance is not a promise. A fixed deposit's rate is guaranteed; a mutual fund's is not.",
                  "Pre-tax and before exit load on both sides. FD interest tax is not modelled."],
    }  # fmt: skip


# ----------------------------------------------------------------------------- per-holding table
def holdings_table(db: Session, family_id, members: frozenset | None = None) -> list[dict]:
    holdings = scope_holdings(db, family_id, "family", None, members)
    led = Ledger(db, holdings)
    as_of = default_as_of(db, holdings)
    meta = {
        h.id: (s, m)
        for h, s, m in db.execute(
            select(Holding, MutualFundScheme, FamilyMember)
            .join(MutualFundScheme, MutualFundScheme.id == Holding.scheme_id)
            .join(FamilyMember, FamilyMember.id == Holding.member_id)
            .where(Holding.family_id == family_id)
        )
    }
    reported = {
        hid: inv for hid, inv in db.execute(
            select(CasReportedHolding.holding_id, CasReportedHolding.invested_value)
            .join(ImportBatch, ImportBatch.id == CasReportedHolding.batch_id).where(ImportBatch.status == "CONFIRMED")
            .distinct(CasReportedHolding.holding_id)
            .order_by(CasReportedHolding.holding_id, CasReportedHolding.as_of_date.desc().nullslast())
        )
    }  # fmt: skip
    by_h = defaultdict(list)
    for t in led.txns:
        by_h[t.holding_id].append(t)
    series = _nav_series(db, list({h.scheme_id for h in holdings}))
    out = []
    for h in holdings:
        txs = by_h.get(h.id, [])
        if not txs:
            continue
        sub = Ledger.__new__(Ledger)
        sub.holdings, sub.txns, sub.paired_inside, sub.scheme_of = (
            [h],
            txs,
            led.paired_inside,
            led.scheme_of,
        )
        flows, _ = sub.flows(as_of, "scheme")
        n = _nav_on(series.get(h.scheme_id, []), as_of)
        value = h.units * n[1] if n else ZERO
        book = build_lots([(t.txn_date, t.txn_type, t.units, t.gross_amount) for t in txs])
        x = xirr(flows + [(as_of, value)]) if flows and n else None
        rep = reported.get(h.id)
        diff = (book.cost - rep) if (rep is not None and h.units > 0) else None
        s, m = meta[h.id]
        invested = sum((-a for _, a in flows if a < 0), ZERO)
        withdrawn = sum((a for _, a in flows if a > 0), ZERO)
        out.append({
            "holding_id": str(h.id), "scheme": s.display_name, "member": m.display_name, "member_id": str(m.id),
            "platform_id": str(h.platform_id) if h.platform_id else None, "open": h.units > 0,
            "invested": _s(invested), "withdrawn": _s(withdrawn), "value": _s(value),
            "gain": _s(value + withdrawn - invested), "gain_pct": _pct((value + withdrawn - invested) / invested) if invested else None,
            "xirr_pct": _pct(x.rate) if x and x.rate is not None else None, "xirr_reason": None if x and x.rate is not None else (x.reason if x else "MISSING_NAV"),
            "fifo_cost": _s(book.cost) if h.units > 0 else None, "reported_cost": _s(rep) if h.units > 0 and rep is not None else None,
            "cost_diff": _s(diff), "cost_flag": diff is not None and abs(diff) > max(Decimal(1), (rep or ZERO) * COST_TOLERANCE), "lot_errors": book.errors,
            "realised_gain": _s(sum((r.gain for r in book.realised), ZERO)),
            "first_date": min(t.txn_date for t in txs).isoformat(),
        })  # fmt: skip
    return sorted(out, key=lambda r: (not r["open"], -Decimal(r["value"])))


# ----------------------------------------------------------------------------- trailing returns
def trailing_returns(db: Session, family_id, members: frozenset | None = None) -> list[dict]:
    holdings = scope_holdings(db, family_id, "family", None, members)
    as_of = default_as_of(db, holdings)
    schemes = {
        s.id: s
        for s in db.execute(
            select(MutualFundScheme).where(MutualFundScheme.id.in_({h.scheme_id for h in holdings}))
        ).scalars()
    }
    series = _nav_series(db, list(schemes))
    open_ids = {h.scheme_id for h in holdings if h.units > 0}
    out = []
    for sid in open_ids:
        ser = series.get(sid, [])
        end = _nav_on(ser, as_of)
        row = {
            "scheme": schemes[sid].display_name,
            "option": schemes[sid].option,
            "nav_date": end[0].isoformat() if end else None,
            "periods": {},
        }
        for label, days in PERIODS:
            target = as_of - timedelta(days=days)
            start = _nav_on(ser, target)
            # need a real NAV close to the target date, else the history does not reach back that far
            if not end or not start or (target - start[0]).days > 7:
                row["periods"][label] = {"pct": None, "reason": "INSUFFICIENT_HISTORY"}
                continue
            if days <= 365:
                val = end[1] / start[1] - 1
            else:
                val = cagr(start[1], end[1], (end[0] - start[0]).days)
            row["periods"][label] = {"pct": _pct(val), "annualised": days > 365}
        out.append(row)
    return sorted(out, key=lambda r: r["scheme"])


# ----------------------------------------------------------------------------- concentration / realised
def concentration_report(db: Session, family_id, members: frozenset | None = None) -> dict:
    items = valuation.holdings_valuation(db, family_id, members=members)
    total = sum((i["_value"] for i in items if i["_value"] is not None), ZERO)
    if not total:
        return {"hhi": None, "schemes": [], "amcs": [], "flags": []}
    by_scheme: dict = defaultdict(lambda: ZERO)
    by_amc: dict = defaultdict(lambda: ZERO)
    for i in items:
        if i["_value"] is not None:
            by_scheme[i["scheme"]] += i["_value"]
            by_amc[i["amc"]] += i["_value"]
    c = concentration([v / total for v in by_scheme.values()])
    flags = [
        f"{k} is {_pct(v / total)}% of the portfolio (limit {_pct(SCHEME_LIMIT)}%)"
        for k, v in by_scheme.items()
        if v / total > SCHEME_LIMIT
    ]
    flags += [
        f"{k} is {_pct(v / total)}% of the portfolio (limit {_pct(AMC_LIMIT)}%)"
        for k, v in by_amc.items()
        if v / total > AMC_LIMIT
    ]

    def rank(d: dict) -> list[dict]:
        return [
            {"name": k, "share_pct": _pct(v / total), "value": _s(v)}
            for k, v in sorted(d.items(), key=lambda kv: -kv[1])
        ]

    return {
        "hhi": str(c["hhi"].quantize(Decimal("0.0001"))), "top1_pct": _pct(c["top1"]), "top5_pct": _pct(c["top5"]),
        "effective_funds": str((1 / c["hhi"]).quantize(Decimal("0.1"))), "schemes": rank(by_scheme), "amcs": rank(by_amc), "flags": flags,
    }  # fmt: skip


def realised_report(db: Session, family_id, members: frozenset | None = None) -> dict:
    holdings = scope_holdings(db, family_id, "family", None, members)
    led = Ledger(db, holdings)
    name = {
        s.id: s.display_name
        for s in db.execute(
            select(MutualFundScheme).where(MutualFundScheme.id.in_({h.scheme_id for h in holdings}))
        ).scalars()
    }
    by_h = defaultdict(list)
    for t in led.txns:
        by_h[t.holding_id].append((t.txn_date, t.txn_type, t.units, t.gross_amount))
    fy: dict = defaultdict(lambda: {"proceeds": ZERO, "cost": ZERO})
    rows = []
    for h in holdings:
        for r in build_lots(by_h.get(h.id, [])).realised:
            g = fy[financial_year(r.date)]
            g["proceeds"] += r.proceeds
            g["cost"] += r.cost
            rows.append(
                {
                    "date": r.date.isoformat(),
                    "scheme": name[h.scheme_id],
                    "units": str(r.units.quantize(Decimal("0.001"))),
                    "proceeds": _s(quant(r.proceeds)),
                    "cost": _s(quant(r.cost)),
                    "gain": _s(quant(r.gain)),
                }
            )
    return {
        "by_fy": [{"fy": k, "proceeds": _s(v["proceeds"]), "cost": _s(v["cost"]), "gain": _s(v["proceeds"] - v["cost"])} for k, v in sorted(fy.items())],
        "rows": sorted(rows, key=lambda r: r["date"], reverse=True),
        "note": "Informational. Gain before tax; switches are treated as a sale and a fresh purchase. Tax rules are not applied.",
    }  # fmt: skip
