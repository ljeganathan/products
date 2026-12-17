"""SIP inference and tracking: pure rules, then the service on a synthetic family."""

from datetime import date
from decimal import Decimal as D

import pytest

from app.core.errors import ServiceError
from app.domain.sip import due_date, infer, missed_months, month_key, next_due, parse_instalment
from app.models.foundation import Family, FamilyMember
from app.services.sip_service import SipService
from tests.test_allocation_service import World


def monthly(
    start: date, n: int, amount="5000", day=None, desc="SIP Purchase - Instalment No - {i}/60"
):
    out, y, m = [], start.year, start.month
    for i in range(1, n + 1):
        out.append((due_date(y, m, day or start.day), D(amount), desc.format(i=i)))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def test_parse_instalment_patterns():
    assert parse_instalment("SIP Purchase-BSE - Instalment No - 45/361 - ARN-1/E1") == (45, 361)
    assert parse_instalment("Sys. Investment (12/60)") == (12, 60)
    assert parse_instalment("Systematic Investment (3)") is None
    assert parse_instalment("Instalment No - 70/60") is None  # counter above total is not a counter
    assert parse_instalment(None) is None


def test_infer_monthly_sip():
    r = infer(monthly(date(2025, 1, 5), 8, "5000"))
    assert r.amount == D(5000) and r.day_of_month == 5 and r.instalments_total == 60
    assert r.start_date == date(2025, 1, 5) and r.months_seen == 8 and not r.varying_amount


def test_statement_amount_net_of_stamp_duty_is_rounded_to_the_rupee():
    assert infer(monthly(date(2025, 1, 5), 4, "4999.75")).amount == D(5000)
    assert infer(monthly(date(2025, 1, 5), 4, "999.95")).amount == D(1000)
    assert infer(monthly(date(2025, 1, 5), 4, "5012.40")).amount == D(
        "5012.40"
    )  # a real odd amount is kept


def test_a_lone_one_of_one_is_not_the_sip_length():
    rows = monthly(date(2025, 1, 5), 5, "1000", desc="Sys. Investment (1/1)")
    assert infer(rows).instalments_total is None
    mixed = monthly(date(2025, 1, 5), 5, "1000") + [(date(2025, 6, 5), D(1000), "SIP (1/1)")]
    assert infer(mixed).instalments_total == 60


def test_infer_needs_three_months_and_a_monthly_rhythm():
    assert infer(monthly(date(2025, 1, 5), 2)) is None
    quarterly = [(date(2025, m, 5), D(1000), None) for m in (1, 4, 7, 10)]
    assert infer(quarterly) is None
    assert infer([]) is None


def test_infer_uses_latest_amount_and_flags_changes():
    rows = monthly(date(2025, 1, 5), 4, "5000") + monthly(date(2025, 5, 5), 3, "7500")
    r = infer(rows)
    assert r.amount == D(7500) and r.varying_amount


def test_two_instalments_in_one_month_are_added_up():
    rows = monthly(date(2025, 1, 5), 4, "5000") + [(date(2025, 4, 20), D(2000), None)]
    assert infer(rows).amount == D(7000)


def test_due_dates_clamp_to_month_end():
    assert due_date(2026, 2, 31) == date(2026, 2, 28)
    assert next_due(31, date(2026, 1, 31)) == date(2026, 2, 28)
    assert next_due(5, date(2026, 3, 4)) == date(2026, 3, 5)
    assert next_due(5, date(2026, 3, 5)) == date(2026, 4, 5)
    assert next_due(10, date(2026, 12, 20)) == date(2027, 1, 10)


def test_missed_months_with_grace():
    paid = {(2026, 1), (2026, 2), (2026, 4)}
    assert missed_months(date(2026, 1, 5), date(2026, 4, 30), 5, paid) == [(2026, 3)]
    # April instalment is only a few days late: not missed yet
    assert (
        missed_months(date(2026, 1, 5), date(2026, 4, 9), 5, {(2026, 1), (2026, 2), (2026, 3)})
        == []
    )
    assert month_key(date(2026, 4, 9)) == (2026, 4)


# ------------------------------------------------------------------ service
@pytest.fixture
def w(db):
    return World(db)


def add_sips(w, h, rows):
    for d, a, desc in rows:
        t = w.txn(h, d, "SIP_PURCHASE", "10", str(a))
        t.original_description = desc


def months_ago(n):
    t = date.today().replace(day=5)
    y, m = t.year, t.month - n
    while m < 1:
        y, m = y - 1, m + 12
    return date(y, m, 5)


def test_refresh_creates_one_schedule_and_is_repeatable(w):
    h = w.holding()
    add_sips(w, h, monthly(months_ago(7), 8, "5000"))
    h2 = w.holding()
    add_sips(w, h2, monthly(months_ago(1), 2, "1000"))  # too few: no schedule
    w.db.commit()
    s = SipService(w.db, w.fam.id)
    r = s.refresh()
    assert r["created"] == 1 and r["too_few_instalments"] == 1
    again = s.refresh()
    assert again["created"] == 0 and again["updated"] == 1
    items = s.list_schedules()["items"]
    assert len(items) == 1
    i = items[0]
    assert (
        i["state"] == "ON_TRACK"
        and i["amount"] == "5000.00"
        and i["instalments_paid"] == 8
        and i["instalments_total"] == 60
        and i["instalments_left"] == 52
    )
    assert i["next_due"] and i["days_to_next"] >= 0 and i["missed_months"] == []


