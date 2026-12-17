"""Bank "fixed deposit summary" files (HDFC layout: one row per deposit under a header row).

Pure: takes the sheet as a grid of cells, returns rows. Nothing here touches the database, and a row that
cannot be read is returned as an invalid row with its reasons, never dropped."""

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

HEADERS = {
    "account": ("account no",),
    "branch": ("branch",),
    "owner": ("name",),
    "principal": ("principal amount", "principal"),
    "maturity_amount": ("maturity amount",),
    "maturity_date": ("maturity date",),
    "rate": ("rate of interest", "interest rate", "rate"),
    "start_date": ("deposit start date", "start date", "booking date"),
}
DATE_FORMATS = ("%d %b %Y", "%d-%b-%Y", "%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d")


class FdFileError(ValueError):
    pass


@dataclass
class FdRow:
    sr: int
    account: str | None
    last4: str | None
    branch: str | None
    owner: str | None
    principal: Decimal | None
    maturity_amount: Decimal | None
    maturity_date: date | None
    rate: Decimal | None  # fraction: 0.0625 = 6.25%
    start_date: date | None
    issues: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not self.issues


@dataclass
class FdFile:
    bank: str | None
    owner_name: str | None
    rows: list[FdRow]
    stated_total_principal: Decimal | None
    stated_total_maturity: Decimal | None


def _txt(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _money(v) -> Decimal | None:
    t = _txt(v).replace(",", "")
    if not t:
        return None
    try:
        d = Decimal(t)
    except InvalidOperation:
        return None
    return d if d.is_finite() else None


def _date(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    t = _txt(v)
    for f in DATE_FORMATS:
        try:
            return datetime.strptime(t, f).date()
        except ValueError:
            continue
    return None


def _bank(grid: list[list]) -> str | None:
    for row in grid[:6]:
        for c in row:
            m = re.search(
                r"([A-Za-z&. ]*\bbank\b[A-Za-z. ]*?)(?:\s{2,}|\bLtd\b|\bLimited\b|Page No|$)",
                _txt(c),
                re.I,
            )
            if m and m.group(1).strip():
                return " ".join(
                    w.upper()
                    if len(w) <= 4 and w.isalpha() and w.lower() != "bank"
                    else w.capitalize()
                    for w in m.group(1).split()
                )
    return None


def _owner(grid: list[list]) -> str | None:
    for row in grid[:15]:
        if _txt(row[0]).lower().rstrip(" :") == "name" and len(row) > 1 and _txt(row[1]):
            return _txt(row[1])
    return None


def clean_owner(text: str | None) -> str | None:
    """'A TESTER(Sole Owner),' -> 'A TESTER' (first holder only)."""
    if not text:
        return None
    first = re.split(r"\)\s*,", text)[0]
    return re.sub(r"\(.*$", "", first).strip(" ,") or None


def parse_grid(grid: list[list]) -> FdFile:
    head = next(
        (
            i
            for i, r in enumerate(grid)
            if any("account no" in _txt(c).lower() for c in r)
            and any("principal" in _txt(c).lower() for c in r)
        ),
        None,
    )
    if head is None:
        raise FdFileError(
            "This does not look like a bank fixed deposit summary: no table with Account No and Principal Amount was found."
        )
    col: dict[str, int] = {}
    for j, c in enumerate(grid[head]):
        t = _txt(c).lower().rstrip(". ")
        for key, names in HEADERS.items():
            if key not in col and any(t == n or (len(n) > 5 and n in t) for n in names):
                col[key] = j
    missing = [
        k for k in ("account", "principal", "maturity_date", "rate", "start_date") if k not in col
    ]
    if missing:
        raise FdFileError(f"The table is missing columns: {', '.join(missing)}.")
    get = lambda r, k: r[col[k]] if k in col and col[k] < len(r) else None  # noqa: E731
    rows: list[FdRow] = []
    total_p = total_m = None
    for r in grid[head + 1 :]:
        first = _txt(r[0]) if r else ""
        if any(_txt(c).lower().startswith("total") for c in r):
            total_p, total_m = _money(get(r, "principal")), _money(get(r, "maturity_amount"))
            break
        if not first or first.startswith("*") or not first.isdigit():
            continue
        acct = re.sub(r"\D", "", _txt(get(r, "account")))
        row = FdRow(
            sr=int(first), account=acct or None, last4=acct[-4:] if acct else None, branch=_txt(get(r, "branch")) or None,
            owner=clean_owner(_txt(get(r, "owner"))), principal=_money(get(r, "principal")), maturity_amount=_money(get(r, "maturity_amount")),
            maturity_date=_date(get(r, "maturity_date")), rate=None, start_date=_date(get(r, "start_date")),
        )  # fmt: skip
        pct = _money(get(r, "rate"))
        if pct is not None:
            row.rate = (pct / 100).quantize(Decimal("0.000001"))
        for ok, msg in (
            (row.account, "no account number"),
            (row.principal and row.principal > 0, "principal is missing or not above zero"),
            (
                row.rate is not None and 0 <= row.rate <= 1,
                "interest rate is missing or out of range",
            ),
            (row.start_date, "start date is missing or not a date"),
            (row.maturity_date, "maturity date is missing or not a date"),
        ):
            if not ok:
                row.issues.append(msg)
        if row.start_date and row.maturity_date and row.maturity_date <= row.start_date:
            row.issues.append("maturity date is not after the start date")
        if (
            row.maturity_amount is not None
            and row.principal
            and row.maturity_amount < row.principal
        ):
            row.issues.append("maturity amount is below the principal")
        rows.append(row)
    if not rows:
        raise FdFileError("The table has no deposits in it.")
    return FdFile(
        bank=_bank(grid),
        owner_name=clean_owner(_owner(grid)),
        rows=rows,
        stated_total_principal=total_p,
        stated_total_maturity=total_m,
    )


def read_grid(content: bytes, filename: str) -> list[list]:
    """Cells of the first sheet. .xls (the old Excel format banks still use) and .xlsx."""
    name = filename.lower()
    try:
        if name.endswith(".xlsx"):
            import io

            from openpyxl import load_workbook

            ws = load_workbook(io.BytesIO(content), read_only=True, data_only=True).worksheets[0]
            return [list(r) for r in ws.iter_rows(values_only=True)]
        if name.endswith(".xls"):
            import xlrd

            sh = xlrd.open_workbook(file_contents=content).sheet_by_index(0)
            return [[sh.cell_value(r, c) for c in range(sh.ncols)] for r in range(sh.nrows)]
    except Exception as e:  # noqa: BLE001 - any parser failure is "not a readable workbook"
        raise FdFileError("The file could not be read as an Excel workbook.") from e
    raise FdFileError("Upload the bank's fixed deposit summary as an .xls or .xlsx file.")
