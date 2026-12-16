"""docs/phase1/06 §7 and docs/phase1/11 reference cases A1-A7 plus properties."""

from decimal import Decimal as D

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.domain.allocation import (
    GENERAL,
    AllocationError,
    Buckets,
    largest_remainder,
    mirror_distribution,
    plan_debit,
    plan_purchase,
    split_by_percent,
)


def test_a3_thirds_sum_exactly_and_tie_goes_to_general():
    r = largest_remainder(D("10"), {GENERAL: D(1), "g1": D(1), "g2": D(1)})
    assert sum(r.values()) == D("10.000000")
    assert r[GENERAL] == D("3.333334") and r["g1"] == r["g2"] == D("3.333333")


def test_a4_proportional_redemption_40_30_30():
    b = Buckets({"edu": D(40), "ret": D(30)}, D(30))
    debits, pend = plan_debit(b, D(20), "PROPORTIONAL")
    assert (debits["edu"], debits["ret"], debits[GENERAL], pend) == (D(8), D(6), D(6), 0)


def test_a5_three_equal_buckets_remove_exactly_one_unit():
    b = Buckets({"a": D(10), "b": D(10)}, D(10))
    debits, _ = plan_debit(b, D(1), "PROPORTIONAL")
    assert sum(debits.values()) == D("1.000000") and debits[GENERAL] == D("0.333334")


def test_a6_switch_destination_mirrors_buckets_20_15_15():
    b = Buckets({"edu": D(40), "ret": D(30)}, D(30))
    debits, pend = plan_debit(b, D(50), "PROPORTIONAL")
    assert {k: str(v) for k, v in debits.items()} == {
        "edu": "20.000000",
        "ret": "15.000000",
        GENERAL: "15.000000",
    }
    assert mirror_distribution(debits, pend, D(50)) == {"edu": D(20), "ret": D(15), GENERAL: D(15)}


def test_a7_split_rule_on_purchase():
    r = plan_purchase(Buckets(), D("12.5"), {"edu": D(40), "ret": D(30), GENERAL: D(30)})
    assert r == {"edu": D("5.0"), "ret": D("3.75"), GENERAL: D("3.75")}


def test_a2_general_first_then_pending_is_an_unresolved_debit():
    b = Buckets({"edu": D(40), "ret": D(30)}, D(30))  # holding 100
    debits, pend = plan_debit(b, D(40), "GENERAL_FIRST_THEN_PENDING")
    assert debits == {GENERAL: D(30)} and pend == D(10)
    b.add(GENERAL, -D(30))
    b.pending += pend
    assert b.goals == {"edu": D(40), "ret": D(30)}  # goals untouched until the user decides
    assert b.holding_units == D(60)  # 100 - 40, and the invariant holds


def test_ask_policy_debits_nothing():
    assert plan_debit(Buckets({"g": D(5)}, D(5)), D(4), "ASK") == ({}, D(4))


def test_named_goal_order_then_pending():
    b = Buckets({"a": D(3), "b": D(10)}, D(1))
    debits, pend = plan_debit(b, D(6), "NAMED_GOAL_ORDER", {"order": ["a", GENERAL]})
    assert debits == {"a": D(3), GENERAL: D(1)} and pend == D(2)


def test_percent_must_add_to_100_and_units_are_6dp():
    with pytest.raises(AllocationError):
        split_by_percent(D(10), {"a": D(60), GENERAL: D(30)})
    with pytest.raises(AllocationError):
        largest_remainder(D("1.0000001"), {"a": D(1)})
    assert split_by_percent(D(100), {"edu": D(40), "ret": D(30), GENERAL: D(30)}) == {
        "edu": D(40),
        "ret": D(30),
        GENERAL: D(30),
    }


amounts = st.integers(1, 10**9).map(lambda m: D(m) / D(10**6))


@given(st.lists(amounts, min_size=1, max_size=7), st.integers(0, 10**6))
@settings(max_examples=150, deadline=None)
def test_property_split_always_sums_exactly(weights, total_m):
    total = D(total_m) / D(10**6)
    w = {f"k{i}": x for i, x in enumerate(weights)}
    if not total:
        return
    parts = largest_remainder(total, w)
    assert sum(parts.values()) == total and all(v >= 0 for v in parts.values())


@given(
    st.lists(amounts, min_size=1, max_size=6),
    st.floats(0.0, 1.0),
    st.sampled_from(["PROPORTIONAL", "GENERAL_FIRST_THEN_PENDING", "ASK"]),
)
@settings(max_examples=150, deadline=None)
def test_property_any_debit_keeps_invariant_and_never_negative(bal, frac, rule):
    b = Buckets({f"g{i}": x for i, x in enumerate(bal[1:])}, bal[0])
    before = b.holding_units
    amount = (before * D(str(round(frac, 6)))).quantize(D("0.000001"))
    debits, pend = plan_debit(b, amount, rule)
    for k, v in debits.items():
        assert 0 < v <= b.get(k)
        b.add(k, -v)
    b.pending += pend
    assert b.holding_units == before - amount
    assert sum(debits.values()) + pend == amount
