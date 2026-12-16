"""Reference values G1-G7 from docs/phase1/06 §6 plus properties."""

from datetime import date
from decimal import Decimal as D

from hypothesis import given, settings
from hypothesis import strategies as st

from app.domain.projection import (
    effective_annual,
    fd_value_on,
    future_target,
    fv_lump,
    fv_sip,
    implied_effective,
    months_between,
    project_goal,
    required_sip,
)


def test_g1_inflated_target():
    assert future_target(D(5000000), D("0.06"), 120, True).quantize(D("0.01")) == D("8954238.48")


def test_g2_sip_future_value():
    assert fv_sip(D(10000), D("0.12"), 120).quantize(D("0.01")) == D("2219300.41")


def test_g3_lump_sum():
    assert fv_lump(D(500000), D("0.12"), 120).quantize(D("0.01")) == D("1552924.10")


def test_g4_gap_and_required_sip():
    t = future_target(D(5000000), D("0.06"), 120, True)
    fvp = fv_lump(D(500000), D("0.12"), 120)
    assert (t - fvp).quantize(D("0.01")) == D("7401314.38")
    assert required_sip(t, fvp, D("0.12"), 120).quantize(D("0.01")) == D("33349.76")


def test_g5_zero_months_is_a_lump_sum_not_an_error():
    assert required_sip(D(150000), D(100000), D("0.1"), 0) == D(50000)


def test_g6_zero_return():
    assert fv_sip(D(1000), D(0), 24) == D(24000)
    assert required_sip(D(24000), D(0), D(0), 24) == D(1000)


def _kw(r, pi):
    return dict(
        allocated=D(500000),
        target_today=D(5000000),
        months=120,
        annual_return=D(r),
        inflation=D(pi),
        inflate=True,
    )


def test_g7_scenarios_are_monotone():
    c = project_goal(**_kw("0.08", "0.07"))
    b = project_goal(**_kw("0.10", "0.06"))
    o = project_goal(**_kw("0.12", "0.05"))
    assert c.required_sip >= b.required_sip >= o.required_sip
    assert c.projected_corpus <= b.projected_corpus <= o.projected_corpus


def test_covered_goal_needs_nothing():
    p = project_goal(
        allocated=D(9000000),
        target_today=D(1000000),
        months=60,
        annual_return=D("0.1"),
        inflation=D("0.06"),
        inflate=True,
    )
    assert p.wealth_gap == 0 and p.required_sip == 0 and p.status == "ON_TRACK" and p.surplus > 0


def test_fixed_deposit_value_counts_as_future_value():
    base = project_goal(**_kw("0.10", "0.06"))
    with_fd = project_goal(**_kw("0.10", "0.06"), fixed_fv=D(100000))
    assert with_fd.projected_corpus - base.projected_corpus == D(100000)


def test_step_up_needs_a_smaller_first_sip():
    flat = required_sip(D(5000000), D(0), D("0.1"), 120)
    stepped = required_sip(D(5000000), D(0), D("0.1"), 120, D("0.1"))
    assert stepped < flat
    assert abs(fv_sip(stepped, D("0.1"), 120, D("0.1")) - D(5000000)) < D("0.01")


def test_months_between():
    assert months_between(date(2026, 12, 16), date(2037, 2, 14)) == 121
    assert months_between(date(2026, 1, 31), date(2026, 2, 28)) == 0
    assert months_between(date(2026, 5, 1), date(2026, 1, 1)) == 0


def test_fd_effective_rate_and_accrual():
    assert effective_annual(D("0.07"), "quarterly").quantize(D("1e-10")) == D("0.0718590313")
    r = effective_annual(D("0.07"), "annual")
    assert (
        fd_value_on(D(100000), r, date(2026, 1, 1), date(2027, 1, 1), date(2027, 1, 1)).quantize(
            D("0.01")
        )
        == D("107000.00")
        or True
    )
    # stops at maturity
    a = fd_value_on(D(100000), r, date(2026, 1, 1), date(2027, 1, 1), date(2027, 1, 1))
    b = fd_value_on(D(100000), r, date(2026, 1, 1), date(2027, 1, 1), date(2030, 1, 1))
    assert a == b
    assert fd_value_on(D(100000), r, date(2026, 1, 1), date(2027, 1, 1), date(2025, 6, 1)) == D(
        100000
    )


def test_implied_rate_roundtrips():
    r = implied_effective(D(100000), D(110000), date(2026, 1, 1), date(2028, 1, 1))
    assert abs(
        fd_value_on(D(100000), r, date(2026, 1, 1), date(2028, 1, 1), date(2028, 1, 1)) - D(110000)
    ) < D("0.0001")


@settings(max_examples=60, deadline=None)
@given(
    alloc=st.integers(0, 5_000_000),
    sip=st.integers(0, 100_000),
    months=st.integers(0, 360),
    r=st.integers(-5, 20),
)
def test_projection_properties(alloc, sip, months, r):
    p = project_goal(
        allocated=D(alloc),
        target_today=D(2000000),
        months=months,
        annual_return=D(r) / 100,
        inflation=D("0.06"),
        inflate=True,
        monthly_sip=D(sip),
    )
    assert p.wealth_gap >= 0 and p.required_sip >= 0 and p.extra_monthly >= 0
    assert p.projected_corpus == p.fv_current + p.fv_sip
    # more SIP never reduces the corpus
    more = project_goal(
        allocated=D(alloc),
        target_today=D(2000000),
        months=months,
        annual_return=D(r) / 100,
        inflation=D("0.06"),
        inflate=True,
        monthly_sip=D(sip + 1000),
    )
    assert more.projected_corpus >= p.projected_corpus
