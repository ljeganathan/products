# 06 – Financial Calculation Specifications

Estimates are **not guarantees**. Every function lives in `domain/finance/`, is pure, takes `Decimal`/`date`, and has `ENGINE_VERSION`. Reference values below were computed independently (arbitrary-precision Python `Decimal`, separate from the production code path) and are the first acceptance tests for Phase 5/7. Tolerances: money ±₹0.01, rates ±1e-8.

## 1. Conventions
* Day count **Actual/365** for XIRR (same as Excel `XIRR`).
* `as_of` date = valuation date; NAV used = latest NAV with `nav_date ≤ as_of`; if older than 3 business days → result flagged `stale_nav`.
* Annual rate `R` is an **effective annual** rate. Monthly rate `i = (1+R)^(1/12) − 1` (not `R/12`).
* SIPs assumed invested at **end of each month** (ordinary annuity); a setting allows start-of-month (annuity due: multiply FV by `(1+i)`).
* Units × NAV rounded to paise (`ROUND_HALF_EVEN`) only when persisting/presenting.

## 2. Cash-flow signs (investor perspective)
| Transaction | Sign | In portfolio/member/family XIRR? | In scheme-level XIRR? |
|---|---|---|---|
| Purchase, SIP, lump-sum | **−** amount | yes | yes |
| Redemption, SWP | **+** amount | yes | yes |
| Dividend payout | **+** | yes | yes |
| Dividend reinvest, bonus | no cash flow; units added | no (non-cash) | no |
| Switch out/in (paired, intra-family) | internal transfer | **excluded** (net ≈ 0 at portfolio level; the small amount difference is a real cost and is booked as a cost) | out = **+**, in = **−** at gross amount |
| Unpaired switch leg | treated as external flow + warning | yes | yes |
| Non-financial | none | no | no |
| Terminal value | **+** market value at `as_of` (or 0 for exited) | yes | yes |

XIRR must **not** be computed from "invested amount vs current value" when dated flows exist; if flows are missing for a holding, the API returns `xirr: null` with reason, never a substitute.

## 3. XIRR
Solve `r` in `Σ CFᵢ / (1+r)^((dᵢ − d₀)/365) = 0`.
* Solver: Brent's method on `[-0.9999, 100]` (float64), then **re-evaluate NPV in Decimal** at the root to verify |NPV| < ₹0.01; fall back to bisection if Brent fails.
* Undefined (returns `null` + reason) when: fewer than 2 flows, all flows same sign, or no sign change in the bracket.
* Same-date flows are summed. Flows after `as_of` ignored.
* Holding period < 365 days: also return `annualised: false` and show absolute return as the headline (annualising short periods misleads).
* **Reference tests**
  | # | Flows | Expected XIRR |
  |---|---|---|
  | X1 | −1000 on 2020-01-01; +1100 on 2021-01-01 (366 days, leap year) | **0.0997135859** (9.97136 %, *not* 10 %) |
  | X2 | −10000 on 2023-01-01; −10000 on 2023-07-01; +21500 on 2024-01-01 | **0.1005269301** |
  | X3 | single flow / all negative | `null`, reason `NO_SIGN_CHANGE` |
  | X4 | −1000 → +0 terminal (total loss) | −1.0 (−100 %) handled without exception |
  | X5 | Cross-check each of X1–X2 against `scipy.optimize.brentq` and spreadsheet XIRR in the test file |  |

## 4. CAGR and absolute return
* `CAGR = (End / Start)^(1/years) − 1` with `years = days/365` for dated inputs; defined only for a single start and end value with no interim flows (e.g. NAV CAGR, benchmark CAGR). Not used for portfolios with SIPs (XIRR is).
  * **C1**: 100,000 → 200,000 with `years = 5` exactly → **0.1486983550**. (Dated variant test: use start/end dates exactly 1825 days apart.)
* Absolute return = `(Market value + Σ redemption/dividend proceeds − Σ purchases) / Σ purchases`.
* Unrealised P/L = `Market value − cost of remaining lots`.
* Realised P/L = `Σ (proceeds − FIFO cost of units sold)`.
  * **R1**: buy 100 @10, buy 100 @12, sell 150 @15 → cost 100·10 + 50·12 = 1600, proceeds 2250, realised **650**; remaining lot 50 units @12 (cost 600).
