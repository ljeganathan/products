"""Bank FD summary import: the file reader, then the service on a synthetic family (fake data only)."""

import os
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest
from sqlalchemy import func, select, text

from app.core.errors import ServiceError
from app.domain.importing.parsers.fd_summary import FdFileError, parse_grid, read_grid
from app.models.foundation import AuditLog
from app.models.projections import FixedDeposit
from app.services.fd_import_service import FdImportService
from tests.test_allocation_service import World


@pytest.fixture
def w(db):
    return World(db)


HEAD = [
    "Sr. No",
    "Account No.",
    "Branch",
    "Name",
    "CCY.",
    "Principal Amount.",
    "Maturity Amount",
    "Maturity Date",
    "Rate of Interest",
    "Deposit Start Date",
]


def grid(rows, total=True):
    g = [
        ["ZETA BANK Ltd.                     Page No .:   1"] + [""] * 9,
        [""] * 10,
        ["Name :", "A TESTER"] + [""] * 8,
        ["", "", "", "Fixed Deposit Summary"] + [""] * 6,
        HEAD,
        ["********"] * 10,
        [""] * 10,
    ]
    for i, r in enumerate(rows, 1):
        g.append([str(i), *r])
    if total:
        g.append(
            ["", "", "", "Total INR", f"{sum(D(r[4]) for r in rows):,.2f}", "", "", "", "", ""][:10]
        )
        g[-1] = ["", "", "", "", "Total  INR", f"{sum(D(r[4]) for r in rows):,.2f}", "", "", "", ""]
    return g


# account, branch, name, ccy, principal, maturity amount, maturity date, rate, start
R1 = [
    "11111111111111",
    "MAIN",
    "A TESTER(Sole Owner),",
    "INR",
    "24000.00",
    "32724.00",
    "02 Nov 2027",
    "6.25",
    "02 Nov 2022",
]
R2 = [
    "22222222222222",
    "MAIN",
    "A TESTER(Sole Owner),",
    "INR",
    "12000.00",
    "16979.00",
    "02 May 2028",
    "7.00",
    "02 May 2023",
]


def patch(monkeypatch, g):
    monkeypatch.setattr("app.services.fd_import_service.read_grid", lambda content, name: g)


def n_fds(w):
    return w.db.scalar(
        select(func.count()).select_from(FixedDeposit).where(FixedDeposit.family_id == w.fam.id)
    )


def mine(w):
    return select(FixedDeposit).where(FixedDeposit.family_id == w.fam.id)


def svc(w):
    return FdImportService(w.db, w.fam.id)


def preview(w, g, monkeypatch, **kw):
    patch(monkeypatch, g)
    return svc(w).preview("fd.xls", b"x", **kw)


def commit(w, g, monkeypatch, decisions=None, member=None):
    patch(monkeypatch, g)
    return svc(w).commit("fd.xls", b"x", member or str(w.mem.id), None, decisions or {})


# ------------------------------------------------------------------ the file reader
def test_reads_rows_and_total_and_bank():
    f = parse_grid(grid([R1, R2]))
    assert f.bank == "ZETA Bank" and f.owner_name == "A TESTER" and len(f.rows) == 2
    r = f.rows[0]
    assert (r.last4, r.principal, r.maturity_amount, r.rate) == (
        "1111",
        D("24000.00"),
        D("32724.00"),
        D("0.0625"),
    )
    assert r.start_date == date(2022, 11, 2) and r.maturity_date == date(2027, 11, 2) and r.valid
    assert f.stated_total_principal == D("36000.00")


def test_bad_rows_are_kept_with_reasons_not_dropped():
    bad = list(R2)
    bad[4], bad[8] = "", "not a date"
    bad[6] = "01 Jan 2020"  # matures before it starts
    f = parse_grid(grid([R1, bad], total=False))
    assert len(f.rows) == 2 and f.rows[0].valid and not f.rows[1].valid
    assert len(f.rows[1].issues) >= 2


def test_not_a_fd_file_is_refused_clearly():
    with pytest.raises(FdFileError):
        parse_grid([["hello", "world"]])
    with pytest.raises(FdFileError):
        read_grid(b"x", "notes.pdf")


