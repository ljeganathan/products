"""MF Central 'Detailed CAS' .xlsx parser (source adapter, version-stamped).

Headers are located by LABEL, never by fixed row/column index. Every cell is read as text; numbers are
NOT parsed here (the normaliser does that with Decimal and reports row-level errors).
"""

import io
from dataclasses import dataclass, field

from openpyxl import load_workbook

from app.domain.importing.normalise import clean

PARSER_VERSION = "mfc-xlsx-1.0"

# label synonyms (casefolded) -> canonical field
HOLDING_COLUMNS = {
    "scheme name": "scheme_name", "amc name": "amc", "category": "category",
    "folio no.": "folio", "folio no": "folio", "folio number": "folio",
    "invested value": "invested", "current value": "current", "returns": "returns", "units": "units",
}  # fmt: skip
TXN_COLUMNS = {
    "scheme name": "scheme_name", "transaction description": "description", "date": "date",
    "nav": "nav", "units": "units", "amount": "amount",
}  # fmt: skip
HOLDING_REQUIRED = {"scheme_name", "folio", "units"}
TXN_REQUIRED = {"scheme_name", "description", "date", "units", "amount"}
HEADER_KEYS = {
    "name": "name", "mobile number": "mobile", "email": "email", "pan": "pan",
    "from date": "from_date", "to date": "to_date",
}  # fmt: skip
TOTAL_LABELS = {
    "total investments": "invested", "current portfolio value": "current", "profit/loss": "profit_loss",
}  # fmt: skip
MAX_ROWS = 200_000
HEADER_SEARCH_ROWS = 60


class CasParseError(Exception):
    """File-level problem: the whole upload is rejected with this explicit reason."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class RawRow:
    row_number: int  # 1-based Excel row
    values: dict[str, str]


@dataclass
class ParsedCas:
    header: dict[str, str] = field(default_factory=dict)
    totals: dict[str, str] = field(default_factory=dict)
    holdings: list[RawRow] = field(default_factory=list)
    transactions: list[RawRow] = field(default_factory=list)
    holdings_sheet: str = ""
    transactions_sheet: str = ""
    warnings: list[str] = field(default_factory=list)


def _rows(ws) -> list[list[str]]:
    out: list[list[str]] = []
    for i, row in enumerate(ws.iter_rows(values_only=True), start=1):
        if i > MAX_ROWS:
            raise CasParseError("E_TOO_MANY_ROWS", f"Sheet {ws.title!r} exceeds {MAX_ROWS} rows")
        out.append([clean(c) for c in row])
    return out


def _find_header(rows: list[list[str]], mapping: dict[str, str], required: set[str]):
    for idx, row in enumerate(rows[:HEADER_SEARCH_ROWS]):
        cols: dict[int, str] = {}
        for c, cell in enumerate(row):
            key = mapping.get(cell.casefold())
            if key and key not in cols.values():
                cols[c] = key
        if required <= set(cols.values()):
            return idx, cols
    return None


def _read_header_block(
    rows: list[list[str]], stop_before: int
) -> tuple[dict[str, str], dict[str, str]]:
    header: dict[str, str] = {}
    totals: dict[str, str] = {}
    for i in range(min(stop_before, len(rows))):
        row = rows[i]
        label = row[0].casefold() if row else ""
        if label in HEADER_KEYS and len(row) > 1:
            header[HEADER_KEYS[label]] = row[1]
        # totals: a row of labels followed by a row of values
        if any(c.casefold() in TOTAL_LABELS for c in row) and i + 1 < len(rows):
            for c, cell in enumerate(row):
                key = TOTAL_LABELS.get(cell.casefold())
                if key and c < len(rows[i + 1]):
                    totals[key] = rows[i + 1][c]
    return header, totals


def _read_table(rows, header_idx, cols) -> list[RawRow]:
    out: list[RawRow] = []
    for i in range(header_idx + 1, len(rows)):
        row = rows[i]
        if not any(row):  # first fully blank row ends the table
            break
        values = {field_: (row[c] if c < len(row) else "") for c, field_ in cols.items()}
        out.append(RawRow(row_number=i + 1, values=values))
    return out


def parse_workbook(content: bytes) -> ParsedCas:
    if content[:2] != b"PK":
        raise CasParseError("E_NOT_XLSX", "File is not an .xlsx workbook (missing ZIP signature)")
    try:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise CasParseError(
            "E_UNREADABLE", f"Workbook could not be opened: {type(exc).__name__}"
        ) from exc

    parsed = ParsedCas()
    holdings_found = txns_found = False
    for ws in wb.worksheets:
        rows = _rows(ws)
        h = _find_header(rows, HOLDING_COLUMNS, HOLDING_REQUIRED)
        t = _find_header(rows, TXN_COLUMNS, TXN_REQUIRED)
        if h and not holdings_found and "folio" in h[1].values():
            header, totals = _read_header_block(rows, h[0])
            parsed.header.update(header)
            parsed.totals.update(totals)
            parsed.holdings = _read_table(rows, h[0], h[1])
            parsed.holdings_sheet = ws.title
            holdings_found = True
        elif t and not txns_found:
            header, _ = _read_header_block(rows, t[0])
            for k, v in header.items():
                parsed.header.setdefault(k, v)
            parsed.transactions = _read_table(rows, t[0], t[1])
            parsed.transactions_sheet = ws.title
            txns_found = True
        else:
            parsed.warnings.append(f"Sheet {ws.title!r} was not recognised and was ignored")
    wb.close()

    if not holdings_found:
        raise CasParseError(
            "E_MISSING_SHEET",
            "No portfolio sheet found (needs headers 'Scheme Name', 'Folio No.', 'Units')",
        )
    if not txns_found:
        raise CasParseError(
            "E_MISSING_SHEET",
            "No transaction sheet found (needs headers 'Scheme Name', 'Transaction Description', "
            "'Date', 'Units', 'Amount')",
        )
    if not parsed.header.get("pan"):
        raise CasParseError("E_MISSING_PAN", "PAN not found in the workbook header block")
    return parsed
