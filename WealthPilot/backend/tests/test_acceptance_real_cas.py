"""Phase 3 acceptance (docs/phase1/07 §8) against the REAL MF Central workbook.
Skipped unless WP_REAL_CAS points at the file. Runs on the throwaway test database only; nothing is
saved as a user decision (save_alias=False) and no real data leaves the container."""

import io
import os
from decimal import Decimal

import pytest
from openpyxl import load_workbook
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.core.errors import ServiceError
from app.models.foundation import Family
from app.models.ledger import Holding, ImportRow, Transaction, TransactionLink
from app.services import scheme_master
from app.services.import_service import ImportService

REAL = os.environ.get("WP_REAL_CAS")
pytestmark = pytest.mark.skipif(
    not REAL or not os.path.exists(REAL or ""), reason="WP_REAL_CAS not set"
)


@pytest.fixture(scope="module")
def engine(migrated_url):
    eng = create_engine(migrated_url, future=True)
    with Session(eng) as s:
        try:
            scheme_master.refresh_master(s)  # official AMFI file (network)
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"AMFI master unavailable: {type(exc).__name__}")
    yield eng
    eng.dispose()


@pytest.fixture
def ctx(engine):
    with Session(engine) as s:
        fam = Family(name="Acceptance")
        s.add(fam)
        s.commit()
        yield s, ImportService(s, fam.id), fam
        s.rollback()


@pytest.fixture(scope="module")
def content():
    with open(REAL, "rb") as f:
        return f.read()


def resolve_all(svc, batch_id, summary):
    """Pick the top-ranked candidate for every scheme task (test-only; not saved as an alias)."""
    items = []
    if summary["tasks"]["member"]["needed"]:
        items.append({"kind": "MAP_MEMBER", "create_display_name": "Acceptance Member"})
    for t in summary["tasks"]["schemes"]:
        assert t["candidates"], f"no candidates for {t['raw_name']}"
        items.append({"kind": "MAP_SCHEME", "scheme_key": t["scheme_key"], "scheme_id": t["candidates"][0]["scheme_id"],
                      "save_alias": False})  # fmt: skip
    return svc.resolve(batch_id, items) if items else summary


def _alloc_ok(s, fam, expect_units_in_general: bool = True):
    """Phase 6: every holding's buckets add up, and a fresh import lands entirely in General."""
    from app.models.goals import GeneralAllocation
    from app.services.allocation_service import AllocationService

    assert AllocationService(s, fam.id).check_invariants() == []
    total = s.scalar(
        select(func.coalesce(func.sum(Holding.units), 0)).where(Holding.family_id == fam.id)
    )
    general = s.scalar(
        select(func.coalesce(func.sum(GeneralAllocation.units), 0))
        .join(Holding, Holding.id == GeneralAllocation.holding_id)
        .where(Holding.family_id == fam.id)
    )
    if expect_units_in_general:
        assert general == total


def test_01_upload_preview_counts(ctx, content):
    s, svc, _ = ctx
    b = svc.upload("real.xlsx", content)
    sm = svc.preview(b.id)
    c = sm["counts"]
    assert c["rows"] == 325 and c["financial"] == 312 and c["non_financial"] == 13  # criterion 1
    assert (
        sum(v for k, v in c.items() if k.isupper()) == 325
    )  # every row has a status: none dropped
    assert (
        sm["holdings"]["rows"] == 23 and sm["holdings"]["exited"] == 8
    )  # criterion 2: exited schemes retained
    assert sm["switch_pairs"] == {"paired": 4, "unpaired": 0}  # criterion 3
    assert all(v["ok"] for v in sm["control_totals"].values())  # header totals match to the paisa
    print(
        "SCHEME_DECISIONS_NEEDED",
        len(sm["tasks"]["schemes"]),
        "of",
        sm["holdings"]["rows"],
        "holdings",
    )
    assert sm["can_confirm"] is False  # member + schemes need decisions first
    assert sm["tasks"]["member"]["needed"] is True


def test_02_full_lifecycle(ctx, content):
    s, svc, fam = ctx
    b = svc.upload("real.xlsx", content)
    sm = resolve_all(svc, b.id, svc.preview(b.id))
    assert sm["blocking"] == [], sm["blocking"]
    assert sm["holdings"]["units_mismatch"] == 0 and sm["holdings"]["units_ok"] == 23  # criterion 4
    assert sm["counts"].get("NEW", 0) == 312 and sm["counts"].get("NON_FINANCIAL") == 13
    done = svc.confirm(b.id)
    assert done["status"] == "CONFIRMED"
    _alloc_ok(s, fam)
    n_active = s.scalar(
        select(func.count())
        .select_from(Transaction)
        .where(Transaction.status == "ACTIVE", Transaction.family_id == fam.id)
    )
    assert n_active == 325  # every row became a ledger row (13 admin rows have zero units/amount)
    assert s.scalar(select(func.count()).select_from(TransactionLink)) == 4
    rec = svc.reconciliation(b.id)
    units = [i for i in rec["items"] if i["check"] == "UNITS_TXN_VS_CAS"]
    assert len(units) == 23 and all(
        Decimal(i["diff"]).copy_abs() <= Decimal("0.0005") for i in units
    )
    assert all(i["status"] == "OK" for i in rec["items"])

    # criterion 6: re-upload of the same file adds nothing
    b2 = svc.upload("real-again.xlsx", content)
    sm2 = svc.preview(b2.id)
    assert sm2["tasks"]["member"]["needed"] is False  # PAN now maps to the member
    sm2 = resolve_all(svc, b2.id, sm2) if sm2["tasks"]["schemes"] else sm2
    assert (
        sm2["counts"].get("DUPLICATE", 0) == 325
    )  # every row incl. the 13 admin rows (real dated events)
    assert sm2["counts"].get("NEW", 0) == 0
    assert sm2["identical_file_batches"] == [str(b.id)]
    svc.confirm(b2.id)
    assert (
        s.scalar(
            select(func.count())
            .select_from(Transaction)
            .where(Transaction.status == "ACTIVE", Transaction.family_id == fam.id)
        )
        == n_active
    )