# ------------------------------------------------------------------ the service
def test_preview_changes_nothing_and_commit_adds_new_rows(w, monkeypatch):
    g = grid([R1, R2])
    p = preview(w, g, monkeypatch)
    assert (
        p["counts"] == {"NEW": 2}
        and p["totals"]["matches_stated"]
        and p["file"]["bank"] == "ZETA Bank"
    )
    assert p["suggested_member_id"] == str(w.mem.id) or p["suggested_member_id"] is None
    assert n_fds(w) == 0  # preview stores nothing
    out = commit(w, g, monkeypatch)
    assert out["counts"] == {"added": 2, "updated": 0, "linked": 0, "skipped": 0}
    fds = list(w.db.execute(mine(w).order_by(FixedDeposit.start_date)).scalars())
    assert [f.account_last4 for f in fds] == ["1111", "2222"] and all(
        f.source == "IMPORT" for f in fds
    )
    assert (
        fds[0].principal == D("24000.00")
        and fds[0].maturity_amount == D("32724.00")
        and fds[0].interest_rate == D("0.0625")
    )


def test_the_account_number_is_never_stored(w, monkeypatch):
    commit(w, grid([R1]), monkeypatch)
    fid = {"f": w.fam.id}
    dump = " ".join(
        str(v)
        for row in w.db.execute(
            text("select * from fixed_deposits where family_id = :f"), fid
        ).all()
        for v in row
    )
    dump += " ".join(
        str(v)
        for row in w.db.execute(text("select * from audit_logs where family_id = :f"), fid).all()
        for v in row
    )
    assert "11111111111111" not in dump and "1111111111" not in dump


def test_importing_the_same_file_twice_adds_nothing(w, monkeypatch):
    g = grid([R1, R2])
    commit(w, g, monkeypatch)
    p = preview(w, g, monkeypatch)
    assert p["counts"] == {"DUPLICATE": 2}
    again = commit(w, g, monkeypatch)
    assert again["counts"]["added"] == 0 and again["counts"]["skipped"] == 2
    assert n_fds(w) == 2


def test_a_row_repeated_inside_one_file_is_flagged_not_added_twice(w, monkeypatch):
    p = preview(w, grid([R1, R1]), monkeypatch)
    assert p["counts"] == {"NEW": 1, "DUPLICATE_IN_FILE": 1}
    assert commit(w, grid([R1, R1]), monkeypatch)["counts"] == {
        "added": 1,
        "updated": 0,
        "linked": 0,
        "skipped": 1,
    }


def test_changed_figures_need_an_explicit_choice_and_are_audited(w, monkeypatch):
    commit(w, grid([R1]), monkeypatch)
    moved = list(R1)
    moved[4], moved[5] = "20000.00", "27270.00"  # part-liquidated: principal and maturity changed
    p = preview(w, grid([moved]), monkeypatch)
    row = p["rows"][0]
    assert row["status"] == "CHANGED" and row["default"] == "UPDATE"
    assert {d["field"] for d in row["diffs"]} == {"Amount deposited", "Maturity amount"}
    # no decision given: nothing is overwritten
    kept = commit(w, grid([moved]), monkeypatch)
    assert kept["counts"]["updated"] == 0 and kept["counts"]["skipped"] == 1
    assert w.db.scalar(mine(w).with_only_columns(FixedDeposit.principal)) == D("24000.00")
    # explicit choice: updated, and the before/after are in the audit trail
    done = commit(w, grid([moved]), monkeypatch, {row["key"]: "UPDATE"})
    assert done["counts"]["updated"] == 1 and w.db.scalar(
        mine(w).with_only_columns(FixedDeposit.principal)
    ) == D("20000.00")
    a = w.db.execute(select(AuditLog).where(AuditLog.action == "import_update")).scalar_one()
    assert (
        a.after["before"]["Amount deposited"] == "24000.00"
        and a.after["after"]["Amount deposited"] == "20000.00"
    )


