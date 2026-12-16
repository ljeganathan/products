# 02 – CAS Workbook Inspection Report

File inspected: `docs/cas_detailed_report_2026_12_14_092326.xlsx` (MF Central "Detailed CAS", generated 2026-12-14).
Method: read-only inspection with openpyxl/pandas (all cells read as text). Personal identifiers are **deliberately masked/omitted** in this document (name, mobile, e-mail, PAN, folio numbers).

> ⚠ The workbook itself contains PAN, mobile, e-mail and folio numbers and sits untracked in `docs/`. It must not be committed (a `.gitignore` rule was added; see 09).

## 1. Worksheets
| # | Sheet | Used range | Visible | Merged cells | Purpose |
|---|---|---|---|---|---|
| 1 | `Portfolio Details` | A1:H35 | yes | none | Investor header + totals + one row per (scheme, folio) holding |
| 2 | `Transaction Details` | A1:F334 | yes | none | Investor header + one row per transaction |

No hidden sheets, no formulas, no merged cells, no workbook default style (openpyxl emits a harmless warning).

## 2. Sheet layout (label-anchored)
### `Portfolio Details`
| Rows | Content |
|---|---|
| 1–4 | Key/value pairs in A:B → `Name`, `Mobile Number`, `Email`, `PAN` |
| 5 | Spacer containing a single space `" "` (not empty!) |
| 6–7 | `From Date` = `01-Jan-2023`, `To Date` = `14-Dec-2026 ` (**trailing space**) |
| 9–10 | Labels `Total Investments`, `Current Portfolio Value`, `Profit/Loss` (A9:C9) with values (A10:C10) |
| 12 | Column header row |
| 13–35 | 23 holding rows |

Columns (row 12): `Scheme Name | AMC Name | Category | Folio No. | Invested Value | Current Value | Returns | Units`

### `Transaction Details`
Same header block rows 1–7 (including trailing-space dates). Column header at **row 9**; data rows 10–334 (**325 rows**).
Columns: `Scheme Name | Transaction Description | Date | NAV | Units | Amount`

The header row differs between sheets (12 vs 9) → the parser must locate headers by label match.

## 3. Data types and formats
| Aspect | Finding | Parser rule |
|---|---|---|
| Cell types | **Every cell is a text string**, including all numbers | Parse with `Decimal`, never `float` |
| Dates | `dd-MMM-yyyy`; transaction dates upper-case (`16-MAR-2026`), header dates mixed case (`01-Jan-2023`), trailing spaces | Strip, case-insensitive month parse, strict format; reject others with row error |
| Numbers | Plain decimals, no thousands separators, no currency symbol, mixed precision (`2700` vs `610000.00`), negatives with `-` | Strict regex `^-?\d+(\.\d+)?$`, else row error |
| Units precision | 3 decimals | Store `NUMERIC(20,6)` for headroom |
| NAV precision | 4 decimals | Store `NUMERIC(18,6)` |
| Scheme names | Trailing spaces on 3 of 23 portfolio names | Trim + collapse whitespace for matching; keep original verbatim |
| Dates sort | Rows are grouped by scheme, ascending by date within scheme (not global) | Never rely on order |
| Same-day multiples | 3 (scheme, date) groups have >1 row | Dedup must use an occurrence index, not just (date, scheme) |

