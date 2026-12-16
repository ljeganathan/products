# 11 – Splitting one scheme across several goals: percentage vs units

You asked which is better, percentage-wise or unit-wise. Short answer: **store units; let you work in percentages.**

## The three candidate methods
| | A. Units (stored) | B. Percentages (stored) | C. **Hybrid (recommended)** |
|---|---|---|---|
| Source of truth | exact units per goal | % per goal | **units** |
| Invariant `Σ = holding` | exact decimal equality, DB-checkable | only "Σ% = 100", units derived by rounding each time | exact |
| New purchase / SIP | goes to General unless told otherwise | auto-splits at the % | optional **split rule** (target %) auto-applies new units; otherwise General |
| Redemption / switch | needs a policy or a decision | proportional by nature | policy (default proportional), result written as exact units |
| Audit trail | exact "40.000 units moved" events | % drift is hard to audit (what did 30% mean on 3 March?) | exact events, each stamped with the policy/rule used |
| Rounding | none | every recompute rounds; units appear/disappear at the 6th decimal | rounding once, at the moment of the event (largest-remainder), recorded |
| Fits "actual = goals + general" | yes | indirectly | yes |

Why not pure percentages: a % is a *rule*, not a fact. If the rule is stored instead of the units, history silently changes whenever the rule is edited, and the invariant becomes an approximation. Why not pure units: tedious for you ("put 40% of this fund on Child Education" is how people think).

## How the hybrid works
1. **Entry**: UI lets you enter either units or %; % is converted to units immediately using the *current* holding units, using **largest-remainder rounding at 6 dp** so the parts always sum exactly to the holding. History records the units (and the % you typed, as a note).
2. **Split rule (optional, per holding)**: e.g. 40 % Education / 30 % Retirement / 30 % General. Applied automatically to **new units** from purchases/SIPs (so a monthly SIP keeps feeding the goals in your proportions). Changing the rule never moves existing units; it only affects future units unless you run an explicit "re-split now" action (which creates audited allocation events).
3. **Redemption / switch-out policy** (family default, overridable per holding):
   * `PROPORTIONAL` *(recommended default)*: every bucket (each goal + General) loses units in proportion to its current units. No arbitrary choice, no prompts, consistent with percentage thinking.
   * `GENERAL_FIRST_THEN_PENDING`: protect goals; anything beyond General waits as *Pending* for your decision.
   * `ASK`: everything goes to Pending and you decide each time (most control, most clicks).
   * `NAMED_GOAL_ORDER`: explicit ordered list of goals.
   The chosen policy and version are stamped on every resulting history row, satisfying "record the policy or require a decision".
4. **Switches**: the destination holding's new units mirror the buckets that were debited in the source (pro rata), so a goal's money stays with that goal through a switch. Unpaired switch legs fall back to the redemption policy and raise a warning.
5. **Display**: every goal and holding shows both units and % of holding; the % is always derived from the stored units.

## Reference tests (add to 06 §7)
| # | Case | Expected |
|---|---|---|
| A3 | 10 units split 1/3 each across 3 buckets | 3.333333 + 3.333333 + 3.333333 = 9.999999 → leftover 0.000001 assigned by largest remainder, ties → General (deterministic): total exactly **10.000000** |
| A4 | 100 units split 40/30/30, `PROPORTIONAL` redemption of 20 units | 8 / 6 / 6 removed → **32 / 24 / 24**, total 80 |
| A5 | 3 equal buckets, redeem 1 unit proportionally | 0.333333 ×3 + 0.000001 leftover assigned deterministically → exactly 1.000000 removed |
| A6 | Switch-out 50 of 100 units (40/30/30) | destination receives units split **20/15/15**, source left 20/15/15 |
| A7 | Split rule 40/30/30 and a purchase of 12.5 units | +5.0 / +3.75 / +3.75 |

## Decision needed from you
Q3 ("no idea") is resolved by this document; my proposal is **hybrid, with `PROPORTIONAL` as the default redemption policy**. Tell me if you prefer `GENERAL_FIRST_THEN_PENDING` or `ASK` instead.