* Switch for P/L: switch-out is a disposal at the switch-out gross amount; switch-in opens a lot at the switch-in gross amount (matches how tax treats it).
* Reported (MF Central) `Invested Value` is stored and **compared** with our lot-based cost; differences > ₹1 are flagged `COST_VS_REPORTED`.

## 5. Valuation and allocation analytics
* Holding value = `units × NAV(as_of)`; family value = Σ holding values (**never** Σ goal allocations — virtual allocations cannot add value).
* Goal allocated value = Σ over holdings `goal_units × NAV`.
* Historical valuation: for each date, units on date (ledger replay) × NAV on/before date; stored daily in `holdings_snapshots` and recomputable.
* Allocation shares: by AMC, member, **our** asset class (EQUITY/DEBT/HYBRID/GOLD/OTHER from AMFI category, not the workbook `Category`).
* Concentration: weights `wᵢ`; HHI = `Σ wᵢ²` (0–1); top-1/top-5 weight; flag any scheme > 25 % and any AMC > 40 % (thresholds configurable).
* SIP performance: XIRR of the SIP-typed flows of a schedule + terminal value of the units those instalments bought (lot-tracked); also instalments paid vs expected, missed-instalment count.
* Benchmark comparison: **replay the same dated cash flows into the benchmark index** (units = CF / index level) and compute the XIRR of that hypothetical; compare with the portfolio's XIRR (PME-style). Also plain period return of the index.

## 6. Goal projection engine
Inputs per goal & scenario: `P` = allocated value today, `T₀` = target in today's money, `n` = whole months to target date (`max(0, …)`), `R` = expected annual return, `π` = inflation, `S` = planned monthly SIP (from planned contributions), `g` = optional annual SIP step-up.

| Quantity | Formula |
|---|---|
| Future target (fixed mode) | `T = T₀` |
| Future target (inflation-adjusted) | `T = T₀ · (1+π)^(n/12)` |
| Monthly rate | `i = (1+R)^(1/12) − 1` |
| FV of current corpus | `FV_P = P · (1+i)^n` |
| FV of planned SIP | `FV_S = S · ((1+i)^n − 1) / i` (if `i = 0`: `S·n`) |
| Projected corpus | `C = FV_P + FV_S` |
| Wealth gap | `G = max(0, T − C)` (surplus reported separately) |
| Required SIP for the *whole* gap from scratch | `S_req = max(0, T − FV_P) · i / ((1+i)^n − 1)` |
| Extra monthly contribution | `S_extra = max(0, S_req − S)` |
| Progress % | `P / T₀` (today) and `C / T` (projected) |

Edge cases: `n = 0` → `S_req = T − P` (lump-sum now), no division by zero; `P ≥ T/(1+i)^n` → `S_req = 0`; negative returns allowed in scenarios; `target_date` in the past → status `OVERDUE`.

Scenarios (placeholders, **to be confirmed by you**; configurable per goal and as family defaults):
| Scenario | Return `R` | Inflation `π` |
|---|---|---|
| Conservative | 8 % | 7 % |
| Base | 10 % | 6 % |
| Optimistic | 12 % | 5 % |

Phase-11 upgrade: per-asset-class returns from the holdings' actual mix, then probabilistic projection.

**Reference tests**
| # | Case | Expected |
|---|---|---|
| G1 | `T₀`=5,000,000, π=6 %, 10 y → inflated target | **8,954,238.48** |
| G2 | S=10,000/month, R=12 % effective, 10 y (n=120), end-of-month → `i`=0.9488792935 % | `FV_S` = **2,219,300.41** |
| G3 | P=500,000, R=12 %, 10 y | `FV_P` = **1,552,924.10** |
| G4 | G1 target with G3 corpus → gap `T − FV_P` | **7,401,314.38**; `S_req` = **33,349.76** per month |
| G5 | `n=0`, P=100,000, T₀=150,000 | `S_req` = 50,000.00, no exception |
| G6 | `R=0` | `FV_S = S·n`, `S_req = (T−P)/n` |
| G7 | Same goal, three scenarios | monotone: Conservative `S_req` ≥ Base ≥ Optimistic |

