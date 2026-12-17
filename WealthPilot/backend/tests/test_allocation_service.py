"""Allocation + goals on a synthetic ledger (fake data). The DB's deferred invariant trigger is the
referee: every commit in these tests is validated by it."""

import os
import random
import uuid
from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError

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
from app.services.allocation_service import AllocationService
from app.services.goals_service import GoalsService

FUTURE = (date.today() + timedelta(days=3650)).isoformat()


class World:
    def __init__(self, db):
        self.db = db
        tag = uuid.uuid4().hex[:8]
        self.fam = Family(name=f"F{tag}")
        db.add(self.fam)
        db.flush()
        self.mem = FamilyMember(family_id=self.fam.id, display_name="Tester")
        self.amc = Amc(name=f"AMC {tag}")
        db.add_all([self.mem, self.amc])
        db.flush()
        self.src = db.execute(
            select(InvestmentSource.id).where(InvestmentSource.code == "MANUAL")
        ).scalar_one()
        self.n = 0

    def holding(self) -> Holding:
        self.n += 1
        folio = Folio(
            family_id=self.fam.id,
            member_id=self.mem.id,
            amc_id=self.amc.id,
            folio_enc=b"x" * 30,
            folio_hash=os.urandom(32),
            folio_last4="0001",
        )
        s = MutualFundScheme(
            amc_id=self.amc.id,
            amfi_code=uuid.uuid4().hex[:10],
            name="S",
            display_name=f"Scheme {self.n}",
            plan="DIRECT",
            option="GROWTH",
        )
        self.db.add_all([folio, s])
        self.db.flush()
        h = Holding(
            family_id=self.fam.id,
            member_id=self.mem.id,
            folio_id=folio.id,
            scheme_id=s.id,
            units=D(0),
        )
        self.db.add(h)
        self.db.flush()
        return h

    def txn(self, h, d, typ, units, amount="0"):
        t = Transaction(family_id=self.fam.id, member_id=self.mem.id, holding_id=h.id, txn_date=d, txn_type=typ, units=D(units), gross_amount=D(amount),
                        net_cash_flow=D(0), is_cash_flow=False, source_id=self.src, original_description=typ, raw_payload={}, fingerprint=os.urandom(32), status="ACTIVE")  # fmt: skip
        self.db.add(t)
        self.db.flush()
        return t

    def run_import(self, txns, pairs=None):
        """Mimics ImportService.confirm: allocation first, then the holding.units cache, then commit."""
        svc = AllocationService(self.db, self.fam.id)
        svc.apply_new_transactions(txns, pairs or {})
        for hid in {t.holding_id for t in txns}:
            total = self.db.scalar(
                select(text("COALESCE(SUM(units),0)"))
                .select_from(Transaction)
                .where(Transaction.holding_id == hid, Transaction.status == "ACTIVE")
            )
            self.db.execute(update(Holding).where(Holding.id == hid).values(units=total))
        self.db.commit()
        return svc

    def goal(self, name="Goal", **kw):
        return GoalsService(self.db, self.fam.id).create(
            {
                "name": name,
                "category": "EDUCATION",
                "target_amount_today": "500000",
                "target_date": FUTURE,
                **kw,
            }
        )


@pytest.fixture
def w(db):
    return World(db)


def svc(w):
    return AllocationService(w.db, w.fam.id)


def split(w, h):
    return svc(w).holding_split(h.id)


# ------------------------------------------------------------------ DB guard
def test_db_refuses_a_broken_invariant_at_commit(w):
    h = w.holding()
    w.run_import([w.txn(h, date(2024, 1, 1), "PURCHASE", "100", "1000")])
    w.db.execute(
        text("UPDATE general_allocations SET units = units + 1 WHERE holding_id = :h"), {"h": h.id}
    )
    with pytest.raises(DBAPIError, match="allocation invariant"):
        w.db.commit()
    w.db.rollback()


def test_history_is_append_only(w):
    h = w.holding()
    w.run_import([w.txn(h, date(2024, 1, 1), "PURCHASE", "10", "100")])
    with pytest.raises(DBAPIError, match="append-only"):
        w.db.execute(text("UPDATE goal_allocation_history SET units = 1"))
    w.db.rollback()


