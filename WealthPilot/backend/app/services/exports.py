"""Excel exports of what the caller may already see. Masked identifiers only (no PAN, last four of a folio)."""

import io
from datetime import date
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.foundation import FamilyMember
from app.models.ledger import Folio, Holding, MutualFundScheme, Transaction
from app.services import valuation
from app.services.capital_gains import CapitalGainsService

HEAD = PatternFill("solid", fgColor="0F5C52")


def safe(v):
    """A cell that starts with = + - @ would run as a formula when opened in Excel."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def _num(v):
    if v in (None, ""):
        return None
    try:
        return Decimal(str(v))
    except Exception:
        return v


def _sheet(
    wb: Workbook,
    title: str,
    header: list[str],
    rows: list[list],
    money_cols: set[int] = frozenset(),
    first=False,
):
    ws = wb.active if first else wb.create_sheet()
    ws.title = title
    ws.append(header)
    for c in ws[1]:
        c.font, c.fill, c.alignment = (
            Font(bold=True, color="FFFFFF"),
            HEAD,
            Alignment(vertical="center"),
        )
    for r in rows:
        ws.append([safe(v) for v in r])
    for i in money_cols:
        for cell in ws.iter_cols(min_col=i + 1, max_col=i + 1, min_row=2):
            for c in cell:
                c.number_format = "#,##0.00"
    for i, h in enumerate(header):
        width = max([len(str(h))] + [len(str(r[i])) for r in rows[:200] if r[i] is not None])
        ws.column_dimensions[ws.cell(1, i + 1).column_letter].width = min(max(width + 2, 10), 48)
    ws.freeze_panes = "A2"
    return ws


def _bytes(wb: Workbook) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def holdings_xlsx(db: Session, family_id, members) -> bytes:
    items = valuation.holdings_valuation(db, family_id, False, None, members)
    wb = Workbook()
    _sheet(
        wb, "Holdings",
        ["Member", "Fund", "AMC", "Class", "Folio", "Units", "NAV", "NAV date", "Value", "Invested", "Gain", "Gain %", "Platform"],
        [[i["member"], i["scheme"], i["amc"], i["asset_class"], i["folio_masked"], _num(i["units"]), _num(i["nav"]), i["nav_date"],
          _num(i["market_value"]), _num(i["invested"]), _num(i["gain"]), _num(i["gain_pct"]), i["platform"]] for i in items],
        {8, 9, 10},
        first=True,
    )  # fmt: skip
    wb.create_sheet("About").append(
        [
            f"Exported {date.today().isoformat()}. Values at the latest NAV on file; invested = cost as reported on the statement."
        ]
    )
    return _bytes(wb)


def transactions_xlsx(db: Session, family_id, members) -> bytes:
    q = (
        select(
            Transaction, MutualFundScheme.display_name, FamilyMember.display_name, Folio.folio_last4
        )
        .join(Holding, Holding.id == Transaction.holding_id)
        .join(MutualFundScheme, MutualFundScheme.id == Holding.scheme_id)
        .join(Folio, Folio.id == Holding.folio_id)
        .join(FamilyMember, FamilyMember.id == Transaction.member_id)
        .where(Transaction.family_id == family_id, Transaction.status == "ACTIVE")
        .order_by(Transaction.txn_date.desc(), Transaction.created_at.desc())
    )
    if members is not None:
        q = q.where(Transaction.member_id.in_(members))
    rows = [
        [t.txn_date.isoformat(), mn, sn, f"XXXXXXX{l4}", t.txn_type, _num(t.units), _num(t.nav), _num(t.gross_amount), t.original_description]
        for t, sn, mn, l4 in db.execute(q).all()
    ]  # fmt: skip
    wb = Workbook()
    _sheet(
        wb,
        "Transactions",
        ["Date", "Member", "Fund", "Folio", "Type", "Units", "NAV", "Amount", "Description"],
        rows,
        {7},
        first=True,
    )
    return _bytes(wb)


def capital_gains_xlsx(db: Session, family_id, members, fy: str | None) -> bytes:
    rep = CapitalGainsService(db, family_id, members=members).report(fy)
    wb = Workbook()
    _sheet(
        wb, "Summary", ["FY", "Class", "Term", "Proceeds", "Cost", "Gain", "Taxable gain", "Tax estimate"],
        [[r["fy"], r["asset_class"], r["term"], _num(r["proceeds"]), _num(r["cost"]), _num(r["gain"]), _num(r["taxable_gain"]), _num(r["tax_estimate"])] for r in rep["summary"]],
        {3, 4, 5, 6, 7}, first=True,
    )  # fmt: skip
    _sheet(
        wb, "Sales", ["FY", "Sold", "Bought", "Days held", "Member", "Fund", "Class", "Units", "Proceeds", "Cost", "Gain", "Term"],
        [[r["fy"], r["sold"], r["bought"], r["days"], r["member"], r["scheme"], r["asset_class"], _num(r["units"]), _num(r["proceeds"]), _num(r["cost"]), _num(r["gain"]), r["term"]] for r in rep["rows"]],
        {8, 9, 10},
    )  # fmt: skip
    wb.create_sheet("About").append([rep["note"]])
    return _bytes(wb)