## 7. Allocation arithmetic (invariants as properties)
Property tests (Hypothesis) over random sequences of allocate/transfer/release/purchase/redemption operations, asserting after every step:
1. `Σ goal + general − pending = holding.units` (pending = unresolved debit, see doc 04 §6) (exact decimal equality).
2. No bucket negative.
3. Family value unchanged by any allocation operation (virtual only).
* **A1**: holding 100 units → Child Education 40, Retirement 30, General 30 → sum 100; transfer 10 from Retirement to Education → 50/20/30 → still 100.
* **A2**: redemption of 40 units with General=30 under `GENERAL_FIRST_THEN_PENDING` → General 0, Pending 10, holding 60; history shows policy id; goals untouched until the user resolves.
* **A3–A7** (percentage entry, largest-remainder rounding, proportional redemption, switch mirroring, split-rule SIPs): see 11-goal-split-methods.md. Property: for any split or proportional operation the parts sum **exactly** to the total at 6 dp.

## 7A. "FD-style" gain view (how much am I earning, in FD terms)
A fixed deposit has a promised rate; a mutual fund does not. So the honest FD-equivalent is **what the fund actually earned, expressed as a rate and as rupees**, next to **what the same money would have earned in an FD**. Always pre-tax and before exit load; always labelled *past performance, not a promise*.

For any scope (holding, member/PAN, platform, goal, family) and `as_of`:
| Metric | Definition |
|---|---|
| Invested | Σ purchases (net of nothing else) |
| Current value | units × NAV(as_of) |
| **Gain (₹)** | current value + Σ withdrawals − Σ invested (= unrealised + realised) |
| Gain (%) | gain ÷ invested |
| **Effective annual rate** | XIRR (§3): the FD "interest rate" equivalent, compounding included |
| Holding period | days from first purchase to `as_of`; if < 365 d the rate is shown as *not annualised* and absolute % is the headline |
| Average gain per month / per day | gain ÷ months (days) since first investment. A simple average for intuition only; shown with the caveat that returns are lumpy and SIP money is invested for shorter periods than lump sums |
| Trailing returns | 1M / 3M / 6M / 1Y / 3Y / 5Y NAV point-to-point (CAGR beyond 1 y) per scheme |

**FD comparison (your question).** User sets an FD rate `r` (default 7 %, editable) and compounding (default quarterly, as banks do; alternatives monthly/annual):
* `r_eff = (1 + r/m)^m − 1` (m = compounding periods per year; quarterly m = 4)
* Replay every dated cash flow into a hypothetical FD: each purchase deposits, each redemption withdraws.
  `FD_value(as_of) = Σ deposits_i · (1+r_eff)^((as_of − d_i)/365) − Σ withdrawals_j · (1+r_eff)^((as_of − d_j)/365)`
* `FD_gain = FD_value − (Σ deposits − Σ withdrawals)`; **Excess over FD = Current MF value − FD_value** (positive: the fund beat the FD).
* Paired switch legs are internal and excluded; interim dividends count as withdrawals. Same inputs as XIRR, so the numbers always agree with it: Excess = 0 exactly when XIRR = `r_eff`.
* FD interest tax is not modelled (slab-dependent); a note says so.

Reference tests:
| # | Case | Expected |
|---|---|---|
| F1 | `r`=7 %, quarterly → `r_eff` | **0.0718590313** (7.18590 %) |
| F2 | Deposit 100,000 on 2024-01-01; MF value 112,000 on 2025-01-01 (366 d) | FD_value **107,206.28**, FD gain 7,206.28, MF gain 12,000.00, **excess 4,793.72** |
| F3 | Flows: −100,000 (2024-01-01), −50,000 (2024-07-01), +30,000 withdrawal (2024-10-01); MF value 135,000 on 2025-01-01; same FD | FD_value **128,457.01**, **excess 6,542.99** |
| F4 | Gain 12,000 over 12 months | average gain per month **1,000.00** |
| F5 | XIRR of F2 flows equals `r_eff` ⇒ excess ≈ 0 (consistency property) | within 0.01 |

A standalone **FD / SIP / lump-sum calculator** (what-if, no portfolio data) is added to the Wealth Gap Analyzer in Phase 7 using the same engine: enter amount, rate, tenure, compounding → maturity value and interest; side-by-side with an assumed mutual-fund return.

## 8. Tax (capital gains report, Phase 9 – S)
FIFO lots per holding; holding period from open date; term and rates **config-driven with effective dates** (equity-oriented vs other, as per the rules in force on the sale date). Tax rules change frequently: the rates table ships empty-but-seeded from a reviewed source and the report states "informational, verify with a tax professional". No tax rule is hard-coded in code.
