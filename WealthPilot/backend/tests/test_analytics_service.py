"""Analytics service on a tiny synthetic ledger (fake names, no real PAN/folio data)."""

import os
import uuid
from datetime import date
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.core.errors import ServiceError
from app.models.foundation import Family, FamilyMember
from app.models.ledger import (
    Amc,
    Folio,
    Holding,
    InvestmentSource,
    MutualFundScheme,
    Transaction,
    TransactionLink,
)
from app.models.market import NavHistory
from app.services import analytics


def _txn(fam, mem, h, d, typ, units, amount, cash=True):
    src = _SOURCE[0]
    amt = D(amount)
    return Transaction(
        family_id=fam.id, member_id=mem.id, holding_id=h.id, txn_date=d, txn_type=typ, units=D(units),
        gross_amount=amt, net_cash_flow=-amt if cash else D(0), is_cash_flow=cash,
        source_id=src, original_description=typ, raw_payload={}, fingerprint=os.urandom(32), status="ACTIVE",
    )  # fmt: skip


_SOURCE: list = [None]


@pytest.fixture
def world(db):
    _SOURCE[0] = db.execute(
        select(InvestmentSource.id).where(InvestmentSource.code == "MANUAL")
    ).scalar_one()
    tag = uuid.uuid4().hex[:8]
    fam = Family(name=f"F{tag}")
    db.add(fam)
    db.flush()
    mem = FamilyMember(family_id=fam.id, display_name="Test Member")
    amc = Amc(name=f"AMC {tag}")
    db.add_all([mem, amc])
    db.flush()
    folio = Folio(
        family_id=fam.id,
        member_id=mem.id,
        amc_id=amc.id,
        folio_enc=b"x" * 30,
        folio_hash=os.urandom(32),
        folio_last4="1234",
    )
    sch = MutualFundScheme(
        amc_id=amc.id,
        amfi_code=tag,
        name="S",
        display_name="Scheme A",
        plan="DIRECT",
        option="GROWTH",
    )
    db.add_all([folio, sch])
    db.flush()
    h = Holding(
        family_id=fam.id, member_id=mem.id, folio_id=folio.id, scheme_id=sch.id, units=D("100")
    )
    db.add(h)
    db.flush()
    return fam, mem, sch, h


def _navs(db, sch, pairs):
    for d, v in pairs:
        db.add(NavHistory(scheme_id=sch.id, nav_date=d, nav=D(v)))
    db.flush()


def test_f2_through_the_service_matches_spec(db, world):
    fam, mem, sch, h = world
    db.add(_txn(fam, mem, h, date(2024, 1, 1), "PURCHASE", "100", "100000"))
    _navs(db, sch, [(date(2024, 1, 1), "1000"), (date(2025, 1, 1), "1120")])
    db.flush()
    fd = analytics.fd_comparison(db, fam.id, "family", None, D("0.07"), "quarterly")
    assert (fd["fd_value"], fd["mf_value"], fd["excess_over_fd"]) == (
        "107206.28",
        "112000.00",
        "4793.72",
    )
    assert (
        fd["mf_gain"] == "12000.00"
        and fd["beat_fd"] is True
        and fd["fd_effective_rate_pct"] == "7.1859"
    )
    r = analytics.returns_summary(db, fam.id, "family", None)
    assert r["gain"] == "12000.00" and r["gain_pct"] == "12.00" and r["holding_days"] == 366
    assert r["avg_gain_per_month"] == "997.27"  # 12000 / (366/365*12)


def test_fifo_and_cost_vs_statement(db, world):
    fam, mem, sch, h = world
    h.units = D("50")
    for t in (
        _txn(fam, mem, h, date(2024, 1, 1), "PURCHASE", "100", "1000"),
        _txn(fam, mem, h, date(2024, 2, 1), "PURCHASE", "100", "1200"),
        _txn(fam, mem, h, date(2024, 3, 1), "REDEMPTION", "-150", "-2250"),
    ):
        db.add(t)
    _navs(db, sch, [(date(2024, 3, 1), "15")])
    db.flush()
    row = analytics.holdings_table(db, fam.id)[0]
    assert row["fifo_cost"] == "600.00" and row["realised_gain"] == "650.00"
    rep = analytics.realised_report(db, fam.id)
    assert rep["by_fy"] == [
        {"fy": "FY 2023-24", "proceeds": "2250.00", "cost": "1600.00", "gain": "650.00"}
    ]


def test_paired_switch_is_internal_but_unpaired_is_external(db, world):
    fam, mem, sch, h = world
    out = _txn(fam, mem, h, date(2024, 1, 10), "SWITCH_OUT", "-10", "-500", cash=False)
    inn = _txn(fam, mem, h, date(2024, 1, 12), "SWITCH_IN", "10", "499", cash=False)
    lone = _txn(fam, mem, h, date(2024, 2, 1), "SWITCH_OUT", "-5", "-250", cash=False)
    db.add_all([_txn(fam, mem, h, date(2024, 1, 1), "PURCHASE", "100", "1000"), out, inn, lone])
    db.flush()
    db.add(TransactionLink(out_txn_id=out.id, in_txn_id=inn.id, amount_diff=D("1"), lag_days=2))
    db.flush()
    holdings = analytics.scope_holdings(db, fam.id, "family", None)
    flows, warn = analytics.Ledger(db, holdings).flows(date(2025, 1, 1), "portfolio")
    assert sorted(a for _, a in flows) == [D("-1000"), D("250")]  # only purchase + the lone leg
    assert warn["external_switch_legs"] == 1
    flows_s, _ = analytics.Ledger(db, holdings).flows(date(2025, 1, 1), "scheme")
    assert len(flows_s) == 4  # scheme level sees every leg


def test_bad_inputs_are_rejected_clearly(db, world):
    fam, *_ = world
    with pytest.raises(ServiceError) as e:
        analytics.fd_comparison(db, fam.id, "family", None, D("0.07"), "weekly")
    assert e.value.code == "BAD_COMPOUNDING"
    with pytest.raises(ServiceError) as e:
        analytics.fd_comparison(db, fam.id, "family", None, D("0.9"), "annual")
    assert e.value.code == "BAD_RATE"
    with pytest.raises(ServiceError) as e:
        analytics.scope_holdings(db, fam.id, "member", None)
    assert e.value.code == "BAD_SCOPE"