def test_03_rollback_and_reimport(ctx, content):
    s, svc, fam = ctx
    b = svc.upload("real.xlsx", content)
    resolve_all(svc, b.id, svc.preview(b.id))
    svc.confirm(b.id)
    before = s.scalar(
        select(func.count())
        .select_from(Transaction)
        .where(Transaction.status == "ACTIVE", Transaction.family_id == fam.id)
    )
    rb = svc.rollback(b.id, "acceptance test")
    assert rb["status"] == "ROLLED_BACK"
    assert (
        s.scalar(
            select(func.count())
            .select_from(Transaction)
            .where(Transaction.status == "ACTIVE", Transaction.family_id == fam.id)
        )
        == 0
    )
    assert (
        s.scalar(
            select(func.count())
            .select_from(Transaction)
            .where(Transaction.status == "VOIDED", Transaction.family_id == fam.id)
        )
        == before
    )
    assert s.scalar(select(func.sum(Holding.units)).where(Holding.family_id == fam.id)) == 0
    _alloc_ok(s, fam)
    b2 = svc.upload("real.xlsx", content)
    sm = svc.preview(b2.id)
    sm = resolve_all(svc, b2.id, sm) if sm["tasks"]["schemes"] else sm
    assert sm["counts"].get("NEW", 0) == 312  # voided rows do not block re-import
    svc.confirm(b2.id)
    _alloc_ok(s, fam)
    assert (
        s.scalar(
            select(func.count())
            .select_from(Transaction)
            .where(Transaction.status == "ACTIVE", Transaction.family_id == fam.id)
        )
        == before
    )


def _mutate(content: bytes, fn) -> bytes:
    wb = load_workbook(io.BytesIO(content))
    fn(wb)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_04_corrupted_files_fail_loudly(ctx, content):
    s, svc, _ = ctx
    # bad date on one transaction row -> that row ERROR, nothing silently dropped, confirm blocked
    bad_date = _mutate(
        content, lambda wb: wb["Transaction Details"].__setitem__("C10", "2026/03/16")
    )
    b = svc.upload("bad-date.xlsx", bad_date)
    sm = svc.preview(b.id)
    assert sm["counts"]["rows"] == 325 and sm["counts"].get("ERROR") == 1
    row = s.execute(
        select(ImportRow).where(ImportRow.batch_id == b.id, ImportRow.status == "ERROR")
    ).scalar_one()
    assert row.issues[0]["code"] == "E_DATE_FORMAT"
    assert any("error" in x for x in sm["blocking"])

    bad_amt = _mutate(content, lambda wb: wb["Transaction Details"].__setitem__("F11", "12abc"))
    sm = svc.preview(svc.upload("bad-amt.xlsx", bad_amt).id)
    assert sm["counts"].get("ERROR") == 1

    def drop_sheet(wb):
        del wb["Transaction Details"]

    with pytest.raises(ServiceError) as e:
        svc.upload("no-sheet.xlsx", _mutate(content, drop_sheet))
    assert e.value.code == "E_MISSING_SHEET"

    def kill_header(wb):
        wb["Portfolio Details"]["H12"] = "Qty"  # 'Units' header renamed

    with pytest.raises(ServiceError) as e:
        svc.upload("no-header.xlsx", _mutate(content, kill_header))
    assert e.value.code == "E_MISSING_SHEET"

    with pytest.raises(ServiceError) as e:
        svc.upload("not-excel.xlsx", b"hello world")
    assert e.value.code == "E_NOT_XLSX"
    with pytest.raises(ServiceError) as e:
        svc.upload("report.csv", content)
    assert e.value.code == "UPLOAD_BAD_TYPE"


def test_05_no_pii_in_stored_rows(ctx, content):
    s, svc, _ = ctx
    b = svc.upload("real.xlsx", content)
    for r in s.execute(select(ImportRow).where(ImportRow.batch_id == b.id)).scalars():
        blob = str(r.raw)
        assert "F.No:XXXXXXXX" in blob or "F.No" not in blob  # folio masked in descriptions
        if r.row_kind == "HOLDING":
            assert "folio" not in r.raw  # only the masked form is stored in the clear