# ------------------------------------------------------------------ manual operations
def test_allocate_transfer_release_and_history(w):
    h = w.holding()
    w.run_import([w.txn(h, date(2024, 1, 1), "PURCHASE", "100", "1000")])
    edu, ret = w.goal("Education")["id"], w.goal("Retirement")["id"]
    r = svc(w).move(h.id, "GENERAL", edu, units="40")
    assert r["percent_of_holding"] == "40.0000"
    svc(w).move(h.id, "GENERAL", ret, percent="30")
    svc(w).move(h.id, ret, edu, units="10")  # transfer: 50 / 20 / 30 (spec A1)
    s = split(w, h)
    assert {g["name"]: g["units"] for g in s["goals"]} == {
        "Education": "50.000000",
        "Retirement": "20.000000",
    }
    assert s["general"]["units"] == "30.000000" and s["balanced"]
    svc(w).move(h.id, edu, "GENERAL", units="50")  # release
    assert split(w, h)["general"]["units"] == "80.000000"
    events = [e["event"] for e in svc(w).history(holding_id=h.id)]
    assert (
        events[:4] == ["RELEASE", "TRANSFER", "ALLOCATE", "ALLOCATE"]
        and events[-1] == "AUTO_ON_PURCHASE"
    )


def test_exceeding_available_units_is_refused_with_both_numbers(w):
    h = w.holding()
    w.run_import([w.txn(h, date(2024, 1, 1), "PURCHASE", "30", "300")])
    g = w.goal()["id"]
    with pytest.raises(ServiceError) as e:
        svc(w).move(h.id, "GENERAL", g, units="40")
    assert (
        e.value.code == "ALLOCATION_EXCEEDS_HOLDING"
        and "Requested 40" in e.value.message
        and "30.000000" in e.value.message
    )


def test_bad_amounts_are_rejected(w):
    h = w.holding()
    w.run_import([w.txn(h, date(2024, 1, 1), "PURCHASE", "10", "100")])
    g = w.goal()["id"]
    for kw in (
        {"units": "0"},
        {"units": "-1"},
        {"units": "1.1234567"},
        {"units": "1", "percent": "10"},
        {},
        {"percent": "101"},
    ):
        with pytest.raises(ServiceError) as e:
            svc(w).move(h.id, "GENERAL", g, **kw)
        assert e.value.status == 422


def test_other_familys_holding_is_not_found(w, db):
    other = World(db)
    h = other.holding()
    g = w.goal()["id"]
    with pytest.raises(ServiceError) as e:
        svc(w).move(h.id, "GENERAL", g, units="1")
    assert e.value.code == "HOLDING_NOT_FOUND"


# ------------------------------------------------------------------ automatic effects
def test_a7_split_rule_applies_to_new_units_only(w):
    h = w.holding()
    w.run_import([w.txn(h, date(2024, 1, 1), "PURCHASE", "100", "1000")])
    edu, ret = w.goal("Edu")["id"], w.goal("Ret")["id"]
    svc(w).set_split_rule(
        h.id,
        [
            {"bucket": "GOAL", "goal_id": edu, "percent": "40"},
            {"bucket": "GOAL", "goal_id": ret, "percent": "30"},
            {"bucket": "GENERAL", "percent": "30"},
        ],
    )
    assert split(w, h)["general"]["units"] == "100.000000"  # existing units untouched
    w.run_import([w.txn(h, date(2024, 2, 1), "SIP_PURCHASE", "12.5", "125")])
    s = split(w, h)
    assert {g["name"]: g["units"] for g in s["goals"]} == {
        "Edu": "5.000000",
        "Ret": "3.750000",
    } and s["general"]["units"] == "103.750000"
    assert svc(w).resplit(h.id)["moves"] > 0  # explicit, audited re-split of everything
    s = split(w, h)
    assert {g["name"]: g["units"] for g in s["goals"]} == {
        "Edu": "45.000000",
        "Ret": "33.750000",
    } and s["general"]["units"] == "33.750000"


