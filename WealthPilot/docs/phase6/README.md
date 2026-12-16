# Phase 6 – Goals and Allocation: what was built, how to use it, and where it deviates

Status: **complete, awaiting your review.** Tests: 127 passing (adds domain maths, service, DB-trigger, randomised-invariant and real-workbook allocation checks).

## What you can do now
1. `Goals` → create a goal (name, type, target in today's money, date, inflation, owner). Editing the target saves a **new version**; the old one stays visible in history. A goal can be archived only when it holds no units.
2. `Goal Allocation` → pick a fund, then **move units** between General and goals (as units or as a % of the holding), set a **rule for new units** (e.g. 40/30/30), or **apply the rule to all units now** (explicit, audited).
3. Choose what happens on a **redemption / switch-out** (policy). Default is *Share it out evenly* (PROPORTIONAL).
4. When a policy leaves part of a redemption undecided, a yellow card asks **which goal bears it**.
5. Goal cards show value (units × latest NAV) against the target **in today's money**. Projections to the due date are Phase 7.

## Open-ended buckets (added after review)
For money with a purpose but no end date (e.g. savings for parents). `Goals & Buckets` → **New bucket**: only a name is needed; an amount and a **planned mix** by asset class (must add to 100%) are optional. Units are allocated exactly as for goals, including the rule for new units.

The card shows current value, approximate invested amount and gain, share of the portfolio, and actual against planned mix.
* "Invested" is the bucket's proportional share of each holding's statement cost (units are fungible). Holdings whose statement cost is stale are left out and counted on the card, not estimated.
* A goal cannot change between dated and open-ended; create a new one and move the units.
* Phase 7 projections apply to dated goals only.
* Migration `c3e8a1f5d904`. Downgrading removes the optional amounts of open buckets (buckets and units stay).

## Behaviour, by example
| Event | Result |
|---|---|
| Import confirm (new purchase / SIP) | Units go to the fund's split rule, else to General |
| Redemption | Policy applies (proportional, General first, ask, …); largest-remainder rounding at 6 dp |
| Paired switch | Destination mirrors the buckets debited at the source |
| Import rollback | The batch's allocation events are reversed (REVERSAL rows). Refused with 409 `ROLLBACK_BLOCKED` (listing the funds) if you have since moved those units to goals |
| Your existing import (made before Phase 6) | Backfilled into General with a `BASELINE` history row |

## Deviations from the Phase 1 design
| Design said | Built | Why |
|---|---|---|
| `holding = goals + general + pending` | `holding = goals + general − pending` | `PENDING` is an unresolved debit. `+ pending` contradicted worked example A2. Docs 04, 06, 07 corrected. Goal values are provisional while a deficit exists |
| `NAMED_GOAL_ORDER` policy | Domain + API accept it; UI shows "coming soon" | No order editor yet |
| Goal summary on the Dashboard | Not added | Summary lives on the Goals page; to do if you want it |
| Contributions | Table + API only | No UI until SIP work in Phase 8 |
| Goal-level targets only in today's money | No future-value or required-SIP maths | Phase 7 |

## Safety nets
* Deferred DB constraint trigger on holdings, goal/general allocations and pending: a commit that breaks the invariant fails.
* `goal_allocation_history` is append-only (trigger). `GET /api/v1/allocations/integrity` re-checks independently.
* Allocation never changes family value: it is labelling only.

## Known limitations
* Single local family, no login (Phase 8).
* Hand-testing created and removed one throwaway goal in your dev DB; its history rows remain (append-only by design).