def test_stopped_sip_is_ended_by_inference_and_resumes(w):
    h = w.holding()
    add_sips(w, h, monthly(months_ago(12), 6, "2000"))  # last instalment ~6 months ago
    w.db.commit()
    s = SipService(w.db, w.fam.id)
    s.refresh()
    assert s.list_schedules()["items"][0]["state"] == "ENDED"
    assert s.list_schedules(include_ended=False)["items"] == []
    add_sips(w, h, monthly(months_ago(1), 2, "2000"))  # instalments resume
    w.db.commit()
    s.refresh()
    assert s.list_schedules()["items"][0]["status"] == "ACTIVE"


def test_missed_instalment_shows_up(w):
    h = w.holding()
    rows = monthly(months_ago(6), 7, "3000")
    del rows[3]  # a month is missing
    add_sips(w, h, rows)
    w.db.commit()
    s = SipService(w.db, w.fam.id)
    s.refresh()
    i = s.list_schedules()["items"][0]
    assert i["state"] == "MISSED" and len(i["missed_months"]) == 1
    assert s.list_schedules()["totals"]["with_missed"] == 1


def test_edited_schedule_is_not_overwritten_by_inference(w):
    h = w.holding()
    add_sips(w, h, monthly(months_ago(5), 6, "5000"))
    w.db.commit()
    s = SipService(w.db, w.fam.id)
    s.refresh()
    sid = s.list_schedules()["items"][0]["id"]
    s.update(sid, {"amount": "6000", "status": "PAUSED"})
    r = s.refresh()
    assert r["left_alone_because_edited"] == 1
    i = s.list_schedules()["items"][0]
    assert i["amount"] == "6000.00" and i["status"] == "PAUSED" and i["edited"]
    assert s.upcoming()["items"] == []  # paused: nothing due


def test_upcoming_lists_due_dates_and_total(w):
    h = w.holding()
    add_sips(w, h, monthly(months_ago(5), 6, "5000"))
    w.db.commit()
    s = SipService(w.db, w.fam.id)
    s.refresh()
    u = s.upcoming(days=70)
    assert len(u["items"]) >= 2 and D(u["total"]) == D(5000) * len(u["items"])
    assert all(date.fromisoformat(r["date"]) >= date.today() for r in u["items"])


def test_completed_sip_is_marked_and_not_due(w):
    h = w.holding()
    add_sips(w, h, monthly(months_ago(5), 6, "5000", desc="Sys. Investment ({i}/6)"))
    w.db.commit()
    s = SipService(w.db, w.fam.id)
    s.refresh()
    i = s.list_schedules()["items"][0]
    assert i["state"] == "COMPLETED" and i["next_due"] is None and s.upcoming()["items"] == []


def test_manual_sip_validation_and_scope(w, db):
    h = w.holding()
    s = SipService(w.db, w.fam.id)
    ok = s.create(
        {
            "holding_id": str(h.id),
            "amount": "2500",
            "day_of_month": 10,
            "start_date": date.today().isoformat(),
        }
    )
    assert ok["id"]
    for bad in (
        {"amount": "0"},
        {"day_of_month": 40},
        {"start_date": "nope"},
        {"end_date": "2000-01-01"},
        {"holding_id": "x"},
    ):
        data = {
            "holding_id": str(h.id),
            "amount": "2500",
            "day_of_month": 10,
            "start_date": date.today().isoformat(),
            **bad,
        }
        with pytest.raises((ServiceError, ValueError)):
            s.create(data)
    # a member-scoped caller cannot see or touch another member's schedule
    other = FamilyMember(family_id=w.fam.id, display_name="Other")
    db.add(other)
    db.flush()
    scoped = SipService(db, w.fam.id, members=frozenset({other.id}))
    assert scoped.list_schedules()["items"] == []
    with pytest.raises(ServiceError):
        scoped.update(ok["id"], {"amount": "1"})
    # and another family cannot either
    f2 = Family(name="F2")
    db.add(f2)
    db.flush()
    with pytest.raises(ServiceError):
        SipService(db, f2.id).update(ok["id"], {"amount": "1"})


def test_monthly_sip_is_split_by_goal_with_rupee_amounts(w):
    h = w.holding()
    add_sips(w, h, monthly(months_ago(7), 8, "5000"))
    w.db.commit()
    from app.services.allocation_service import AllocationService

    edu, ret = w.goal("Edu")["id"], w.goal("Ret")["id"]
    AllocationService(w.db, w.fam.id).set_split_rule(
        h.id,
        [
            {"bucket": "GOAL", "goal_id": edu, "percent": "40"},
            {"bucket": "GOAL", "goal_id": ret, "percent": "30"},
            {"bucket": "GENERAL", "percent": "30"},
        ],
    )
    SipService(w.db, w.fam.id).refresh()
    t = SipService(w.db, w.fam.id).list_schedules()["totals"]
    got = {r["name"]: (r["monthly"], r["goal_id"]) for r in t["by_goal"]}
    assert got["Edu"] == ("2000.00", edu) and got["Ret"] == ("1500.00", ret)
    assert got["General"] == ("1500.00", None)
    assert sum(D(r["monthly"]) for r in t["by_goal"]) == D(t["monthly_outflow"])


def test_unsplit_sip_counts_as_general(w):
    h = w.holding()
    add_sips(w, h, monthly(months_ago(7), 8, "5000"))
    w.db.commit()
    SipService(w.db, w.fam.id).refresh()
    t = SipService(w.db, w.fam.id).list_schedules()["totals"]
    assert [(r["name"], r["monthly"]) for r in t["by_goal"]] == [("General", "5000.00")]
