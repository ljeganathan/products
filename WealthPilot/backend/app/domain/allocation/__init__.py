"""Allocation maths (docs/phase1/11 and 04 §6). Pure Decimal logic, no database.

Buckets of one holding: GOAL buckets (by goal id) + GENERAL, plus PENDING = an *unresolved debit*:
units that goals still hold on paper but that left the holding through a redemption/switch whose
bearer has not been chosen. Invariant (enforced in the DB too):
    holding.units == sum(goal units) + general - pending
"""

from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction

UNIT = Decimal("0.000001")
GENERAL = "GENERAL"
POLICIES = ("PROPORTIONAL", "GENERAL_FIRST_THEN_PENDING", "ASK", "NAMED_GOAL_ORDER")


class AllocationError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def micro(d: Decimal) -> int:
    """Units are carried to exactly 6 dp; anything finer is a bug, not something to round away."""
    m = d / UNIT
    if m != m.to_integral_value():
        raise AllocationError("UNITS_PRECISION", f"{d} has more than 6 decimal places")
    return int(m)


def units(m: int) -> Decimal:
    return Decimal(m) * UNIT


@dataclass
class Buckets:
    goals: dict[str, Decimal] = field(default_factory=dict)
    general: Decimal = Decimal(0)
    pending: Decimal = Decimal(0)  # unresolved debit (see module docstring)

    def copy(self) -> "Buckets":
        return Buckets(dict(self.goals), self.general, self.pending)

    def get(self, key: str) -> Decimal:
        return self.general if key == GENERAL else self.goals.get(key, Decimal(0))

    def add(self, key: str, delta: Decimal) -> None:
        new = self.get(key) + delta
        if new < 0:
            raise AllocationError("ALLOCATION_NEGATIVE", f"{key} would go below zero")
        if key == GENERAL:
            self.general = new
        elif new == 0:
            self.goals.pop(key, None)
        else:
            self.goals[key] = new

    @property
    def holding_units(self) -> Decimal:
        return sum(self.goals.values(), Decimal(0)) + self.general - self.pending

    @property
    def keys(self) -> list[str]:
        return [GENERAL, *sorted(self.goals)]


def largest_remainder(total: Decimal, weights: dict[str, Decimal]) -> dict[str, Decimal]:
    """Split `total` (6 dp) in proportion to `weights` so the parts sum to the total EXACTLY.
    Each part is floored to 6 dp; leftover micro-units go to the largest fractional remainders.
    Ties are broken deterministically: GENERAL first, then by key (docs/11 A3, A5)."""
    t = micro(total)
    w = {k: micro(v) for k, v in weights.items() if v > 0}
    if t == 0 or not w:
        if t:
            raise AllocationError("NO_WEIGHTS", "Nothing to split across")
        return {k: Decimal(0) for k in weights}
    s = sum(w.values())
    exact = {k: Fraction(t * v, s) for k, v in w.items()}
    floors = {k: e.numerator // e.denominator for k, e in exact.items()}
    left = t - sum(floors.values())
    order = sorted(w, key=lambda k: (-(exact[k] - floors[k]), k != GENERAL, k))
    for k in order[:left]:
        floors[k] += 1
    out = {k: units(floors.get(k, 0)) for k in weights}
    assert sum(out.values()) == total
    return out


def split_by_percent(total: Decimal, percents: dict[str, Decimal]) -> dict[str, Decimal]:
    if sum(percents.values()) != 100:
        raise AllocationError(
            "PERCENT_SUM", f"Percentages add up to {sum(percents.values())}, not 100"
        )
    return largest_remainder(total, percents)


# ------------------------------------------------------------------------------- events
def plan_purchase(
    b: Buckets, amount: Decimal, rule: dict[str, Decimal] | None
) -> dict[str, Decimal]:
    """New units: split by the holding's rule (percent per bucket), else all to GENERAL."""
    if amount <= 0:
        return {}
    if not rule:
        return {GENERAL: amount}
    return {k: v for k, v in split_by_percent(amount, rule).items() if v > 0}


def plan_debit(
    b: Buckets, amount: Decimal, rule: str, params: dict | None = None
) -> tuple[dict[str, Decimal], Decimal]:
    """Units leaving the holding. Returns (debits per bucket, new pending deficit).
    The caller must have checked amount <= b.holding_units."""
    if amount <= 0:
        return {}, Decimal(0)
    params = params or {}
    if rule == "PROPORTIONAL":
        pool = {k: b.get(k) for k in b.keys if b.get(k) > 0}
        total = sum(pool.values(), Decimal(0))
        take = min(amount, total)
        debits = largest_remainder(take, pool) if take else {}
        return {k: v for k, v in debits.items() if v > 0}, amount - take
    if rule == "GENERAL_FIRST_THEN_PENDING":
        take = min(amount, b.general)
        return ({GENERAL: take} if take else {}), amount - take
    if rule == "NAMED_GOAL_ORDER":
        debits, left = {}, amount
        for key in params.get("order", []):
            take = min(left, b.get(key))
            if take > 0:
                debits[key] = take
                left -= take
            if left == 0:
                break
        return debits, left
    if rule == "ASK":
        return {}, amount
    raise AllocationError("UNKNOWN_POLICY", f"Unknown policy {rule}")


def mirror_distribution(
    debits: dict[str, Decimal], pending_added: Decimal, dest_units: Decimal
) -> dict[str, Decimal]:
    """Switch-in units follow the buckets debited at the source (docs/11 §4, A6). The part of the
    source debit still undecided arrives in GENERAL (never assigned to a goal by assumption)."""
    weights = dict(debits)
    if pending_added > 0:
        weights[GENERAL] = weights.get(GENERAL, Decimal(0)) + pending_added
    if not weights:
        return {GENERAL: dest_units}
    return {k: v for k, v in largest_remainder(dest_units, weights).items() if v > 0}
