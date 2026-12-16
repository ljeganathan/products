# Phase 3 – CAS Import Engine: what was built, how to use it, and where it deviates from the design

Status: **complete, awaiting your review.** Tests: 63 passing (unit, DB constraints, migrations, and an acceptance suite that runs against the real MF Central workbook).

## What you can do now
1. `Data Imports` → upload a Detailed CAS `.xlsx` (one file per PAN).
2. Review the preview: row counts by status, header-total check, per-holding unit reconciliation, switch pairs.
3. Resolve what needs a decision: map the PAN to a named member, pick the AMFI scheme for each fund, classify unknown transaction types, choose folios, decide soft duplicates.
4. **Confirm** (one database transaction) or **Roll back** later (transactions are voided, never deleted).
5. `Transactions`, `Investments` (platform per holding), `Family Members` show the imported data.

Before the first import click nothing special is needed except the AMFI scheme master, already loaded in your dev database; reload it any time with `POST /api/v1/schemes/master/refresh`.

## Results on your real workbook (acceptance criteria from `docs/phase1/07 §8`)
| # | Criterion | Result |
|---|---|---|
| 1 | 325 transaction rows, 0 dropped, each with a status | 312 financial + 13 admin; every row has a status |
| 2 | 23 holdings, exited ones retained | 23 (8 exited) |
| 3 | 8 switch legs → 4 pairs | 4 paired, 0 unpaired |
| 4 | Units reconcile 23/23; header totals match | 23/23 within 0.0005 units; invested, value and P&L totals match |
| 5 | Schemes mapped to AMFI or listed for resolution; no merge across Direct/Regular | 15 of 23 need your choice (see below); none auto-merged |
| 6 | Re-upload adds nothing | all 325 rows flagged duplicate, ledger unchanged |
| 7 | Rollback voids; re-import restores identical ledger | verified (325 rows before and after) |
| 8 | Corrupted files fail explicitly | bad date, text in amount, missing sheet, renamed header, non-Excel, wrong extension all rejected or flagged, never silently imported |
| 9 | PAN/folio never exposed | stored rows keep only masked folio digits; PAN stored encrypted and shown masked; API returns masked values only |

## Findings that changed the design
* **The AMFI file has blank `Plan` and `Option` for about 40 % of schemes** (5,717 rows), e.g. four different "Motilal Oswal Midcap Fund" entries. Guessing would risk attaching a Direct fund to a Regular one, so such entries are stored as `UNKNOWN`, never auto-matched.
* **Auto-match requires the CAS name to say both Direct/Regular and Growth/IDCW explicitly.** Your statement often omits one of them (e.g. "ICICI Prudential Flexi Cap Fund Growth"), which is why 15 of 23 funds ask for your choice once. Each choice is saved as an alias, so later imports (including other family members' files) resolve those funds automatically.
* **Candidates show AMFI code, ISIN, latest NAV and a "NAV gap"** against the NAV implied by your statement (value ÷ units) to help you choose; this orders and suggests, it never selects for you.
* Several AMFI schemes share an identical name, plan and option under different codes; these always go to you.
* The inspection report said 7 exited schemes; the correct number is **8** (corrected in `docs/phase1`).

## Deviations from the Phase 1 design (all deliberate)
| Design said | Built | Why / when resolved |
|---|---|---|
| Authenticated multi-user API | One local family, no login (`api/deps.py::current_family`) | Auth is Phase 8/9; one place to replace. API is bound to localhost only |
| `original_description` verbatim | Folio digits inside `F.No:` are masked; the unmasked text is kept encrypted (`import_rows.secret_enc`) | Folio numbers are PII; audit data is preserved without exposing them |
| New units go to General on confirm; redemption policy applied | Not applied yet | Allocation tables arrive in Phase 6 (holdings and ledger are ready for it) |
| FIFO `tax_lots`, `COST_VS_REPORTED` check | Not built | Phase 5 |
| `VALUE_VS_NAV` check, NAV history | Not built; only AMFI's latest NAV is stored as matching evidence | Phase 4 |
| ISIN partial-unique index | Plain index | AMFI data can repeat an ISIN across entries |
| Repository layer | Services query SQLAlchemy directly | Kept simple for this phase; revisit when query logic is shared |
| `holdings.units` recomputed | Done on confirm and rollback | as designed |

## Known limitations
* **15 manual scheme choices on your first import** (see above). Phase 4's NAV history can resolve most of them automatically by comparing transaction-date NAVs.
* A scheme absent from the portfolio sheet but present in the transaction sheet is an explicit error (its folio is unknowable), not a guess.
* Switch pairing handles the T+0 to T+7 day lag and a 1 % amount tolerance; unusual cases surface as "unpaired" warnings.
* I verified the UI loads and renders without console errors, and the whole flow through the API and tests, but I did **not** click through an upload in the browser, to avoid writing your real data into the dev database. Please do the first real import yourself.

## Running things
```
docker compose up -d                                   # stack
docker compose run --rm --no-deps api pytest           # all tests (acceptance tests need ./docs mounted, already configured)
curl -X POST localhost:8000/api/v1/schemes/master/refresh   # reload AMFI scheme master
```
The acceptance suite uses a throwaway database and never saves test choices as your aliases.
