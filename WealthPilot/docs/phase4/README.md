# Phase 4 – NAV and portfolio valuation

Status: complete, awaiting review. Includes a UI redesign (shared design system).

## What was built
* **NAV history** (`nav_history`, append-only, versioned; `nav_update_logs`) for the funds you hold, from **AMFI's official feeds only**:
  history portal (one fund house at a time, <=89-day windows, streamed, filtered to your scheme codes) plus daily `NAVAll.txt`.
  Fund-house portal ids are discovered once and cached on `amcs.amfi_portal_id`.
* **Valuation**: units x latest NAV per holding; summary by asset class, AMC and member; weekly value-vs-net-invested series.
* **Screens**: Dashboard, Family Portfolio, Investments (value, gain, platform), Integrations (NAV update with progress), redesigned Data Imports/Transactions/Members.
* Endpoints: `GET /nav/status`, `GET /nav/jobs`, `POST /nav/update` (DAILY|BACKFILL, background), `GET /portfolio/valuation|summary|value-history`.

## Verified on the real data
* 23/23 held funds have NAV history (12,525 NAVs, from Mar-2024).
* Units x AMFI NAV on 11-Dec-2026 = **Rs 54,11,112.37**, equal to the statement's Current Value to the paisa (15 open holdings).

## Deviations / limits
* **Cost basis = statement-reported Invested Value** (MF Central's cost of units held). FIFO lots from our ledger arrive in Phase 5; a holding whose ledger units differ from its statement is flagged instead of guessed.
* The chart's "net invested" (purchases minus redemptions) differs from the card's "Invested" (cost of units still held); both are labelled.
* `nav_corrections` table not built: corrections are versions in `nav_history` plus counts in `nav_update_logs`.
* NAV-on-statement-date evidence for scheme matching (all candidates, not only held funds) is not built; it would need a 1-day all-AMC download at upload time.
* `holdings_snapshots` not stored; history is computed from ledger x NAV on demand.
* NAV jobs run in-process (single local user); there is no scheduler yet, press "Update today's NAVs".