## 4. What is **missing** from the workbook (drives design)
| Missing | Consequence | Mitigation |
|---|---|---|
| **ISIN** | Cannot key schemes on ISIN from this source | Map scheme name → AMFI scheme (ISIN, AMFI code) via normalised-name match against AMFI `NAVAll.txt`; low-confidence matches need user confirmation; keep alias table |
| **Folio on transactions** | Transactions can only be joined to a folio through the scheme name | Resolve via portfolio sheet; here each scheme maps to exactly one folio (23/23) so resolution is unambiguous, but if a scheme ever appears in 2 folios the row is flagged `FOLIO_AMBIGUOUS` and held for user resolution. Switch descriptions embed the counter-party `F.No` which is an extra check |
| **PAN per row** | One workbook = one PAN | Family = one upload per member; PAN from header, matched to member via blind index |
| NAV/NAV date for holdings | Portfolio sheet gives Current Value + Units only | Derived NAV = Current Value ÷ Units, dated `To Date`; used only as a cross-check against AMFI NAV, never stored as an NAV record |
| Charges / stamp duty / STT | Amounts appear to be gross (NAV × Units ≈ Amount) | Store `charges = NULL` (unknown), not 0 |
| Transaction ID / reference | No unique key from the source | Synthetic content fingerprint (07 §4) |
| Settlement date | Absent | `settlement_date = NULL` |
| Distributor/platform | No column | `ARN-xxxxxx` token appears in 113 SIP descriptions → candidate for platform attribution (AssetPlus vs Groww vs direct). Direct-plan rows carry no ARN |
| AMC/scheme *code* | Absent | See ISIN |

## 5. Data quality observations
| Check | Result |
|---|---|
| Header totals vs Σ rows (invested, value, P/L) | **Match to the paisa** → usable as import control totals |
| Σ transaction units per scheme vs `Units` in portfolio | **23/23 reconcile exactly** (0.000 diff) incl. 8 fully-exited schemes at 0 units |
| Transaction scheme names vs portfolio scheme names | 23 = 23, exact same set |
| `NAV × Units` vs `Amount` | Max relative error 0.27%; 0 rows >1% → rule: warn if >1%, error if >5% |
| Sign consistency | Units and Amount always share sign (0 mismatches) |
| Exact duplicate rows | 0 |
| Null cells in transaction rows | 0 (zero is used instead of blank) |
| Category column | **Inconsistent vocabulary**: `EQUITY`(13), `DEBT`(4), `FOF`(3), `DEBT FUND`(1), `EQUITY FUND`(1), `FUND OF FUNDS`(1); and semantically wrong in places (e.g. a balanced-advantage fund = `EQUITY`, an aggressive-hybrid FoF = `DEBT`, gold FoFs = `DEBT`/`FOF`) → **do not use for asset allocation**; use AMFI scheme category + own taxonomy |
| Exited schemes | 8 holdings with 0 units/0 value remain listed → keep (needed for realised P&L and history) |
| Folio format | 3 lengths (8, 11, 12 chars), digits only here, but may contain `/` or letters in other files → treat as opaque string, normalise by stripping `/` and spaces for matching only |

## 6. Transaction descriptions → canonical types
325 rows, 24 distinct description patterns (ARN/instalment numbers normalised):

| Source description pattern | Rows | Canonical type | Cash flow? | Notes |
|---|---:|---|---|---|
| `Systematic Investment (1)` | 104 | `SIP_PURCHASE` | out | |
| `SIP Purchase-BSE - Instalment No - N/361 - ARN-…` | 60 | `SIP_PURCHASE` | out | N/361 = instalment N of 361 total → gives SIP plan length |
| `SIP Purchase-BSE - Instalment No - N/360 - ARN-…` | 41 | `SIP_PURCHASE` | out | |
| `Sys. Investment (1/1)` | 30 | `SIP_PURCHASE` | out | |
| `Systematic Investment Existing Folio with SIP (1)` | 7 | `SIP_PURCHASE` | out | |
| `Systematic Investment New Purchase with SIP (1)` | 6 | `SIP_PURCHASE` | out | folio-opening SIP |
| `SIP Purchase-BSE - Instalment No - N - ARN-…` | 4 | `SIP_PURCHASE` | out | no total |
| `Sys. Investment New Purchase with SIP (1/1)` | 1 | `SIP_PURCHASE` | out | |
| `Purchase` | 24 | `PURCHASE` | out | |
| `Purchase-BSE - - ARN-…` | 8 | `PURCHASE` | out | |
| `Additional Purchase` | 8 | `PURCHASE` | out | |
| `Purchase Online` | 3 | `PURCHASE` | out | |
| `New Purchase` | 2 | `PURCHASE` | out | folio-opening |
| `Redemption` | 4 | `REDEMPTION` | in | |
| `Redemption Directly credited to your Bank account (DCB)` | 2 | `REDEMPTION` | in | two tiny redemptions (₹500 and ₹552.84 at different NAVs) look like SWP; **cannot be proven from source** → typed `REDEMPTION`, flagged `POSSIBLE_SWP` info-warning |
| `Lateral Shift Out (To <scheme> F.No:<folio>)` and `…Inter Bank Transfer(To …)` | 4 | `SWITCH_OUT` | internal | pair with In |
| `Lateral Shift In (From <scheme> F.No:<folio>)` and `…Inter Bank Transfer(From …)` | 4 | `SWITCH_IN` | internal | |
| `Address Updated from CVL/KRA Data` (± `***`) | 12 | `NON_FINANCIAL` | none | units=0, amount=0, NAV=0 |
| `Registration of Nominee` | 1 | `NON_FINANCIAL` | none | |