def test_split_rule_must_add_to_100(w):
    h = w.holding()
    w.run_import([w.txn(h, date(2024, 1, 1), "PURCHASE", "10", "100")])
    g = w.goal()["id"]
    with pytest.raises(ServiceError) as e:
        svc(w).set_split_rule(
            h.id,
            [
                {"bucket": "GOAL", "goal_id": g, "percent": "60"},
                {"bucket": "GENERAL", "percent": "30"},
            ],
        )
    assert e.value.code == "BAD_RULE"


def test_proportional_redemption_a4(w):
    h = w.holding()
    w.run_import([w.txn(h, date(2024, 1, 1), "PURCHASE", "100", "1000")])
    edu, ret = w.goal("Edu")["id"], w.goal("Ret")["id"]
    svc(w).move(h.id, "GENERAL", edu, units="40")
    svc(w).move(h.id, "GENERAL", ret, units="30")
    w.run_import([w.txn(h, date(2024, 3, 1), "REDEMPTION", "-20", "-300")])
    s = split(w, h)
    assert {g["name"]: g["units"] for g in s["goals"]} == {
        "Edu": "32.000000",
        "Ret": "24.000000",
    } and s["general"]["units"] == "24.000000"
    ev = [e for e in svc(w).history(holding_id=h.id) if e["event"] == "AUTO_ON_REDEMPTION"]
    assert len(ev) == 3 and all(e["policy_version"] == 1 for e in ev)  # policy stamped on every row


def test_a2_general_first_creates_pending_and_it_can_be_resolved(w):
    h = w.holding()
    w.run_import([w.txn(h, date(2024, 1, 1), "PURCHASE", "100", "1000")])
    edu, ret = w.goal("Edu")["id"], w.goal("Ret")["id"]
    svc(w).move(h.id, "GENERAL", edu, units="40")
    svc(w).move(h.id, "GENERAL", ret, units="30")
    svc(w).set_policy("GENERAL_FIRST_THEN_PENDING")
    w.run_import([w.txn(h, date(2024, 3, 1), "REDEMPTION", "-40", "-600")])
    s = split(w, h)
    assert (
        s["general"]["units"] == "0.000000"
        and s["pending"]["units"] == "10.000000"
        and s["units"] == "60.000000"
        and s["balanced"]
    )
    assert {g["name"]: g["units"] for g in s["goals"]} == {
        "Edu": "40.000000",
        "Ret": "30.000000",
    }  # goals untouched
    assert len(svc(w).pending_list()) == 1
    with pytest.raises(
        ServiceError
    ):  # cannot assign more than pending, nor from a bucket that lacks the units
        svc(w).resolve_pending(h.id, [{"bucket": "GOAL", "goal_id": edu, "units": "11"}])
    r = svc(w).resolve_pending(
        h.id,
        [
            {"bucket": "GOAL", "goal_id": edu, "units": "6"},
            {"bucket": "GOAL", "goal_id": ret, "units": "4"},
        ],
    )
    assert r["still_pending"] == "0.000000"
    s = split(w, h)
    assert (
        {g["name"]: g["units"] for g in s["goals"]} == {"Edu": "34.000000", "Ret": "26.000000"}
        and s["pending"] is None
        and s["balanced"]
    )


def test_ask_policy_puts_everything_in_pending(w):
    h = w.holding()
    w.run_import([w.txn(h, date(2024, 1, 1), "PURCHASE", "50", "500")])
    svc(w).set_policy("ASK")
    w.run_import([w.txn(h, date(2024, 2, 1), "REDEMPTION", "-5", "-60")])
    s = split(w, h)
    assert (
        s["pending"]["units"] == "5.000000"
        and s["general"]["units"] == "50.000000"
        and s["balanced"]
    )


