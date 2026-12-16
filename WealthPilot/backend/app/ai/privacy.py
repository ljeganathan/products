"""The gateway every outgoing AI payload and question passes through.

Two layers: the payload is *built* from numbers and generic labels only (see facts.py), and then *checked* here so a
mistake in the builder cannot leak: names, e-mail addresses, PAN-shaped or long digit strings stop the request."""

import json
import re
from decimal import ROUND_HALF_UP, Decimal

from app.core.errors import ServiceError

PAN = re.compile(r"\b[A-Za-z]{5}[0-9]{4}[A-Za-z]\b")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
LONG_DIGITS = re.compile(r"\d{8,}")  # folio, phone, account and statement numbers
URL = re.compile(r"https?://", re.I)


def round_sig(value: Decimal | str | int | float, digits: int = 2) -> float:
    """Keep the scale, drop the precision: 5,412,345 -> 5,400,000. Returned as a float for JSON only."""
    d = Decimal(str(value))
    if d == 0:
        return 0.0
    exp = d.copy_abs().adjusted() - (digits - 1)
    return float(d.quantize(Decimal(1).scaleb(exp), rounding=ROUND_HALF_UP))


def lakh(value: Decimal | str | int) -> float:
    """Rupees -> lakh, two significant figures. Short numbers keep the digit-run check meaningful."""
    return round_sig(Decimal(str(value)) / Decimal(100000), 2)


def pct(value: Decimal | str | None, places: int = 1) -> float | None:
    if value is None:
        return None
    return float(Decimal(str(value)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))


def _leaves(node, path=""):
    if isinstance(node, dict):
        for (
            k,
            v,
        ) in (
            node.items()
        ):  # keys are written by this app, never by data, so only values are checked
            yield from _leaves(v, f"{path}/{k}")
    elif isinstance(node, list | tuple):
        for i, v in enumerate(node):
            yield from _leaves(v, f"{path}[{i}]")
    elif isinstance(node, str):
        yield path, node


def check_text(text: str, names: set[str], what: str = "text") -> None:
    """Raise if `text` holds something that identifies a person or an account. Never echoes the offending value."""
    for rx, label in (
        (PAN, "a PAN"),
        (EMAIL, "an e-mail address"),
        (LONG_DIGITS, "a long number"),
        (URL, "a web link"),
    ):
        if rx.search(text):
            raise ServiceError(
                "AI_PRIVACY_BLOCK",
                f"The {what} looks like it contains {label}. Nothing was sent.",
                422,
            )
    low = text.lower()
    for n in names:
        if len(n) >= 3 and re.search(rf"(?<!\w){re.escape(n.lower())}(?!\w)", low):
            raise ServiceError(
                "AI_PRIVACY_BLOCK",
                f"The {what} contains a name from your records. Use 'Member 1' or 'Goal 1' instead. Nothing was sent.",
                422,
            )


def assert_deidentified(payload: dict, names: set[str], allowed: set[str]) -> str:
    """Check every string in the payload. `allowed` are the generic labels we generated ourselves (Member 1,
    EQUITY, a public AMFI category). Returns the canonical JSON that will be sent."""
    for _path, s in _leaves(payload):
        if s in allowed:
            continue
        check_text(s, names, "summary")
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
