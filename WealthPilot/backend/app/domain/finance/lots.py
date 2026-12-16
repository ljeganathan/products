"""FIFO cost lots and realised/unrealised P&L (docs/phase1/06 §4). Pure, Decimal only.
A switch-out is a disposal at its gross amount; a switch-in opens a lot at its gross amount."""

from collections import deque
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal

Q2 = Decimal("0.01")
ACQUIRE = {
    "PURCHASE",
    "SIP_PURCHASE",
    "SWITCH_IN",
    "STP_IN",
    "TRANSFER_IN",
    "DIVIDEND_REINVEST",
    "BONUS",
}
DISPOSE = {"REDEMPTION", "SWITCH_OUT", "STP_OUT", "SWP", "TRANSFER_OUT"}


@dataclass
class Lot:
    opened: date
    units: Decimal
    cost: Decimal  # total cost of the units still in the lot


@dataclass
class Realised:
    date: date
    units: Decimal
    proceeds: Decimal
    cost: Decimal
    # the lots consumed, oldest first: (date the lot was opened, units taken, cost of those units)
    pieces: list[tuple[date, Decimal, Decimal]] = field(default_factory=list)

    @property
    def gain(self) -> Decimal:
        return self.proceeds - self.cost


@dataclass
class LotBook:
    lots: deque[Lot] = field(default_factory=deque)
    realised: list[Realised] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def units(self) -> Decimal:
        return sum((x.units for x in self.lots), Decimal(0))

    @property
    def cost(self) -> Decimal:
        return sum((x.cost for x in self.lots), Decimal(0))


def build_lots(txns: list[tuple[date, str, Decimal, Decimal]]) -> LotBook:
    """txns: (date, txn_type, units, gross_amount) with the CAS sign convention (units and amount
    share a sign: positive acquires, negative disposes). Oldest-first (FIFO), stable on date."""
    book = LotBook()
    for d, typ, units, amount in sorted(txns, key=lambda t: t[0]):
        if units == 0:
            continue
        if typ in ACQUIRE and units > 0:
            book.lots.append(Lot(d, units, abs(amount) if typ != "BONUS" else Decimal(0)))
        elif typ in DISPOSE and units < 0:
            need, proceeds, cost = -units, abs(amount), Decimal(0)
            sold = need
            pieces: list[tuple[date, Decimal, Decimal]] = []
            while need > 0 and book.lots:
                lot = book.lots[0]
                take = min(need, lot.units)
                part = lot.cost * take / lot.units
                cost += part
                pieces.append((lot.opened, take, part))
                lot.units -= take
                lot.cost -= part
                need -= take
                if lot.units == 0:
                    book.lots.popleft()
            if need > 0:
                book.errors.append(f"{d}: sold {need} more units than the lots held")
            book.realised.append(Realised(d, sold - need, proceeds, cost, pieces))
    return book


def quant(v: Decimal) -> Decimal:
    return v.quantize(Q2, rounding=ROUND_HALF_EVEN)


def financial_year(d: date) -> str:
    y = d.year if d.month >= 4 else d.year - 1
    return f"FY {y}-{str(y + 1)[-2:]}"


def concentration(weights: list[Decimal]) -> dict:
    """HHI = sum of squared weights (weights sum to 1), plus top-1 and top-5 weight."""
    ws = sorted(weights, reverse=True)
    return {
        "hhi": sum((w * w for w in ws), Decimal(0)),
        "top1": ws[0] if ws else Decimal(0),
        "top5": sum(ws[:5], Decimal(0)),
    }
