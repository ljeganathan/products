"""Fixed deposits, projections, snapshots and the calculator on a synthetic family."""

from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.errors import ServiceError
from app.models.foundation import Family, FamilyMember
from app.services.fd_service import FDService
from app.services.goals_service import GoalsService
from app.services.projection_service import ProjectionService, calculate
from tests.test_allocation_service import FUTURE, World

TODAY = date.today()


@pytest.fixture
def w(db):
    return World(db)


def fd_data(w, **kw):
    base = {
        "bank": "Test Bank",
        "member_id": str(w.mem.id),
        "principal": "100000",
        "interest_rate": "0.07",
        "compounding": "annual",
        "start_date": (TODAY - timedelta(days=365)).isoformat(),
        "maturity_date": (TODAY + timedelta(days=365)).isoformat(),
    }
    return {**base, **kw}


def test_fd_accrues_and_is_valued_on_its_dates(w):
    fd = FDService(w.db, w.fam.id).create(fd_data(w))
    assert fd["state"] == "ACTIVE"
    assert D(fd["value_today"]) == D("107000.00")  # one year at 7 % a year
    assert D(fd["maturity_value"]) == D("114490.00")
    assert D(fd["interest_so_far"]) == D("7000.00")


def test_stated_maturity_amount_beats_the_nominal_rate(w):
    d = fd_data(
        w,
        maturity_amount="120000",
        start_date=TODAY.isoformat(),
        maturity_date=(TODAY + timedelta(days=730)).isoformat(),
    )
    fd = FDService(w.db, w.fam.id).create(d)
    assert D(fd["maturity_value"]) == D("120000.00")


def test_matured_fd_stops_growing_until_closed(w):
    s = FDService(w.db, w.fam.id)
    fd = s.create(
        fd_data(
            w,
            start_date=(TODAY - timedelta(days=800)).isoformat(),
            maturity_date=(TODAY - timedelta(days=70)).isoformat(),
        )
    )
    assert fd["state"] == "MATURED" and fd["value_today"] == fd["maturity_value"]
    assert s.list_deposits()["totals"]["matured_not_closed"] == 1
    closed = s.close(fd["id"], {"closed_amount": "114000"})
    assert closed["state"] == "CLOSED"
    assert s.list_deposits()["totals"]["count"] == 0
    assert len(s.list_deposits(include_closed=True)["items"]) == 1
    with pytest.raises(ServiceError) as e:
        s.update(fd["id"], {"bank": "X"})
    assert e.value.status == 409


def test_fd_validation(w):
    s = FDService(w.db, w.fam.id)
    bad = [
        {"principal": "0"},
        {"interest_rate": "1.5"},
        {"compounding": "daily"},
        {"maturity_date": (TODAY - timedelta(days=400)).isoformat()},
        {"maturity_amount": "50000"},
        {"bank": " "},
        {"goal_id": "00000000-0000-0000-0000-000000000000"},
    ]
    for b in bad:
        with pytest.raises(ServiceError):
            s.create(fd_data(w, **b))


def test_fd_cannot_belong_to_another_familys_member_or_goal(w, db):
    other = Family(name="Other")
    db.add(other)
    db.flush()
    stranger = FamilyMember(family_id=other.id, display_name="Stranger")
    db.add(stranger)
    db.flush()
    with pytest.raises(ServiceError) as e:
        FDService(db, w.fam.id).create(fd_data(w, member_id=str(stranger.id)))
    assert e.value.status == 404
    g = GoalsService(db, other.id).create(
        {
            "name": "Theirs",
            "category": "OTHER",
            "target_amount_today": "1000",
            "target_date": FUTURE,
        }
    )
    with pytest.raises(ServiceError):
        FDService(db, w.fam.id).create(fd_data(w, goal_id=g["id"]))


def test_fd_counts_in_its_goal_and_blocks_archiving(w):
    goal = GoalsService(w.db, w.fam.id).create(
        {"name": "Parents", "kind": "OPEN", "category": "OTHER"}
    )
    s = FDService(w.db, w.fam.id)
    fd = s.create(fd_data(w, goal_id=goal["id"]))
    detail = GoalsService(w.db, w.fam.id).detail(goal["id"])
    assert D(detail["allocated_value"]) == D(fd["value_today"])
    assert D(detail["invested"]) == D("100000.00") and D(detail["gain"]) == D("7000.00")
    assert detail["fixed_deposits"][0]["bank"] == "Test Bank"
    assert [m["asset_class"] for m in detail["mix"]] == ["DEBT"]
    with pytest.raises(ServiceError) as e:
        GoalsService(w.db, w.fam.id).archive(goal["id"])
    assert e.value.code == "GOAL_HAS_FDS"
    s.update(fd["id"], {"goal_id": "GENERAL"})  # back to unassigned
    assert GoalsService(w.db, w.fam.id).detail(goal["id"])["allocated_value"] == "0.00"
    GoalsService(w.db, w.fam.id).archive(goal["id"])