def test_a6_paired_switch_mirrors_source_buckets(w):
    src, dst = w.holding(), w.holding()
    w.run_import([w.txn(src, date(2024, 1, 1), "PURCHASE", "100", "1000")])
    edu, ret = w.goal("Edu")["id"], w.goal("Ret")["id"]
    svc(w).move(src.id, "GENERAL", edu, units="40")
    svc(w).move(src.id, "GENERAL", ret, units="30")
    out = w.txn(src, date(2024, 3, 1), "SWITCH_OUT", "-50", "-700")
    inn = w.txn(dst, date(2024, 3, 3), "SWITCH_IN", "20", "699")
    inn.units = D("50")
    w.db.flush()
    w.db.add(TransactionLink(out_txn_id=out.id, in_txn_id=inn.id, amount_diff=D(1), lag_days=2))
    w.run_import([out, inn], {out.id: inn.id})
    g = lambda h: {x["name"]: x["units"] for x in split(w, h)["goals"]}  # noqa: E731
    assert (
        g(src) == {"Edu": "20.000000", "Ret": "15.000000"}
        and split(w, src)["general"]["units"] == "15.000000"
    )
    assert (
        g(dst) == {"Edu": "20.000000", "Ret": "15.000000"}
        and split(w, dst)["general"]["units"] == "15.000000"
    )


def test_redemption_beyond_holding_units_is_refused_not_guessed(w):
    h = w.holding()
    t1 = w.txn(h, date(2024, 1, 1), "PURCHASE", "10", "100")
    t2 = w.txn(h, date(2024, 2, 1), "REDEMPTION", "-11", "-120")
    with pytest.raises(ServiceError) as e:
        svc(w).apply_new_transactions([t1, t2], {})
    assert e.value.code == "ALLOCATION_INSUFFICIENT"
    w.db.rollback()


# ------------------------------------------------------------------ rollback
def test_rollback_reverses_unallocated_units_and_blocks_allocated_ones(w):
    h = w.holding()
    t = w.txn(h, date(2024, 1, 1), "PURCHASE", "100", "1000")
    w.run_import([t])
    g = w.goal()["id"]
    svc(w).move(h.id, "GENERAL", g, units="60")
    with pytest.raises(ServiceError) as e:  # General holds only 40 of the 100 this import created
        svc(w).reverse_for_transactions([t.id])
    assert e.value.code == "ROLLBACK_BLOCKED" and e.value.details[0]["scheme"].startswith("Scheme")
    w.db.rollback()
    svc(w).move(h.id, g, "GENERAL", units="60")  # user releases the goal's units
    s2 = svc(w)
    s2.reverse_for_transactions([t.id])
    w.db.execute(
        update(Transaction)
        .where(Transaction.id == t.id)
        .values(status="VOIDED", voided_at=text("now()"))
    )
    w.db.execute(update(Holding).where(Holding.id == h.id).values(units=0))
    w.db.commit()  # deferred trigger approves
    assert split(w, h)["general"]["units"] == "0.000000"
    assert any(e["event"] == "REVERSAL" for e in svc(w).history(holding_id=h.id))


def test_rollback_of_a_batch_that_made_pending_is_blocked_once_resolved(w):
    h = w.holding()
    buy = w.txn(h, date(2024, 1, 1), "PURCHASE", "100", "1000")
    w.run_import([buy])
    g = w.goal()["id"]
    svc(w).move(h.id, "GENERAL", g, units="100")
    svc(w).set_policy("ASK")
    red = w.txn(h, date(2024, 2, 1), "REDEMPTION", "-10", "-120")
    w.run_import([red])
    assert split(w, h)["pending"]["units"] == "10.000000"
    svc(w).resolve_pending(h.id, [{"bucket": "GOAL", "goal_id": g, "units": "10"}])
    with pytest.raises(ServiceError) as e:
        svc(w).reverse_for_transactions([red.id])
    assert e.value.code == "ROLLBACK_BLOCKED"
    w.db.rollback()


def test_legacy_transactions_without_events_roll_back_against_general(w):
    h = w.holding()
    t = w.txn(h, date(2024, 1, 1), "PURCHASE", "25", "250")
    w.db.execute(update(Holding).where(Holding.id == h.id).values(units=25))
    w.db.execute(
        text("INSERT INTO general_allocations (holding_id, units) VALUES (:h, 25)"), {"h": h.id}
    )  # as the migration backfill did
    w.db.commit()
    svc(w).reverse_for_transactions([t.id])
    w.db.execute(update(Holding).where(Holding.id == h.id).values(units=0))
    w.db.commit()
    assert split(w, h)["general"]["units"] == "0.000000"


