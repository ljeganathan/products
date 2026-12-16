"""Pure text/number/date normalisation. No DB, no I/O."""

import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation

_MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], start=1)}  # fmt: skip
_DATE_RE = re.compile(r"^(\d{1,2})-([A-Za-z]{3})-(\d{4})$")
_NUM_RE = re.compile(r"^-?\d+(\.\d+)?$")


class ParseError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def clean(value: object) -> str:
    """Trim, collapse whitespace (incl. NBSP). Whitespace-only -> ''."""
    if value is None:
        return ""
    s = unicodedata.normalize("NFKC", str(value)).replace(" ", " ")
    return re.sub(r"\s+", " ", s).strip()


def parse_date(value: str) -> date:
    s = clean(value)
    m = _DATE_RE.match(s)
    if not m:
        raise ParseError("E_DATE_FORMAT", f"Expected dd-MMM-yyyy, got {s!r}")
    day, mon, year = int(m.group(1)), m.group(2).upper(), int(m.group(3))
    if mon not in _MONTHS:
        raise ParseError("E_DATE_FORMAT", f"Unknown month in {s!r}")
    try:
        return date(year, _MONTHS[mon], day)
    except ValueError as exc:
        raise ParseError("E_DATE_FORMAT", f"Invalid date {s!r}") from exc


def parse_decimal(value: str, field: str = "number") -> Decimal:
    s = clean(value)
    if not s:
        raise ParseError("E_MISSING_FIELD", f"{field} is empty")
    if not _NUM_RE.match(s):
        raise ParseError("E_NUMBER_FORMAT", f"{field}: {s!r} is not a plain decimal number")
    try:
        return Decimal(s)
    except InvalidOperation as exc:  # pragma: no cover - regex already guards
        raise ParseError("E_NUMBER_FORMAT", f"{field}: {s!r}") from exc


_FORMER_RE = re.compile(r"\(\s*(?:formerly|erstwhile|earlier|previously)\b[^)]*\)?", re.IGNORECASE)


def strip_former_names(name: str) -> str:
    return _FORMER_RE.sub(" ", name)


def name_key(name: str) -> str:
    """Stable matching key for a scheme name: lowercase, '&'->'and', no punctuation,
    former-name parentheticals removed. Used for alias lookup and grouping, never displayed."""
    s = strip_former_names(clean(name)).casefold().replace("&", " and ")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def mask_folio_numbers(text_value: str) -> str:
    """Mask digits of 'F.No:<folio>' references inside descriptions (keep last 3)."""

    def _m(match: re.Match) -> str:
        folio = match.group(2)
        keep = folio[-3:]
        return f"{match.group(1)}{'X' * max(len(folio) - 3, 0)}{keep}"

    return re.sub(r"(F\.?\s*No\s*:\s*)([A-Za-z0-9/]+)", _m, text_value, flags=re.IGNORECASE)
