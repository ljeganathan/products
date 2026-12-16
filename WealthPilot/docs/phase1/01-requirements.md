# 01 – Requirements (WealthPilot, Phase 1)

Status: **DRAFT for approval**. Source of truth for scope; changes after approval are tracked in a change log at the bottom.

## 1. Purpose
One consolidated, auditable mutual-fund intelligence platform for a family: import statements, reconcile units, value holdings, compute honest returns (XIRR), plan goals via *virtual* unit allocation, and (later) provide AI-assisted forecasting.

## 2. Users and roles
| Role | Can do |
|---|---|
| Owner (family admin) | Everything, incl. members, access grants, imports, rollback, settings |
| Member (editor) | View/import/allocate for members they are granted |
| Viewer | Read-only for granted members |

Access is granted per `family_member` (not only per family) so a relative can see their own portfolio without seeing others. Multi-user login is designed in from Phase 2 (schema) and enabled in Phase 8. The owner's dashboard shows **all PANs combined**, each mapped to a member name, with per-PAN breakdown. Holdings can be tagged to a **platform** (AssetPlus, Groww, Direct, Other) chosen by the user.

## 3. Functional requirements
Priority: **M** = must (v1), **S** = should (v1 if time), **F** = future (designed-for, not built).

### 3.1 Data ingestion
| ID | Requirement | P |
|---|---|---|
| IMP-1 | Upload MF Central Detailed CAS `.xlsx`; one file = one PAN | M |
| IMP-2 | Sheet detection and header detection by **label**, never by fixed row/column index | M |
| IMP-3 | Workbook validation with errors and warnings per row; nothing silently dropped | M |
| IMP-4 | Normalise to canonical transaction types (see 02 §6) | M |
| IMP-5 | Folio/scheme resolution; ambiguous matches go to a user-resolution queue | M |
| IMP-6 | Duplicate detection (exact + soft); safe re-import of overlapping periods | M |
| IMP-7 | Preview before commit; commit in one DB transaction | M |
| IMP-8 | Batch history; rollback of a batch (reversible, audited, never hard-delete) | M |
| IMP-9 | Reconciliation report: transaction-derived units vs CAS units, per holding | M |
| IMP-10 | Other sources (CAMS/KFin CAS PDF, AssetPlus/Groww exports) via pluggable parser interface | F |

### 3.2 Portfolio, NAV
| ID | Requirement | P |
|---|---|---|
| PF-1 | Holdings = folio × scheme positions, units derived from non-voided transactions | M |
| PF-2 | CAS-reported units kept separately and compared, never overwritten | M |
| PF-3 | AMFI NAV ingestion (daily `NAVAll.txt` + historical), ISIN/AMFI-code mapping | M |
| PF-4 | NAV corrections keep full history (no in-place overwrite) | M |
| PF-5 | Missing/stale NAV flagged; valuation falls back to last known NAV with a visible "stale" marker | M |
| PF-6 | Family consolidation and per-member views | M |

### 3.3 Goals and allocation
| ID | Requirement | P |
|---|---|---|
| GL-1 | Goal CRUD: category, owner, target, target date, inflation, expected return | M |
| GL-2 | Manual allocation per holding to goals / General, entered as units **or percent** (stored as units; see 11) | M |
| GL-3 | Transfers between goals; release to General | M |
| GL-4 | **Invariant**: holding units = Σ goal units + General units (+ Pending, see 04 §6), enforced in DB | M |
| GL-5 | Explicit, versioned redemption/switch allocation policy; unresolved shortfall becomes a *Pending decision*, never an assumption | M |
| GL-6 | Append-only allocation history | M |
| GL-7 | Goal contributions (planned vs actual) | M |

### 3.4 Projections and analytics
| ID | Requirement | P |
|---|---|---|
| PJ-1 | Fixed-target and inflation-adjusted projections; Conservative / Base / Optimistic | M |
| PJ-2 | Required SIP, wealth gap, extra monthly contribution | M |
| PJ-3 | All assumptions persisted with each projection; labelled "estimate, not guaranteed" | M |
| AN-1 | Invested, value, unrealised/realised P&L, absolute return, CAGR, XIRR (portfolio, member, scheme, goal) | M |
| AN-2 | SIP performance, allocation (AMC/member/asset class), concentration, historical valuation | M |
| AN-5 | **FD-style gain view**: gain in ₹ and %, effective annual rate (XIRR), average gain per month, trailing returns, and comparison with an FD at a user-set rate/compounding (06 §7A); standalone FD/SIP/lump-sum calculator | M |
| AN-3 | Benchmark comparison | S (postponed; data source undecided) |
| AN-4 | Capital gains report (FIFO lots, STCG/LTCG) | S |

### 3.5 Platform
Auth (JWT + refresh rotation), RBAC, audit log, Excel/PDF reports, backup/restore, Docker/Nginx/HTTPS deployment.

### 3.6 AI enablement (future, designed-for now)
See 03 §8. v1 deliverable is **readiness only**: complete NAV history, daily valuation snapshots, versioned/assumption-stamped projections, an `ml` module boundary and reserved tables. No model is built before Phase 11.

## 4. Non-functional requirements
| Area | Requirement |
|---|---|
| Money correctness | `NUMERIC` in DB, `Decimal` in Python for all stored/derived money and units; floats only inside the XIRR solver, results quantised on exit |
| Auditability | Every imported row kept verbatim (`raw_payload` JSONB); every state change in `audit_logs`; allocation history append-only |
| Privacy | PAN and folio numbers encrypted at rest (AES-256-GCM, key from env/secret store), blind-index hash for lookup, masked in API/UI by default, reveal is audited; **no PAN/folio/name/e-mail/mobile ever sent to any external service or LLM** |
| Credentials | No external account passwords/OTPs stored; no scraping |
| Security | Argon2id password hashing, short-lived access token, rotating refresh token in httpOnly cookie, rate-limit login, CORS allow-list, upload size/type limits, zip-bomb guard for xlsx |
| Performance | 10 members × 50k transactions: dashboard < 1 s warm; import of 5k rows < 10 s |
| Reliability | Idempotent imports, DB constraints as last line of defence, nightly integrity check job (allocation invariant, units reconciliation) |
| Timezones | `timestamptz` (UTC) for events; `date` for business dates (transaction/NAV dates are IST calendar dates, not instants) |
| Testability | Every financial formula has independent reference test cases (06) |
| Compliance posture | Output is information/estimates, not investment advice; disclaimers on projections and any AI output |

## 5. Out of scope for v1
Trading/order placement, stocks/FD/EPF/real estate (schema is extensible, UI is MF-only), live scraping of AssetPlus/Groww, tax filing.

## 6. Change log
| Date | Change |
|---|---|
| 2026-12-14 | Initial draft |