# ------------------------------------------------------------------ goals
def test_goal_target_edits_are_versioned_and_delete_needs_empty_goal(w):
    h = w.holding()
    w.run_import([w.txn(h, date(2024, 1, 1), "PURCHASE", "10", "100")])
    g = w.goal("Home")
    gs = GoalsService(w.db, w.fam.id)
    out = gs.update(g["id"], {"target_amount_today": "750000"})
    assert (
        out["target"]["amount_today"] == "750000.00"
        and [t["current"] for t in out["target_history"]].count(True) == 1
        and len(out["target_history"]) == 2
    )
    svc(w).move(h.id, "GENERAL", g["id"], units="5")
    with pytest.raises(ServiceError) as e:
        gs.archive(g["id"])
    assert e.value.code == "GOAL_HAS_UNITS"
    svc(w).move(h.id, g["id"], "GENERAL", units="5")
    assert gs.archive(g["id"])["status"] == "ARCHIVED"
    with pytest.raises(ServiceError) as e:  # archived goals do not accept units
        svc(w).move(h.id, "GENERAL", g["id"], units="1")
    assert e.value.code == "GOAL_NOT_ACTIVE"


def test_goal_validation(w):
    gs = GoalsService(w.db, w.fam.id)
    for bad in (
        {"name": " "},
        {"category": "BOAT"},
        {"target_date": date.today().isoformat()},
        {"target_amount_today": "-5"},
        {"inflation_rate": "2"},
    ):
        with pytest.raises(ServiceError):
            gs.create(
                {
                    "name": "X",
                    "category": "HOME",
                    "target_amount_today": "1000",
                    "target_date": FUTURE,
                    **bad,
                }
            )


# ------------------------------------------------------------------ randomised invariant property
@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
def test_random_operation_sequences_never_break_the_invariant(w, seed):
    rnd = random.Random(seed)
    holdings = [w.holding(), w.holding()]
    goals = [w.goal(f"G{i}")["id"] for i in range(3)]
    day = date(2024, 1, 1)
    for h in holdings:
        w.run_import([w.txn(h, day, "PURCHASE", "1000.123456", "10000")])
    for _ in range(60):
        h = rnd.choice(holdings)
        s = split(w, h)
        keys = ["GENERAL", *goals]
        op = rnd.choice(["move", "move", "buy", "sell", "policy"])
        day += timedelta(days=1)
        try:
            if op == "move":
                svc(w).move(
                    h.id,
                    rnd.choice(keys),
                    rnd.choice(keys),
                    units=f"{rnd.randint(1, 300)}.{rnd.randint(0, 999999):06d}",
                )
            elif op == "buy":
                w.run_import(
                    [
                        w.txn(
                            h,
                            day,
                            "PURCHASE",
                            f"{rnd.randint(1, 50)}.{rnd.randint(0, 999999):06d}",
                            "100",
                        )
                    ]
                )
            elif op == "sell":
                amount = min(D(s["units"]) / 3, D(rnd.randint(1, 100)))
                w.run_import(
                    [w.txn(h, day, "REDEMPTION", str(-amount.quantize(D("0.000001"))), "-100")]
                )
            else:
                svc(w).set_policy(rnd.choice(["PROPORTIONAL", "GENERAL_FIRST_THEN_PENDING", "ASK"]))
                if rnd.random() < 0.5 and split(w, h)["pending"]:
                    p = D(split(w, h)["pending"]["units"])
                    g = next((x for x in split(w, h)["goals"] if D(x["units"]) >= p), None)
                    if g:
                        svc(w).resolve_pending(
                            h.id, [{"bucket": "GOAL", "goal_id": g["goal_id"], "units": str(p)}]
                        )
        except ServiceError as e:
            assert e.code in {
                "ALLOCATION_EXCEEDS_HOLDING",
                "SAME_BUCKET",
                "BAD_UNITS",
                "ALLOCATION_INSUFFICIENT",
                "BAD_AMOUNT",
            }, e.code
            w.db.rollback()
        assert svc(w).check_invariants() == []
        for hh in holdings:
            sp = split(w, hh)
            assert sp["balanced"]
            assert D(sp["general"]["units"]) >= 0


# ------------------------------------------------------------------ open-ended buckets
def open_bucket(w, name="Parents", **kw):
    return GoalsService(w.db, w.fam.id).create(
        {"name": name, "kind": "OPEN", "category": "OTHER", **kw}
    )


