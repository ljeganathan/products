"""Reference values from docs/phase1/06 (computed independently of the production code path)."""

from datetime import date
from decimal import Decimal as D

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from scipy.optimize import brentq

from app.domain.finance.lots import build_lots, concentration, financial_year
from app.domain.finance.returns import cagr, effective_rate, fd_value, xirr


def close(a, b, tol):
    assert abs(a - D(str(b))) <= D(str(tol)), (a, b)


def test_x1_leap_year_is_not_ten_percent():
    r = xirr([(date(2020, 1, 1), D(-1000)), (date(2021, 1, 1), D(1100))])
    close(r.rate, "0.0997135859", "1e-8")


def test_x2_sip_like_flows():
    r = xirr(
        [(date(2023, 1, 1), D(-10000)), (date(2023, 7, 1), D(-10000)), (date(2024, 1, 1), D(21500))]
    )
    close(r.rate, "0.1005269301", "1e-8")


def test_x3_no_sign_change_is_null_with_reason():
    assert xirr([(date(2020, 1, 1), D(-1000))]).reason == "NO_SIGN_CHANGE"
    assert xirr([(date(2020, 1, 1), D(-1000)), (date(2020, 6, 1), D(-5))]).rate is None


def test_x4_total_loss_is_minus_one_without_exception():
    assert xirr([(date(2020, 1, 1), D(-1000)), (date(2021, 1, 1), D(0))]).rate == D(-1)


def test_same_date_flows_are_summed():
    a = xirr(
        [(date(2020, 1, 1), D(-500)), (date(2020, 1, 1), D(-500)), (date(2021, 1, 1), D(1100))]
    )
    b = xirr([(date(2020, 1, 1), D(-1000)), (date(2021, 1, 1), D(1100))])
    assert a.rate == b.rate


@given(
    st.lists(st.tuples(st.integers(0, 1500), st.integers(1000, 200000)), min_size=1, max_size=6),
    st.floats(0.5, 2.0),
)
@settings(max_examples=60, deadline=None)
def test_x5_matches_scipy_brentq(deposits, growth):
    base = date(2020, 1, 1)
    flows = [(date.fromordinal(base.toordinal() + d), D(-amt)) for d, amt in deposits]
    last = max(f[0] for f in flows)
    end = date.fromordinal(last.toordinal() + 400)
    total = sum(-a for _, a in flows)
    flows.append((end, (total * D(str(round(growth, 4)))).quantize(D("0.01"))))
    res = xirr(flows)
    if res.rate is None:
        return
    d0 = min(d for d, _ in flows)
    f = lambda r: sum(float(a) / (1 + r) ** ((d - d0).days / 365) for d, a in flows)  # noqa: E731
    ref = brentq(f, -0.9999, 100, xtol=1e-14)
    assert abs(float(res.rate) - ref) < 1e-8


def test_c1_cagr():
    close(cagr(D(100000), D(200000), 1825), "0.1486983550", "1e-8")
    assert cagr(D(0), D(5), 100) is None


def test_f1_effective_rate():
    close(effective_rate(D("0.07"), 4), "0.0718590313", "1e-9")


def test_f2_fd_value_and_excess():
    r = effective_rate(D("0.07"), 4)
    flows = [(date(2024, 1, 1), D(-100000))]
    fv = fd_value(flows, date(2025, 1, 1), r)
    close(fv, "107206.28", "0.01")
    close(D(112000) - fv, "4793.72", "0.01")  # excess over FD
    close(D(112000) - D(100000), 12000, "0.001")  # MF gain


def test_f3_withdrawal_reduces_fd():
    r = effective_rate(D("0.07"), 4)
    flows = [
        (date(2024, 1, 1), D(-100000)),
        (date(2024, 7, 1), D(-50000)),
        (date(2024, 10, 1), D(30000)),
    ]
    fv = fd_value(flows, date(2025, 1, 1), r)
    close(fv, "128457.01", "0.01")
    close(D(135000) - fv, "6542.99", "0.01")


def test_f4_average_gain_per_month():
    assert D(12000) / (D(365) / 365 * 12) == D(1000)


def test_f5_xirr_equal_to_fd_rate_means_zero_excess():
    r = effective_rate(D("0.07"), 4)
    flows = [(date(2024, 1, 1), D(-100000))]
    mf_value = fd_value(flows, date(2025, 1, 1), r)  # a fund that earned exactly the FD rate
    x = xirr(flows + [(date(2025, 1, 1), mf_value)])
    close(x.rate, r, "1e-8")
    close(mf_value - fd_value(flows, date(2025, 1, 1), r), 0, "0.01")


def test_r1_fifo_realised_and_remaining_lot():
    b = build_lots([
        (date(2024, 1, 1), "PURCHASE", D(100), D(1000)),
        (date(2024, 2, 1), "PURCHASE", D(100), D(1200)),
        (date(2024, 3, 1), "REDEMPTION", D(-150), D(-2250)),
    ])  # fmt: skip
    r = b.realised[0]
    assert (r.cost, r.proceeds, r.gain) == (D(1600), D(2250), D(650))
    assert (b.units, b.cost) == (D(50), D(600))


def test_oversell_is_reported_not_hidden():
    b = build_lots(
        [
            (date(2024, 1, 1), "PURCHASE", D(10), D(100)),
            (date(2024, 2, 1), "REDEMPTION", D(-15), D(-200)),
        ]
    )
    assert b.errors


def test_switch_is_disposal_then_new_lot_and_financial_year():
    b = build_lots([
        (date(2024, 1, 1), "PURCHASE", D(100), D(1000)),
        (date(2025, 3, 31), "SWITCH_OUT", D(-100), D(-1500)),
        (date(2025, 4, 2), "SWITCH_IN", D(50), D(1499)),
    ])  # fmt: skip
    assert b.realised[0].gain == D(500) and b.cost == D(1499)
    assert (
        financial_year(date(2025, 3, 31)) == "FY 2024-25"
        and financial_year(date(2025, 4, 1)) == "FY 2025-26"
    )


def test_concentration_hhi():
    c = concentration([D("0.5"), D("0.3"), D("0.2")])
    assert (c["hhi"], c["top1"], c["top5"]) == (D("0.38"), D("0.5"), D(1))


@pytest.mark.parametrize("m,exp", [(12, "0.0722900"), (1, "0.07")])
def test_compounding_options(m, exp):
    close(effective_rate(D("0.07"), m), exp, "1e-6")