Totals: SIP 253 + lump-sum purchase 45 + redemption 6 + switch 8 + non-financial 13 = **325 ✓**.

**Not present in this file** (parser must still support, as they will appear in other members' files): dividend payout, dividend reinvestment, bonus, STP/SWP labels, stamp duty rows, `*** Reversal ***`/rejection rows, NFO allotment, merger/rename ("formerly…" transfers), segregated portfolio. Unknown descriptions → `UNKNOWN` type, **import blocked until user maps them** (never silently ignored).

## 7. Special cases found
### 7.1 Switches (8 rows = 4 pairs)
| Pair | Out date | In date | Lag | Out amt vs In amt |
|---|---|---|---|---|
| 1 | 15-Apr-2025 | 17-Apr-2025 | 2 d | 11,664.78 vs 11,664.20 |
| 2 | 28-Jan-2026 | 30-Jan-2026 | 2 d | 212,729.32 vs 212,718.68 |
| 3 | 24-Mar-2026 | 27-Mar-2026 | 3 d | 199,841.91 vs 199,831.92 |
| 4 | 24-Mar-2026 | 27-Mar-2026 | 3 d | 39,687.20 vs 39,685.22 |

* Out and In are on **different dates** (T+2/T+3), at **different NAVs**, and amounts differ slightly (switch costs/NAV rounding, within 0.03%).
* The description carries counter-party **scheme name and folio** for both legs; for all 8 legs, the scheme name resolves and the folio equals the portfolio-sheet folio of the named scheme (verified).
* Pairing algorithm: same member, `out.counterparty_scheme == in.scheme` and vice versa, folio match, `0 ≤ in.date − out.date ≤ 7 d`, `|amount diff| ≤ 1%`. Unpaired switch leg → warning `SWITCH_UNPAIRED`, still imported.
* Two switches share the same out-date (24-Mar-2026) → pairing must be one-to-one by counter-party, not by date.
* Cost basis: after the switch the *Invested Value* of the destination scheme carries over (portfolio sheet shows 0 invested for exited sources).

### 7.2 Zero-value administrative rows (13)
Kept as `NON_FINANCIAL` rows (visible in the preview and stored), excluded from unit/cash calculations. Their dates are real events so they are not duplicated on re-import.

### 7.3 Tiny redemptions
Two redemptions of ~0.16 units (₹500, ₹552.84), suspected SWPs (see 6).

### 7.4 Realised P&L feasibility
6 redemptions + 4 switch-outs over all history, **no charges/taxes columns** → realised gain computed by FIFO lots from our own transaction ledger; reported `Invested Value` is MF Central's cost basis and is compared, not trusted.

## 8. Implications for the import engine (summary)
1. Header detection by label; tolerate blank-ish spacer rows containing spaces.
2. All numerics through `Decimal` from text; strict validation.
3. Resolve scheme → ISIN via AMFI (not in file); alias table learns confirmed matches.
4. Transaction → folio by scheme name through portfolio sheet; ambiguity ⇒ user resolution.
5. Control totals: header totals and per-scheme units are import acceptance checks, not just reports.
6. Type classification table is data-driven (regex rules stored in DB/config), unknown ⇒ blocked.
7. Fingerprint with occurrence index; soft-duplicate review for re-imports.
8. Switch pairing with date-lag and amount tolerance.