def test_open_bucket_needs_neither_amount_nor_date(w):
    out = open_bucket(w)
    assert (
        out["kind"] == "OPEN"
        and out["target"]["amount_today"] is None
        and out["target"]["date"] is None
    )
    assert (
        out["progress_pct"] is None
        and out["days_left"] is None
        and out["overdue"] is False
        and out["target_history"] == []
    )


def test_open_bucket_optional_amount_is_versioned_and_removable(w):
    gs = GoalsService(w.db, w.fam.id)
    g = open_bucket(w, target_amount_today="100000")
    assert g["target"]["amount_today"] == "100000.00" and g["target"]["date"] is None
    out = gs.update(g["id"], {"target_amount_today": ""})
    assert (
        out["target"]["amount_today"] is None
        and len(out["target_history"]) == 1
        and not out["target_history"][0]["current"]
    )


def test_open_bucket_rules(w):
    gs = GoalsService(w.db, w.fam.id)
    for bad in (
        {"target_date": FUTURE},
        {"planned_mix": {"EQUITY": "60", "DEBT": "30"}},
        {"planned_mix": {"CRYPTO": "100"}},
    ):
        with pytest.raises(ServiceError):
            open_bucket(w, **bad)
    with pytest.raises(ServiceError):  # kind is fixed once created
        gs.update(open_bucket(w)["id"], {"kind": "TARGET"})
    with pytest.raises(ServiceError):  # a dated goal still needs amount and date
        gs.create({"name": "X", "category": "HOME"})


def test_bucket_takes_units_and_reports_planned_against_actual_mix(w):
    h = w.holding()
    w.run_import([w.txn(h, date(2024, 1, 1), "PURCHASE", "100", "1000")])
    scheme = w.db.get(MutualFundScheme, h.scheme_id)
    scheme.asset_class, scheme.latest_nav, scheme.latest_nav_date = "DEBT", D("10"), date.today()
    w.db.commit()
    g = open_bucket(w, planned_mix={"DEBT": "70", "EQUITY": "30"})
    svc(w).move(h.id, "GENERAL", g["id"], units="40")
    gs = GoalsService(w.db, w.fam.id)
    out = gs.detail(g["id"])
    assert out["allocated_value"] == "400.00" and out["portfolio_share_pct"] == "40.00"
    mix = {
        m["asset_class"]: (m["actual_pct"], m["planned_pct"], m["drift_pct"]) for m in out["mix"]
    }
    assert mix == {"DEBT": ("100.00", "70", "30.00"), "EQUITY": ("0.00", "30", "-30.00")}
    assert (
        out["invested"] is None and out["funds_without_cost"] == 1
    )  # no statement cost: left blank, not guessed
    s = gs.summary()
    assert (
        s["open"] == 1
        and s["dated"] == 0
        and s["target_today"] == "0.00"
        and s["allocated_value"] == "400.00"
    )


def test_goal_shows_a_yearly_return_beside_the_absolute_gain(w):
    from app.models.market import NavHistory

    h = w.holding()
    t = w.txn(h, date.today().replace(year=date.today().year - 2), "PURCHASE", "100", "10000")
    t.is_cash_flow, t.net_cash_flow = True, D(-10000)
    w.run_import([t])
    w.db.add(NavHistory(scheme_id=h.scheme_id, nav_date=date.today(), nav=D("121")))
    w.db.commit()
    edu = w.goal("Edu")["id"]
    svc(w).move(h.id, "GENERAL", edu, percent="100")
    g = GoalsService(w.db, w.fam.id).list_goals()[0]
    # 100 units bought two years ago for 10,000 now worth 12,100: 10% a year
    assert D(g["xirr_pct"]) == pytest.approx(D("10.00"), abs=D("0.1"))
    assert g["member_ids"] == [str(w.mem.id)] and g["holder_names"] == ["Tester"]
    half = w.goal("Half")["id"]
    svc(w).move(h.id, edu, half, percent="50")
    by = {x["name"]: x for x in GoalsService(w.db, w.fam.id).list_goals()}
    assert D(by["Half"]["xirr_pct"]) == pytest.approx(
        D("10.00"), abs=D("0.1")
    )  # same fund, same rate