def test_a_deposit_added_by_hand_is_matched_not_duplicated(w, monkeypatch):
    from app.services.fd_service import FDService

    FDService(w.db, w.fam.id).create({
        "bank": "Zeta Bank", "member_id": str(w.mem.id), "principal": "24000", "interest_rate": "0.0625",
        "start_date": "2022-11-02", "maturity_date": "2027-11-02", "label": "Mine",
    })  # fmt: skip
    p = preview(w, grid([R1]), monkeypatch)
    row = p["rows"][0]
    assert (
        row["status"] == "MATCHES_MANUAL"
        and row["default"] == "LINK"
        and row["existing"]["label"] == "Mine"
    )
    out = commit(w, grid([R1]), monkeypatch, {row["key"]: "LINK"})
    assert out["counts"]["linked"] == 1 and n_fds(w) == 1
    fd = w.db.execute(mine(w)).scalar_one()
    assert fd.account_last4 == "1111" and fd.label == "Mine"
    assert preview(w, grid([R1]), monkeypatch)["counts"] == {
        "DUPLICATE": 1
    }  # next time it is recognised


def test_unreadable_rows_are_listed_and_never_added(w, monkeypatch):
    bad = list(R2)
    bad[8] = ""
    p = preview(w, grid([R1, bad]), monkeypatch)
    assert p["counts"] == {"NEW": 1, "INVALID": 1}
    with pytest.raises(ServiceError) as e:
        commit(w, grid([R1, bad]), monkeypatch, {p["rows"][1]["key"] or "x": "ADD"})
    assert e.value.code in ("DECISION_UNKNOWN", "DECISION_NOT_ALLOWED")
    assert commit(w, grid([R1, bad]), monkeypatch)["counts"]["added"] == 1


def test_deposits_missing_from_a_later_file_are_listed_not_closed(w, monkeypatch):
    commit(w, grid([R1, R2]), monkeypatch)
    p = preview(w, grid([R1]), monkeypatch)
    assert [x["account_last4"] for x in p["not_in_file"]] == ["2222"]
    commit(w, grid([R1]), monkeypatch)
    assert (
        w.db.scalar(
            mine(w)
            .where(FixedDeposit.account_last4 == "2222")
            .with_only_columns(FixedDeposit.status)
        )
        == "ACTIVE"
    )


def test_closed_deposit_is_not_resurrected(w, monkeypatch):
    commit(w, grid([R1]), monkeypatch)
    from app.services.fd_service import FDService

    FDService(w.db, w.fam.id).close(w.db.scalar(mine(w).with_only_columns(FixedDeposit.id)), {})
    p = preview(w, grid([R1]), monkeypatch)
    assert p["counts"] == {"ALREADY_CLOSED": 1}


def test_member_is_required_and_a_row_cannot_be_given_a_wrong_action(w, monkeypatch):
    g = grid([R1])
    with pytest.raises(ServiceError):
        svc(w).commit("fd.xls", b"x", "", None, {})
    patch(monkeypatch, g)
    key = svc(w).preview("fd.xls", b"x")["rows"][0]["key"]
    with pytest.raises(ServiceError) as e:
        svc(w).commit("fd.xls", b"x", str(w.mem.id), None, {key: "UPDATE"})
    assert e.value.code == "DECISION_NOT_ALLOWED"


# ------------------------------------------------------------------ the real file, only when it is mounted
_found = sorted(Path("/data/docs").glob("*FDSummary*.xls")) if Path("/data/docs").exists() else []
REAL = Path(os.environ.get("WP_REAL_FD") or (_found[0] if _found else "/nonexistent.xls"))


@pytest.mark.skipif(not REAL.exists(), reason="real bank file not mounted")
def test_real_bank_file_reads_completely():
    pytest.importorskip("xlrd")
    f = parse_grid(read_grid(REAL.read_bytes(), REAL.name))
    assert f.rows and all(r.valid for r in f.rows)
    assert (
        sum(r.principal for r in f.rows) == f.stated_total_principal
    )  # every printed row accounted for
    assert sum(r.maturity_amount for r in f.rows) == f.stated_total_maturity
    for (
        r
    ) in f.rows:  # the bank's maturity figure is what quarterly compounding gives (within rounding)
        yrs = D((r.maturity_date - r.start_date).days) / D(365)
        est = r.principal * (1 + r.rate / 4) ** (4 * yrs)
        assert abs(est - r.maturity_amount) / r.maturity_amount < D("0.01")
