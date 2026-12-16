"""Holding period, term and an informational tax estimate. Pure, Decimal only.

No rate or threshold lives in this file: every number comes from a rule row the family entered,
with the date it took effect. With no rule for an asset class and sale date, the gain is still
reported, but its term is "UNKNOWN" and no tax is estimated."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

ZERO = Decimal(0)


@dataclass(frozen=True)
class Rule:
    asset_class: str
    effective_from: date
    long_term_months: int
    stcg_rate: Decimal | None = None
    ltcg_rate: Decimal | None = None
    ltcg_exempt_per_fy: Decimal | None = None


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + months, 12)
    m += 1
    last = [
        31,
        29 if y % 4 == 0 and (y % 100 or y % 400 == 0) else 28,
        31,
        30,
        31,
        30,
        31,
        31,
        30,
        31,
        30,
        31,
    ][m - 1]
    return date(y, m, min(d.day, last))


def pick_rule(rules: list[Rule], asset_class: str, sold: date) -> Rule | None:
    """The rule of that asset class with the latest effective date on or before the sale."""
    ok = [r for r in rules if r.asset_class == asset_class and r.effective_from <= sold]
    return max(ok, key=lambda r: r.effective_from) if ok else None


def term(opened: date, sold: date, rule: Rule | None) -> str:
    """LONG when the units were held for more than `long_term_months` (the sale date is after the
    date that many months past the purchase), SHORT otherwise."""
    if rule is None:
        return "UNKNOWN"
    return "LONG" if sold > add_months(opened, rule.long_term_months) else "SHORT"


def estimate(gain: Decimal, term_: str, rule: Rule | None) -> tuple[Decimal | None, Decimal | None]:
    """(taxable gain, tax) for one bucket, where a bucket is one FY, asset class, term and rule.
    Gains and losses net inside the bucket only: there is no set-off between buckets and no carry-forward.
    The LTCG exemption is applied once per bucket (a rule that changes mid-year makes two buckets, so
    the exemption is then a rough figure). Returns (None, None) when no rule applies."""
    if term_ == "UNKNOWN" or rule is None:
        return None, None
    rate = rule.ltcg_rate if term_ == "LONG" else rule.stcg_rate
    taxable = max(gain, ZERO)
    if term_ == "LONG" and rule.ltcg_exempt_per_fy:
        taxable = max(taxable - rule.ltcg_exempt_per_fy, ZERO)
    return taxable, (None if rate is None else taxable * rate)