def test_projection_includes_fd_and_orders_scenarios(w):
    g = w.goal("Education", planned_monthly_sip="5000")
    FDService(w.db, w.fam.id).create(fd_data(w, goal_id=g["id"]))
    p = ProjectionService(w.db, w.fam.id).goal_projection(g["id"])
    assert D(p["of_which_fixed_deposits"]) == D("107000.00")
    c, b, o = (p["scenarios"][k] for k in ("CONSERVATIVE", "BASE", "OPTIMISTIC"))
    assert D(c["projected_corpus"]) <= D(b["projected_corpus"]) <= D(o["projected_corpus"])
    assert D(c["required_sip"]) >= D(b["required_sip"]) >= D(o["required_sip"])
    assert p["monthly_sip"] == "5000.00" and p["months_left"] >= 119
    # the deposit grows at its own rate in every scenario
    assert (
        p["assumptions"]["BASE"]["fixed_deposit_fv"]
        == p["assumptions"]["OPTIMISTIC"]["fixed_deposit_fv"]
    )


def test_what_if_sip_does_not_change_the_saved_plan(w):
    g = w.goal("Home", planned_monthly_sip="1000")
    ps = ProjectionService(w.db, w.fam.id)
    base = ps.goal_projection(g["id"])
    more = ps.goal_projection(g["id"], monthly_sip="20000")
    assert more["sip_is_what_if"] and D(more["scenarios"]["BASE"]["projected_corpus"]) > D(
        base["scenarios"]["BASE"]["projected_corpus"]
    )
    assert ps.goal_projection(g["id"])["monthly_sip"] == "1000.00"


def test_open_bucket_is_not_projected(w):
    b = GoalsService(w.db, w.fam.id).create(
        {"name": "Parents", "kind": "OPEN", "category": "OTHER"}
    )
    with pytest.raises(ServiceError) as e:
        ProjectionService(w.db, w.fam.id).goal_projection(b["id"])
    assert e.value.code == "NOT_DATED"
    assert ProjectionService(w.db, w.fam.id).summary()["count"] == 0


def test_summary_totals_and_snapshot_history_is_immutable(w):
    w.goal("A")
    w.goal("B", target_amount_today="900000")
    ps = ProjectionService(w.db, w.fam.id)
    s = ps.summary()
    assert s["count"] == 2 and sum(s["by_status"].values()) == 2
    assert D(s["totals"]["wealth_gap"]) == sum(
        D(g["scenarios"]["BASE"]["wealth_gap"]) for g in s["goals"]
    )
    first = ps.snapshot()
    assert first["saved"] == 6 and first["skipped_identical"] == 0
    again = ps.snapshot()  # nothing changed: no duplicate rows
    assert again["saved"] == 0 and again["skipped_identical"] == 6
    gid = s["goals"][0]["goal_id"]
    assert len(ps.history(gid)) == 1
    with pytest.raises(DBAPIError):
        w.db.execute(text("UPDATE goal_projections SET wealth_gap = 0"))
    w.db.rollback()
    with pytest.raises(DBAPIError):
        w.db.execute(text("DELETE FROM goal_projections"))
    w.db.rollback()


def test_scenario_defaults_are_validated_and_saved(w):
    ps = ProjectionService(w.db, w.fam.id)
    assert ps.settings()["is_default"] and ps.settings()["scenarios"]["BASE"]["return"] == "0.10"
    with pytest.raises(ServiceError):
        ps.set_settings({"scenarios": {"BASE": {"return": "0.30"}}})  # base above optimistic
    with pytest.raises(ServiceError):
        ps.set_settings({"scenarios": {"BASE": {"return": "abc"}}})
    out = ps.set_settings({"scenarios": {"BASE": {"return": "0.09", "inflation_offset": "0"}}})
    assert out["scenarios"]["BASE"]["return"] == "0.09" and not out["is_default"]
    g = w.goal("X")
    assert ps.goal_projection(g["id"])["assumptions"]["BASE"]["return"] == "0.09"


def test_goal_level_return_overrides_the_family_default(w):
    g = w.goal("Y", expected_return_base="0.15")
    assert (
        ProjectionService(w.db, w.fam.id).goal_projection(g["id"])["assumptions"]["BASE"]["return"]
        == "0.150000"
    )


