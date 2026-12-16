# Phase 5 – Analytics (returns, FD-style view, FD comparison)

Status: complete, awaiting review.

## Built
* `domain/finance/` (pure, Decimal): XIRR (Actual/365, bisection, root re-verified in Decimal), CAGR, FD effective rate and FD replay value, FIFO lots (realised/unrealised, financial year), HHI.
* `services/analytics.py`: any scope (family / member / holding / scheme / platform), cash-flow signs per doc 06 §2 (paired switches internal; a switch leg whose partner is outside the scope counts as money in/out).
* Endpoints: `/analytics/returns-summary`, `/fd-comparison`, `/holdings`, `/trailing`, `/concentration`, `/realised`.
* UI: Portfolio Analytics with five tabs. The FD tab has an editable rate and compounding (saved in the browser), a plain-language verdict, a side-by-side card, and a chart.
* NAV: `POST /nav/update {kind:"BACKFILL", deep:true}` loads 5 years of history (needed for 3Y/5Y trailing returns). Server start now marks interrupted NAV jobs as failed.

## Verification
* All spec reference values pass: X1-X4, C1, F1-F5, R1, plus a randomized cross-check of XIRR against `scipy.optimize.brentq` (property test).
* Service tests on a synthetic ledger reproduce F2 end-to-end, FIFO R1, internal vs external switch handling, input validation.
* Real data: FIFO cost from the ledger matches the statement's Invested Value on every open holding within 0.005% (the statement includes stamp duty, transaction rows do not).

## Limits and decisions
* "Effective annual rate" is XIRR. For holdings under a year it is flagged as not meaningful.
* Cost-vs-statement tolerance is max(Rs 1, 0.02%) because of stamp duty; the design's flat Rs 1 would flag everything.
* Trailing returns are NAV-to-NAV (the fund's return, not yours). IDCW options are flagged because payouts are not in NAV.
* Benchmarks, goal/platform analytics screens and SIP performance are not built (benchmark deferred by you; goals Phase 6; SIP Phase 8). Platform scope is available in the API.
* Not modelled: FD interest tax, exit loads, taxes on mutual funds.
