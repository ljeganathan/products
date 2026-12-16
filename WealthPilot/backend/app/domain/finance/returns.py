"""XIRR, CAGR, FD comparison. Pure functions over Decimal/date (docs/phase1/06 §3, §4, §7A).
Day count is Actual/365, same as spreadsheet XIRR. Solving uses float64 bisection; the root is
re-checked in Decimal and rejected if it does not zero the NPV."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext

Flow = tuple[date, Decimal]
_PREC = 50


@dataclass(frozen=True)
class XirrResult:
    rate: Decimal | None
    reason: str | None = None  # why rate is None


def _npv_float(flows: list[Flow], r: float, d0: date) -> float:
    return sum(float(a) / (1.0 + r) ** ((d - d0).days / 365.0) for d, a in flows)


def npv_decimal(flows: list[Flow], r: Decimal, d0: date) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = _PREC
        base = Decimal(1) + r
        return sum(
            (a / base ** (Decimal((d - d0).days) / Decimal(365)) for d, a in flows), Decimal(0)
        )


def xirr(flows: list[Flow]) -> XirrResult:
    """Effective annual rate of dated flows (investor sign: outflow negative). Same-date flows are
    summed. A trailing explicit 0 terminal after only outflows is a total loss (-100%)."""
    merged: dict[date, Decimal] = {}
    for d, a in flows:
        merged[d] = merged.get(d, Decimal(0)) + a
    items = sorted(merged.items())
    if len(items) < 2:
        return XirrResult(None, "NO_SIGN_CHANGE")
    pos = any(a > 0 for _, a in items)
    neg = any(a < 0 for _, a in items)
    if not pos:
        if neg and items[-1][1] == 0:
            return XirrResult(Decimal(-1))
        return XirrResult(None, "NO_SIGN_CHANGE")
    if not neg:
        return XirrResult(None, "NO_SIGN_CHANGE")
    d0 = items[0][0]
    lo, hi = -0.9999, 100.0
    flo, fhi = _npv_float(items, lo, d0), _npv_float(items, hi, d0)
    if flo * fhi > 0:
        return XirrResult(None, "NO_SIGN_CHANGE")
    for _ in range(300):
        mid = (lo + hi) / 2
        fm = _npv_float(items, mid, d0)
        if fm == 0:
            lo = hi = mid
            break
        if flo * fm < 0:
            hi = mid
        else:
            lo, flo = mid, fm
    root = Decimal(repr((lo + hi) / 2))
    scale = max(abs(a) for _, a in items)
    # the root must zero the NPV; tolerance scales with the largest flow (rate precision ~1e-12)
    if abs(npv_decimal(items, root, d0)) > Decimal("0.01") + scale * Decimal("1e-9"):
        return XirrResult(None, "NO_CONVERGENCE")
    return XirrResult(root)


def cagr(start: Decimal, end: Decimal, days: int) -> Decimal | None:
    """(End/Start)^(365/days) - 1 for a single start and end value (no interim flows)."""
    if start <= 0 or end < 0 or days <= 0:
        return None
    with localcontext() as ctx:
        ctx.prec = _PREC
        return (end / start) ** (Decimal(365) / Decimal(days)) - 1


def effective_rate(nominal: Decimal, periods_per_year: int) -> Decimal:
    """FD nominal annual rate compounded m times a year -> effective annual rate."""
    with localcontext() as ctx:
        ctx.prec = _PREC
        return (Decimal(1) + nominal / periods_per_year) ** periods_per_year - 1


COMPOUNDING = {"monthly": 12, "quarterly": 4, "half_yearly": 2, "annual": 1}


def fd_value(flows: list[Flow], as_of: date, r_eff: Decimal) -> Decimal:
    """Value at `as_of` of a hypothetical FD fed by the same dated flows: investor-sign flows
    (outflow negative = deposit). deposits grow, withdrawals are taken out and (negatively) grow."""
    with localcontext() as ctx:
        ctx.prec = _PREC
        base = Decimal(1) + r_eff
        total = Decimal(0)
        for d, a in flows:
            if d > as_of:
                continue
            total += -a * base ** (Decimal((as_of - d).days) / Decimal(365))
        return total
