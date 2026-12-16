"""One-to-one pairing of SWITCH_OUT with SWITCH_IN legs (see docs/phase1/02 §7.1)."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

MAX_LAG_DAYS = 7
AMOUNT_TOLERANCE = Decimal("0.01")  # 1 %


@dataclass(frozen=True)
class Leg:
    idx: int
    is_out: bool
    scheme_key: str  # normalised own scheme name
    folio: str  # normalised own folio
    txn_date: date
    amount: Decimal  # absolute
    cp_scheme_key: str  # counter-party scheme (normalised) from the description
    cp_folio: str  # counter-party folio (normalised)


@dataclass(frozen=True)
class Pair:
    out_idx: int
    in_idx: int
    lag_days: int
    amount_diff: Decimal  # in.amount - out.amount


def _names_match(a: str, b: str) -> bool:
    """Descriptions may truncate names: accept equality or one being a prefix of the other."""
    return bool(a) and bool(b) and (a == b or a.startswith(b) or b.startswith(a))


def pair_switches(legs: list[Leg]) -> tuple[list[Pair], list[int]]:
    outs = [leg for leg in legs if leg.is_out]
    ins = [leg for leg in legs if not leg.is_out]
    candidates: list[tuple[int, Decimal, Leg, Leg]] = []
    for o in outs:
        for i in ins:
            lag = (i.txn_date - o.txn_date).days
            if not (0 <= lag <= MAX_LAG_DAYS):
                continue
            if not (
                _names_match(o.cp_scheme_key, i.scheme_key)
                and _names_match(i.cp_scheme_key, o.scheme_key)
            ):
                continue
            if o.cp_folio and i.folio and o.cp_folio != i.folio:
                continue
            if i.cp_folio and o.folio and i.cp_folio != o.folio:
                continue
            base = max(o.amount, i.amount, Decimal("0.01"))
            diff = abs(i.amount - o.amount)
            if diff / base > AMOUNT_TOLERANCE:
                continue
            candidates.append((lag, diff, o, i))
    candidates.sort(
        key=lambda c: (c[0], c[1], c[2].idx, c[3].idx)
    )  # smallest lag, then amount diff
    used_out: set[int] = set()
    used_in: set[int] = set()
    pairs: list[Pair] = []
    for lag, _diff, o, i in candidates:
        if o.idx in used_out or i.idx in used_in:
            continue
        used_out.add(o.idx)
        used_in.add(i.idx)
        pairs.append(Pair(o.idx, i.idx, lag, i.amount - o.amount))
    unpaired = [leg.idx for leg in legs if leg.idx not in used_out and leg.idx not in used_in]
    return pairs, sorted(unpaired)
