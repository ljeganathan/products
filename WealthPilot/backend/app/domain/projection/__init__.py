"""Goal projection, SIP and lump-sum maths, FD maturity. Pure Decimal functions (docs/phase1/06 §6).
Conventions: monthly rate i = (1+R)^(1/12) - 1; SIPs are paid at the end of each month; the inflated
target uses (1+pi)^(n/12); n counts whole months. Everything here is an estimate, not a promise."""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext

PROJECTION_VERSION = "proj-1.0"
_PREC = 50
ZERO, ONE = Decimal(0), Decimal(1)
CENT = Decimal("0.01")

COMPOUNDING = {"monthly": 12, "quarterly": 4, "half_yearly": 2, "annual": 1}


def money(v: Decimal) -> Decimal:
    return v.quantize(CENT, rounding=ROUND_HALF_UP)


def months_between(start: date, end: date) -> int:
    """Whole months from start to end (never negative); a part month does not count."""
    n = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day:
        n -= 1
    return max(0, n)


def monthly_rate(annual: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = _PREC
        return (ONE + annual) ** (ONE / 12) - ONE


def future_target(today_amount: Decimal, inflation: Decimal, months: int, inflate: bool) -> Decimal:
    if not inflate:
        return today_amount
    with localcontext() as ctx:
        ctx.prec = _PREC
        return today_amount * (ONE + inflation) ** (Decimal(months) / 12)


def fv_lump(principal: Decimal, annual: Decimal, months: int) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = _PREC
        return principal * (ONE + monthly_rate(annual)) ** months


def fv_sip(monthly: Decimal, annual: Decimal, months: int, step_up: Decimal = ZERO) -> Decimal:
    """Value after `months` of an end-of-month SIP, optionally stepped up by `step_up` every 12 months."""
    if months <= 0 or monthly == 0:
        return ZERO
    with localcontext() as ctx:
        ctx.prec = _PREC
        grow = ONE + monthly_rate(annual)
        if step_up == 0:
            if grow == ONE:
                return monthly * months
            return monthly * (grow**months - ONE) / (grow - ONE)
        corpus, pay = ZERO, monthly
        for m in range(1, months + 1):
            corpus = corpus * grow + pay
            if m % 12 == 0:
                pay *= ONE + step_up
        return corpus


def sip_paid(monthly: Decimal, months: int, step_up: Decimal = ZERO) -> Decimal:
    total, pay = ZERO, monthly
    for m in range(1, months + 1):
        total += pay
        if m % 12 == 0:
            pay *= ONE + step_up
    return total


def required_sip(
    target: Decimal, current_fv: Decimal, annual: Decimal, months: int, step_up: Decimal = ZERO
) -> Decimal:
    """First-month SIP that closes the whole gap `target - current_fv` (0 if already covered).
    FV is linear in the instalment, so it is the gap divided by the value of a 1-rupee SIP."""
    gap = target - current_fv
    if gap <= 0:
        return ZERO
    if months <= 0:
        return gap  # nothing left to compound: the gap is a lump sum needed now
    unit = fv_sip(ONE, annual, months, step_up)
    return gap / unit


@dataclass(frozen=True)
class GoalProjection:
    months: int
    future_target: Decimal
    projected_corpus: Decimal  # FV of what is held + FV of the planned SIP
    fv_current: Decimal
    fv_sip: Decimal
    wealth_gap: Decimal
    surplus: Decimal
    required_sip: Decimal  # from scratch, for the whole gap after the current corpus
    extra_monthly: Decimal
    progress_today_pct: Decimal
    progress_projected_pct: Decimal
    status: str  # ON_TRACK / NEEDS_ATTENTION / OFF_TRACK


def project_goal(
    *,
    allocated: Decimal,
    fixed_fv: Decimal = ZERO,
    target_today: Decimal,
    months: int,
    annual_return: Decimal,
    inflation: Decimal,
    inflate: bool,
    monthly_sip: Decimal = ZERO,
    step_up: Decimal = ZERO,
) -> GoalProjection:
    """`allocated` grows at the scenario return; `fixed_fv` (FDs at their own rate) is already a future value."""
    target = future_target(target_today, inflation, months, inflate)
    fvp = fv_lump(allocated, annual_return, months) + fixed_fv
    fvs = fv_sip(monthly_sip, annual_return, months, step_up)
    corpus = fvp + fvs
    shown_corpus = money(fvp) + money(fvs)  # parts and total on screen always add up
    gap = max(ZERO, money(target) - shown_corpus)
    s_req = required_sip(target, fvp, annual_return, months, step_up)
    ratio = corpus / target * 100 if target else ZERO
    status = "ON_TRACK" if corpus >= target else "NEEDS_ATTENTION" if ratio >= 80 else "OFF_TRACK"
    return GoalProjection(
        months=months,
        future_target=money(target),
        projected_corpus=shown_corpus,
        fv_current=money(fvp),
        fv_sip=money(fvs),
        wealth_gap=money(gap),
        surplus=max(ZERO, shown_corpus - money(target)),
        required_sip=money(s_req),
        extra_monthly=money(max(ZERO, s_req - monthly_sip)),
        progress_today_pct=money(allocated / target_today * 100) if target_today else ZERO,
        progress_projected_pct=money(ratio),
        status=status,
    )


# ---------------------------------------------------------------- fixed deposits
def effective_annual(nominal: Decimal, compounding: str) -> Decimal:
    m = COMPOUNDING[compounding]
    with localcontext() as ctx:
        ctx.prec = _PREC
        return (ONE + nominal / m) ** m - ONE


def implied_effective(
    principal: Decimal, maturity_amount: Decimal, start: date, end: date
) -> Decimal | None:
    """Effective annual rate that turns `principal` into the bank's stated maturity amount."""
    days = (end - start).days
    if principal <= 0 or maturity_amount <= 0 or days <= 0:
        return None
    with localcontext() as ctx:
        ctx.prec = _PREC
        return (maturity_amount / principal) ** (Decimal(365) / days) - ONE


def fd_value_on(
    principal: Decimal, r_eff: Decimal, start: date, maturity: date, as_of: date
) -> Decimal:
    """Accrued value on `as_of`: grows at the effective rate from the start date and stops at maturity."""
    if as_of <= start:
        return principal
    days = (min(as_of, maturity) - start).days
    with localcontext() as ctx:
        ctx.prec = _PREC
        return principal * (ONE + r_eff) ** (Decimal(days) / 365)


def fd_future_value(value_now: Decimal, r_eff: Decimal, months: int) -> Decimal:
    """What an FD worth `value_now` is worth `months` later if renewed at the same rate."""
    with localcontext() as ctx:
        ctx.prec = _PREC
        return value_now * (ONE + r_eff) ** (Decimal(months) / 12)


# ---------------------------------------------------------------- calculator
def yearly_path(
    kind: str, amount: Decimal, annual: Decimal, years: int, step_up: Decimal = ZERO
) -> list[dict]:
    """Year-end invested vs value, for a chart."""
    out = []
    for y in range(0, years + 1):
        n = y * 12
        if kind == "SIP":
            invested = sip_paid(amount, n, step_up)
            value = fv_sip(amount, annual, n, step_up)
        else:
            invested = amount
            value = fv_lump(amount, annual, n)
        out.append({"year": y, "invested": money(invested), "value": money(value)})
    return out
