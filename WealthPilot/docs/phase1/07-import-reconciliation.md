# 07 – Import and Reconciliation Strategy

Principle: **never silently drop, never silently overwrite.** Every source row is stored with a status and issue list; the ledger only changes inside one confirm transaction.

## 1. Pipeline
```
Upload ─► Validate file ─► Parse ─► Normalise ─► Classify ─► Resolve entities ─► Dedup ─► Reconcile ─► PREVIEW ─► (user resolutions) ─► CONFIRM ─► ledger
          size/type/hash   by label  Decimal/date  rules    member/scheme/folio  fingerprint  vs CAS & totals            ↑ re-preview after each resolution
```
Writes before CONFIRM touch only `import_batches`, `import_rows`, `cas_reported_holdings` (and optional alias suggestions). The ledger (`transactions`, `holdings`, allocations) is written only at confirm.

State machine: `UPLOADED → PREVIEWED → CONFIRMED → ROLLED_BACK`; `FAILED` from any pre-confirm state (kept for audit).

## 2. Stage details
### 2.1 File validation
Extension `.xlsx`; ZIP magic bytes; ≤ 10 MB; ≤ 200 k rows; read-only openpyxl; SHA-256 stored; same hash seen before → warning "identical file already imported on <date> (batch …)". Sheet detection: find sheets whose header block contains the labels `Scheme Name` + `Folio No.` (portfolio) and `Scheme Name` + `Transaction Description` (transactions). Missing either sheet → file rejected with explicit reason. Unknown extra sheets → warning, listed.

### 2.2 Parse (source adapter `MFCentralXlsxParser`, version-stamped)
* Locate header key/value block (`Name, Mobile Number, Email, PAN, From Date, To Date`) by label; locate the table header row by label set; map columns by **label**, not position (synonym table allows `Folio No.`/`Folio Number`).
* Read cells as text, trim, collapse whitespace; whitespace-only cells = blank.
* Stop each table at first fully blank row; trailing garbage rows → warning.

### 2.3 Normalise
Dates `dd-MMM-yyyy` (case-insensitive month) → `date`; numbers by strict regex → `Decimal`; scheme key = casefold, strip punctuation, collapse spaces, drop trailing `(formerly …)`/`(erstwhile …)` for matching only. Original text preserved in `raw`.

### 2.4 Classify
Ordered regex rules in `classification_rules` (see 02 §6). Output: `txn_type`, `is_cash_flow`. SIP instalment `n/total` and `ARN` extracted into `normalised`. **No rule matches ⇒ `UNKNOWN` ⇒ status `NEEDS_RESOLUTION`, confirm blocked** until the user maps it (the mapping can be saved as a new rule).

### 2.5 Resolve entities
| Entity | Method | Ambiguity handling |
|---|---|---|
| Member | PAN from header → `pan_hash` lookup in family | none found → "map this PAN to a name" step: pick an existing member or create one (never auto-create silently); the header name is shown as a hint only |
| Platform | per holding: user choice; suggested from `ARN-…` via `platform_arns` | no ARN (e.g. Direct plans) ⇒ left `UNSET` for you to pick in the preview or later |
| AMC | name → `amcs` | unknown → create from AMFI list or prompt |
| Scheme | 1) confirmed alias exact; 2) normalised-name exact vs AMFI; 3) trigram similarity ≥ 0.92 *and* same AMC *and* same plan/option tokens (Direct/Regular, Growth) | below threshold or >1 candidate ⇒ `NEEDS_RESOLUTION` with top-3 candidates; user pick saved as confirmed alias. Direct vs Regular and Growth vs IDCW are **never** auto-merged |
| Folio | transactions: via portfolio sheet `scheme → folio`; if a scheme has >1 folio ⇒ `FOLIO_AMBIGUOUS`; switch legs additionally verified against `F.No` in description | unresolved ⇒ `NEEDS_RESOLUTION` |
| Holding | (folio, scheme) get-or-create at confirm | |

### 2.6 Dedup (see §4)
### 2.7 Switch pairing
Per 02 §7.1: one-to-one match of `SWITCH_OUT` to `SWITCH_IN` by counter-party scheme and folio, lag 0–7 days, amount within 1 %; ties broken by smallest date lag then amount diff. Unpaired ⇒ warning `SWITCH_UNPAIRED` (still imported).

### 2.8 Row-level validation catalogue
| Code | Severity | Condition |
|---|---|---|
| `E_DATE_FORMAT`, `E_NUMBER_FORMAT`, `E_MISSING_FIELD` | ERROR | unparsable |
| `E_SIGN_MISMATCH` | ERROR | units and amount opposite signs |
| `E_NAV_AMOUNT_MISMATCH` | ERROR >5 % / WARNING >1 % | `|NAV·units − amount| / |amount|` |
| `E_FUTURE_DATE` | ERROR | after upload date |
| `E_UNKNOWN_TXN_TYPE` | NEEDS_RESOLUTION | no rule |
| `E_SCHEME_UNRESOLVED`, `E_FOLIO_AMBIGUOUS` | NEEDS_RESOLUTION | see 2.5 |
| `E_NEGATIVE_BALANCE` | ERROR | running units would go below 0 (checked by date-order replay) |
| `W_SWITCH_UNPAIRED`, `W_POSSIBLE_SWP`, `W_CATEGORY_MISMATCH` | WARNING | |
| `W_SOFT_DUPLICATE` | WARNING → needs keep/skip choice | |
| `W_MISSING_IN_NEW_FILE` | WARNING | row exists in ledger inside the new file's period but not in the file (possible reversal) — **informational, ledger untouched** |
| `I_NON_FINANCIAL` | INFO | admin rows |

