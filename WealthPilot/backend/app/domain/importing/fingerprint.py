"""Row fingerprint for idempotent, duplicate-safe imports (see docs/phase1/07 §4).

Description text is deliberately excluded (it can vary between statement generations);
txn_type is included. `occurrence` distinguishes genuinely identical rows inside one file.
"""

import hashlib
from collections import defaultdict
from datetime import date
from decimal import Decimal

_UNITS_Q = Decimal("0.000001")
_MONEY_Q = Decimal("0.01")


def fingerprint(
    member_id: str, folio_hash: bytes, scheme_id: str, txn_date: date, txn_type: str,
    units: Decimal, nav: Decimal | None, gross_amount: Decimal, occurrence: int,
) -> bytes:  # fmt: skip
    nav_s = "" if nav is None else str(nav.quantize(_UNITS_Q))
    parts = [
        member_id, folio_hash.hex(), scheme_id, txn_date.isoformat(), txn_type,
        str(units.quantize(_UNITS_Q)), nav_s, str(gross_amount.quantize(_MONEY_Q)), str(occurrence),
    ]  # fmt: skip
    return hashlib.sha256("|".join(parts).encode()).digest()


def assign_occurrences(keys: list[tuple]) -> list[int]:
    """keys: identity tuples in source order -> 1-based ordinal among identical tuples."""
    seen: dict[tuple, int] = defaultdict(int)
    out = []
    for k in keys:
        seen[k] += 1
        out.append(seen[k])
    return out