# ------------------------------------------------------------------ calculator
def test_calculator_fd_matches_hand_calculation():
    r = calculate(
        {"mode": "FD", "amount": "100000", "rate": "7", "years": "1", "compounding": "annual"}
    )
    assert r["primary"]["maturity_value"] == "107000.00" and r["primary"]["gain"] == "7000.00"
    q = calculate(
        {"mode": "FD", "amount": "100000", "rate": "7", "years": "1", "compounding": "quarterly"}
    )
    assert q["primary"]["maturity_value"] == "107185.90"


def test_calculator_sip_lump_and_compare():
    s = calculate(
        {"mode": "SIP", "amount": "10000", "rate": "12", "years": "10", "compare_rate": "7"}
    )
    assert (
        s["primary"]["maturity_value"] == "2219300.41" and s["primary"]["invested"] == "1200000.00"
    )
    assert D(s["compare"]["maturity_value"]) < D(s["primary"]["maturity_value"])
    assert D(s["difference"]) < 0 and s["path"][-1]["year"] == 10
    lump = calculate(
        {"mode": "LUMPSUM", "amount": "500000", "rate": "12", "years": "10", "inflation": "6"}
    )
    assert lump["primary"]["maturity_value"] == "1552924.10" and D(
        lump["primary"]["in_todays_money"]
    ) < D("1552924.10")


def test_calculator_needed_sip_and_bad_input():
    r = calculate(
        {"mode": "LUMPSUM", "amount": "500000", "rate": "12", "years": "10", "target": "8954238.48"}
    )
    assert D(r["needed_monthly_sip"]) > 0
    for bad in (
        {"mode": "X", "amount": "1", "rate": "1", "years": "1"},
        {"mode": "SIP", "amount": "-5", "rate": "1", "years": "1"},
        {"mode": "SIP", "amount": "5", "rate": "1", "years": "0"},
        {"mode": "SIP", "amount": "x", "rate": "1", "years": "1"},
    ):
        with pytest.raises(ServiceError):
            calculate(bad)


# ------------------------------------------------------------------ dashboard overview
def test_overview_combines_funds_and_fixed_deposits(w):
    from app.services.overview import overview

    h = w.holding()
    w.run_import([w.txn(h, date(2024, 1, 1), "PURCHASE", "100", "10000")])
    FDService(w.db, w.fam.id).create(fd_data(w))
    o = overview(w.db, w.fam.id)
    assert o["fixed_deposits"]["count"] == 1 and o["fixed_deposits"]["value"] == "107000.00"
    assert o["fixed_deposits"]["interest_so_far"] == "7000.00"
    assert o["total"]["fixed_deposits_pct"] is not None
    assert D(o["total"]["value"]) == D(o["mutual_funds"]["value"]) + D("107000.00")
    assert D(o["total"]["invested"]) == D(o["mutual_funds"]["invested"]) + D("100000.00")
    assert "FIXED_DEPOSIT" in [a["name"] for a in o["allocation"]]
    assert sum(D(a["share_pct"]) for a in o["allocation"]) in (D("100.00"), D("99.99"), D("100.01"))
    assert (
        o["by_member"][0]["fixed_deposits"] == "107000.00"
        and o["fixed_deposits"]["next_maturities"][0]["name"] == "Test Bank"
    )


def test_overview_without_fixed_deposits_has_no_fd_slice(w):
    from app.services.overview import overview

    o = overview(w.db, w.fam.id)
    assert o["fixed_deposits"]["count"] == 0 and "FIXED_DEPOSIT" not in [
        a["name"] for a in o["allocation"]
    ]


def test_member_limited_overview_counts_only_their_deposits(w, db):
    from app.services.overview import overview

    other = FamilyMember(family_id=w.fam.id, display_name="Other")
    db.add(other)
    db.flush()
    s = FDService(db, w.fam.id)
    s.create(fd_data(w))
    s.create(fd_data(w, member_id=str(other.id), principal="50000"))
    assert overview(db, w.fam.id)["fixed_deposits"]["count"] == 2
    mine = overview(db, w.fam.id, frozenset({other.id}))
    assert (
        mine["fixed_deposits"]["count"] == 1 and mine["fixed_deposits"]["principal"] == "50000.00"
    )
    assert [m["name"] for m in mine["by_member"]] == ["Other"]


def test_overview_carries_yearly_rates_beside_the_absolute_gain(w):
    from app.services.overview import overview

    empty = overview(w.db, w.fam.id)
    assert empty["mutual_funds"]["xirr_pct"] is None
    assert empty["fixed_deposits"]["avg_effective_rate_pct"] is None
    FDService(w.db, w.fam.id).create(fd_data(w))
    o = overview(w.db, w.fam.id)
    rate = D(o["fixed_deposits"]["avg_effective_rate_pct"])
    assert D("5") < rate < D("12")  # a single deposit: its own effective rate
    assert o["total"]["gain_pct"] is not None  # absolute gain is still reported separately