## 3. Preview content
Counts by status; any non-OK rows with reasons; per-holding table *(CAS units, derived units after import, diff)*; control totals (header Total Investments/Value/P&L vs Σ holding rows; Σ holding rows vs derived); switch pairs; what will be created (members, folios, holdings, transactions) and what will be skipped as duplicate; allocation consequences (new units → General; redemptions → pending policy). **Confirm is disabled until no `ERROR`/`NEEDS_RESOLUTION` rows remain**; errors can be explicitly accepted row-by-row (kept as `SKIPPED_BY_USER`, still stored and listed in the history).

## 4. Duplicate detection and safe re-import
**Fingerprint** = SHA-256 of `member_id | folio_hash | scheme_id | txn_date | txn_type | units(6dp) | nav(6dp) | gross_amount(2dp) | occurrence_index`
* `occurrence_index` = 1-based ordinal among rows with otherwise identical tuple *within the file* (so two genuinely identical same-day purchases are both kept, and both re-match on re-import).
* Raw description text is **excluded** (formatting can vary between statement generations); `txn_type` is included.
* Hard duplicate: fingerprint already `ACTIVE` in ledger → row `DUPLICATE`, skipped, listed (not hidden).
* Soft duplicate: same `(holding, txn_date, units)` but different type/NAV/amount → `SOFT_DUPLICATE`, user chooses keep both / skip new / (void old + keep new is a separate audited action).
* Overlapping/re-generated statements: only genuinely new rows are inserted; expanding the period later adds only new rows.
* Previously rolled-back batches: their voided rows do not block re-import (unique index is `WHERE status='ACTIVE'`).
* A database unique index makes duplicate insertion impossible even under concurrent confirms.

## 5. Confirm (single transaction)
1. Lock batch row; verify state `PREVIEWED` and preview not stale (hash of resolved rows).
2. Get-or-create folios/holdings; insert transactions (+ `transaction_links` for pairs, source/batch/row ids, `raw_payload`).
3. Insert `cas_reported_holdings`; recompute `holdings.units` from ledger replay; rebuild `tax_lots` for touched holdings.
4. Apply allocation effects: new units → General (or linked goal); redemptions → policy; write `goal_allocation_history`.
5. Run reconciliation → `reconciliation_runs/items` (mismatches **flagged, nothing adjusted**).
6. Mark `CONFIRMED`, `audit_logs`. Any failure ⇒ full rollback of the DB transaction, batch → `FAILED` with error.

## 6. Rollback of a batch
* Pre-check: refuse (409) if later *confirmed* batches or user allocation decisions depend on the units (e.g. goals were allocated units that this batch created) — response lists them; user may rollback later batches first or approve "reverse allocations" explicitly.
* Action in one transaction: transactions → `VOIDED` (reason, batch id), links removed, allocation events reversed (`REVERSAL` history rows), holdings/lots/snapshots recomputed, batch `ROLLED_BACK`. Rows remain readable; nothing deleted.
* Re-import afterwards is allowed and yields fresh rows.

## 7. Reconciliation
| Check | Expected vs actual | Severity |
|---|---|---|
| `UNITS_TXN_VS_CAS` | Σ ledger units per holding vs CAS-reported `Units` | any diff > 0.0005 ⇒ ERROR flag |
| `CONTROL_TOTAL` | header totals vs Σ rows | diff > ₹1 ⇒ ERROR |
| `COST_VS_REPORTED` | FIFO cost of remaining lots vs `Invested Value` | diff > ₹1 ⇒ WARNING |
| `VALUE_VS_NAV` | `Current Value` vs `units × AMFI NAV(to_date)` | > 0.5 % ⇒ WARNING (NAV mapping or stale NAV) |
| `ALLOC_INVARIANT` | goals + general − pending vs holding units (pending = unresolved debit; corrected in Phase 6) | any diff ⇒ CRITICAL |
| `GOAL_VS_HOLDING` | goal-allocated units ≤ holding units | CRITICAL |
Mismatches create `reconciliation_items` (OPEN) shown on the dashboard and in the import report; nothing is auto-corrected; resolution requires a note.

## 8. Acceptance criteria for Phase 3 using the real workbook
| # | Expectation |
|---|---|
| 1 | Upload yields 325 transaction rows: 312 financial + 13 non-financial; 0 dropped; every row visible in preview with a status |
| 2 | 23 holdings detected; 8 exited (0 units) retained |
| 3 | 8 switch legs → 4 pairs; description folios cross-verified |
| 4 | Units reconcile for 23/23 holdings; header totals match to the paisa |
| 5 | Scheme names resolved to AMFI ISIN/code, or listed for resolution; none auto-merged across Direct/Regular |
| 6 | Re-uploading the same file → 0 new rows, all `DUPLICATE`, ledger unchanged |
| 7 | Rollback → 0 active transactions from batch; re-confirm restores identical ledger |
| 8 | Corrupted copies (bad date, text in amount, missing sheet, removed header) produce explicit errors, never partial silent import |
| 9 | PAN/folio never appear in logs or API responses unmasked |
