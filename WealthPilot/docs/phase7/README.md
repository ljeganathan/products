# Phase 7: Projections, wealth gap, calculator, fixed deposits

## What you can do
1. **Fixed Deposits** (new screen): enter a bank FD by hand (bank, amount, rate, how often interest is added, start and maturity dates, optionally the maturity amount printed on the receipt). Choose the goal or bucket it counts towards, or leave it as General. No account or receipt number is stored.
2. **Wealth Gap Analyzer**, tab *My goals*: for every dated goal, three scenarios (Cautious / Expected / Hopeful) show the amount needed then, the projected corpus, the shortfall, the monthly SIP that would close it and the extra to add each month. A "what if I invest this much" box tries a different SIP without saving anything.
3. Tab *Calculator*: FD, monthly SIP (with yearly step-up) or one-time investment, optional second return to compare, optional inflation (value in today's money), optional goal amount (monthly SIP needed). Uses no portfolio data.
4. Tab *Assumptions*: family default return per scenario and the inflation spread. A goal can still override its own returns.
5. **Save today's projections** keeps a dated, never-edited copy so the gap can be tracked over time.
6. Goal form has a new optional *Monthly SIP you plan for this goal*.

## How fixed deposits count
* Value today = deposit grown at the effective annual rate from the start date, stopping at maturity. If the receipt's maturity amount is entered, the rate is derived from it so the estimate matches the bank.
* A matured deposit keeps its maturity value and is flagged until you **Close** it (paid out, renewed or broken). Closed deposits stay on record but stop counting. A renewal is a new deposit.
* A deposit assigned to a goal adds to that goal's value, invested amount (the deposit) and gain (interest so far), and shows as DEBT in the mix. A goal or bucket cannot be archived while it has active FDs.
* In projections an FD grows at its own rate and is assumed to be renewed at it; the rest of the goal grows at the scenario return.
* Interest is before tax (TDS).

## Maths (docs/phase1/06 §6, tests G1-G7)
Monthly rate `i = (1+R)^(1/12) - 1`; SIPs paid at month end; inflated target `T0 (1+pi)^(n/12)`; `n` is whole months. Required SIP is the gap divided by the value of a one-rupee SIP, so it also works with a yearly step-up. `n = 0` gives a lump sum, no division by zero. All money is Decimal; displayed parts always add up to the total.

Scenario inflation: the goal's own rate is used for Expected; Cautious adds and Hopeful subtracts the spread (default +1 / -1 point). Default returns 8 / 10 / 12 % are **placeholders to confirm**.

## Data and safety
* New tables `fixed_deposits` (audited, editable until closed) and `goal_projections` (append-only, enforced by a database trigger). New nullable column `goal_targets.planned_monthly_sip`. Migrations are additive; no existing rows were changed.
* Tests run on a throwaway database, never the dev database.
* Projections are estimates, labelled as such; open-ended buckets are not projected.

## Tests
156 passing (domain G1-G7 and properties, FD accrual and goal integration, snapshots immutable and de-duplicated, calculator, settings validation).

## Not built
Contribution tracking UI, FD interest payout (non-cumulative) schedules, FD in the dashboard totals, tax on FD interest, SIP management (Phase 8).
