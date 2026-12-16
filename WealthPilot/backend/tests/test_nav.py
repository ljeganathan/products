import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.integrations.amfi import iter_nav_points
from app.models.ledger import Amc, MutualFundScheme
from app.models.market import NavHistory, NavUpdateLog
from app.services.nav_service import store_points
from app.services.valuation import value_history

SAMPLE = """Scheme Code;Scheme Name;Plan;Option;ISIN Div Payout/ISIN Growth;ISIN Div Reinvestment;Net Asset Value;Date

Open Ended Schemes ( Equity Scheme - Multi Cap Fund )


Aditya Birla Sun Life Mutual Fund
148921;ABSL Multi-Cap Fund;Direct Plan;GROWTH;INF209KB1Y49;;23.60;01-Dec-2026
148921;ABSL Multi-Cap Fund;Direct Plan;GROWTH;INF209KB1Y49;;N.A.;02-Dec-2026
148921;ABSL Multi-Cap Fund;Direct Plan;GROWTH;INF209KB1Y49;;;03-Dec-2026
bad;line;;;;;1.0;04-Dec-2026
""".splitlines()


def test_history_parser_skips_headings_and_unpriced_rows():
    pts = list(iter_nav_points(SAMPLE))
    assert [(p.amfi_code, p.nav, p.nav_date) for p in pts] == [("148921", "23.60", "01-Dec-2026")]


@pytest.fixture
def scheme(db):
    tag = uuid.uuid4().hex[:8]
    amc = Amc(name=f"Test AMC {tag}")
    db.add(amc)
    db.flush()
    s = MutualFundScheme(
        amc_id=amc.id,
        amfi_code=tag,
        name="T",
        display_name="T",
        plan="DIRECT",
        option="GROWTH",
    )
    db.add(s)
    job = NavUpdateLog(kind="DAILY")
    db.add(job)
    db.commit()
    return s, job


def test_store_is_idempotent_and_versions_corrections(db, scheme):
    s, job = scheme
    d1, d2 = date(2026, 1, 1), date(2026, 1, 2)
    store_points(db, job, [(s.id, d1, Decimal("10.5")), (s.id, d2, Decimal("11"))])
    assert (job.rows_inserted, job.rows_unchanged, job.rows_corrected) == (2, 0, 0)
    store_points(db, job, [(s.id, d1, Decimal("10.5"))])  # same value: nothing changes
    assert job.rows_unchanged == 1 and job.rows_inserted == 2
    store_points(db, job, [(s.id, d1, Decimal("10.6"))])  # AMFI revised it
    db.commit()
    rows = db.execute(
        select(NavHistory.nav, NavHistory.version, NavHistory.is_current)
        .where(NavHistory.scheme_id == s.id, NavHistory.nav_date == d1)
        .order_by(NavHistory.version)
    ).all()
    assert rows == [(Decimal("10.5"), 1, False), (Decimal("10.6"), 2, True)]  # old row kept
    assert job.rows_corrected == 1


def test_nav_history_is_append_only(db, scheme):
    s, job = scheme
    store_points(db, job, [(s.id, date(2026, 2, 1), Decimal("5"))])
    db.commit()
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text("UPDATE nav_history SET nav = 6"))
    db.rollback()
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text("DELETE FROM nav_history"))
    db.rollback()


def test_value_history_empty_family_is_empty(db):
    assert value_history(db, uuid.uuid4()) == {"points": [], "skipped": 0}
