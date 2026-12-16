"""SIP schedule inference and tracking from executed instalments. Pure functions over dates and Decimals.
The CAS shows instalments that already happened, never the mandate, so a schedule is an inference the user can edit.
Only monthly SIPs are inferred; weekly or quarterly cadences are left for the user to add by hand."""

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal
from statistics import median, multimode

_PAT = re.compile(r"(\d{1,4})\s*/\s*(\d{1,4})")
MIN_MONTHS = 3
GRACE_DAYS = 7  # an instalment up to a week late is not "missed"
STOPPED_AFTER_DAYS = 75  # no instalment for this long: probably stopped


@dataclass(frozen=True)
class Inferred:
    amount: Decimal
    day_of_month: int
    start_date: date
    last_date: date
    months_seen: int
    instalments_total: int | None
    varying_amount: bool


def parse_instalment(description: str | None) -> tuple[int, int] | None:
    """'Instalment No - 45/361' or 'Sys. Investment (12/60)' -> (45, 361). Only when 0 < n <= total."""
    for n, t in _PAT.findall(description or ""):
        n, t = int(n), int(t)
        if 0 < n <= t <= 1200:
            return n, t
    return None


def rupee_amount(a: Decimal) -> Decimal:
    """Statements show the amount net of stamp duty (0.005 %: 4,999.75 for a 5,000 SIP). Add it back when the
    amount sits just below a whole rupee by that much; any other amount is kept as it is."""
    whole = a.quantize(Decimal(1), rounding=ROUND_CEILING)
    if a > 0 and whole != a and Decimal("0.00003") <= (whole - a) / whole <= Decimal("0.00007"):
        return whole
    return a


def counter(descriptions: list[str | None], total: int | None) -> int | None:
    """Highest instalment number printed on the statement for a SIP of this total length."""
    nums = [p[0] for d in descriptions if (p := parse_instalment(d)) and p[1] == total]
    return max(nums) if nums else None


def month_key(d: date) -> tuple[int, int]:
    return d.year, d.month


def _add_months(y: int, m: int, k: int) -> tuple[int, int]:
    i = y * 12 + (m - 1) + k
    return i // 12, i % 12 + 1


def due_date(year: int, month: int, day: int) -> date:
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def next_due(day: int, after: date) -> date:
    """First due date strictly after `after`."""
    d = due_date(after.year, after.month, day)
    if d > after:
        return d
    y, m = _add_months(after.year, after.month, 1)
    return due_date(y, m, day)


def _common_total(totals: list[int]) -> int | None:
    """The most common printed total (largest on a tie); a lone odd value such as 1/1 is not a SIP length."""
    if not totals:
        return None
    t = max(multimode(totals))
    return t if t >= 2 else None


def infer(txns: list[tuple[date, Decimal, str | None]]) -> Inferred | None:
    """txns = executed SIP instalments (date, amount, description) of ONE holding."""
    if not txns:
        return None
    by_month: dict[tuple[int, int], list[tuple[date, Decimal]]] = {}
    totals = []
    for d, a, desc in txns:
        by_month.setdefault(month_key(d), []).append((d, a))
        p = parse_instalment(desc)
        if p:
            totals.append(p[1])
    if len(by_month) < MIN_MONTHS:
        return None
    firsts = sorted(min(x[0] for x in v) for v in by_month.values())
    gaps = [(b - a).days for a, b in zip(firsts, firsts[1:], strict=False)]
    if not gaps or not (20 <= median(gaps) <= 40):
        return None
    latest = max(by_month)
    amounts = [sum((a for _, a in v), Decimal(0)) for _, v in sorted(by_month.items())]
    return Inferred(
        amount=rupee_amount(sum((a for _, a in by_month[latest]), Decimal(0))),
        day_of_month=int(median(d.day for d in firsts)),
        start_date=firsts[0],
        last_date=max(d for v in by_month.values() for d, _ in v),
        months_seen=len(by_month),
        instalments_total=_common_total(totals),
        varying_amount=len(set(amounts)) > 1,
    )


def missed_months(
    start: date, as_of: date, day: int, paid: set[tuple[int, int]]
) -> list[tuple[int, int]]:
    """Months from the start month to `as_of` in which no instalment was executed. The current month counts
    only once its due date (plus a grace period) has passed."""
    out, (y, m) = [], month_key(start)
    while (y, m) <= month_key(as_of):
        due = due_date(y, m, day)
        overdue = (as_of - due).days > GRACE_DAYS
        if (y, m) not in paid and overdue and due >= start - timedelta(days=GRACE_DAYS):
            out.append((y, m))
        y, m = _add_months(y, m, 1)
    return out
