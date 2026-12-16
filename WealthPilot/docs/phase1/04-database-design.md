# 04 – PostgreSQL Database Design

Conventions
* PK: `id uuid` (UUIDv7 preferred, generated in app; `gen_random_uuid()` default). Natural keys get `UNIQUE`.
* Money `NUMERIC(18,2)`, units `NUMERIC(20,6)`, NAV `NUMERIC(18,6)`, rates `NUMERIC(9,6)`. **No float columns.**
* `created_at/updated_at timestamptz NOT NULL DEFAULT now()` on mutable tables; `updated_at` via trigger.
* Business dates are `date`; event instants are `timestamptz`.
* Soft state via explicit `status` enums (native PG enums or `CHECK`); financial rows are **never hard-deleted** (voided).
* `family_id` is denormalised onto high-volume tables (`transactions`, `holdings`) for tenancy filtering and partial-index efficiency; kept consistent by composite FKs `(member_id, family_id)`.

## 1. ER diagram
```mermaid
erDiagram
  users ||--o{ family_access : has
  families ||--o{ family_access : grants
  families ||--o{ family_members : contains
  family_members ||--o{ folios : owns
  amcs ||--o{ mutual_fund_schemes : issues
  mutual_fund_schemes ||--o{ scheme_aliases : "known as"
  mutual_fund_schemes ||--o{ nav_history : priced_by
  nav_history ||--o{ nav_corrections : corrected_by
  folios ||--o{ holdings : holds
  mutual_fund_schemes ||--o{ holdings : "is held as"
  holdings ||--o{ transactions : "has ledger"
  holdings ||--o{ holdings_snapshots : "valued daily"
  holdings ||--o{ tax_lots : "FIFO lots"
  transactions ||--o| transaction_links : "switch pair"
  investment_sources ||--o{ import_batches : "source of"
  import_batches ||--o{ import_rows : contains
  import_batches ||--o{ transactions : created
  import_rows ||--o| transactions : "became"
  import_batches ||--o{ cas_reported_holdings : reports
  holdings ||--o{ reconciliation_items : checked
  reconciliation_runs ||--o{ reconciliation_items : contains
  families ||--o{ investment_goals : plans
  investment_goals ||--o{ goal_members : involves
  family_members ||--o{ goal_members : participates
  investment_goals ||--o{ goal_targets : "versioned targets"
  investment_goals ||--o{ goal_allocations : receives
  holdings ||--o{ goal_allocations : "virtual split"
  holdings ||--|| general_allocations : "unallocated rest"
  holdings ||--o{ allocation_pending : "needs decision"
  goal_allocations }o--o{ goal_allocation_history : audited_by
  investment_goals ||--o{ goal_contributions : funded_by
  investment_goals ||--o{ goal_projections : projected
  holdings ||--o{ sip_schedules : "SIP into"
  benchmarks ||--o{ benchmark_values : priced_by
  users ||--o{ audit_logs : acts
```
(Reference/ML tables omitted from the diagram for legibility; see §3.)

## 2. Entity-by-entity design

### 2.1 Identity and tenancy
| Table | Key columns | Notes |
|---|---|---|
| `users` | id, email (citext, unique), password_hash (argon2id), is_active, last_login_at, failed_logins, locked_until | |
| `refresh_tokens` | id, user_id FK, token_hash, family_token_id, expires_at, revoked_at, replaced_by | rotation + reuse detection |
| `families` | id, name, base_currency (`INR`), settings JSONB (ai_enabled, default_policy_id…) | |
| `family_members` | id, family_id FK, display_name, relationship, `pan_enc bytea`, `pan_hash bytea`, `pan_last4 char(4)`, dob (for retirement goals), is_active | UNIQUE (family_id, pan_hash). **One person ↔ one PAN, mapped by name**: an import with an unknown PAN requires you to pick/create the member it belongs to. Dashboard aggregates all members by default with a per-name/PAN (masked) breakdown |
| `family_access` | id, user_id FK, family_id FK, role (`OWNER/EDITOR/VIEWER`), member_scope (`ALL` or list via `family_access_members` join), granted_by | UNIQUE (user_id, family_id) |
| `family_access_members` | access_id FK, member_id FK | PK composite |

### 2.2 Reference data
| Table | Key columns | Notes |
|---|---|---|
| `investment_sources` | id, code (`MFCENTRAL_CAS_XLSX`, `CAMS_CAS`, `KFIN_CAS`, `ASSETPLUS`, `GROWW`, `MANUAL`), name, parser_version, is_active | Extensible |
| `amcs` | id, name, amfi_name (as in NAVAll), short_name | UNIQUE name |
| `mutual_fund_schemes` | id, amc_id FK, **isin_growth** (nullable), isin_reinvest (nullable), amfi_code (unique), name, plan (`DIRECT/REGULAR`), option (`GROWTH/IDCW_PAYOUT/IDCW_REINVEST`), amfi_category, asset_class (`EQUITY/DEBT/HYBRID/GOLD/OTHER` – **our** taxonomy), is_active, source_updated_at | ISIN partial-unique where not null. Asset class assigned by a rule table from `amfi_category` |
| `scheme_aliases` | id, scheme_id FK, alias_normalised (unique), alias_raw, source_id FK, confidence, confirmed_by_user, confirmed_at | Learns CAS names → scheme; `confirmed_by_user=true` is authoritative |
| `benchmarks` | id, code, name, index_family (`NIFTY50_TRI`…), asset_class, provider | |
| `benchmark_values` | benchmark_id, value_date, value NUMERIC(18,4), source | PK (benchmark_id, value_date) |

### 2.3 Folios and holdings
| Table | Key columns | Notes |
|---|---|---|
| `folios` | id, family_id, member_id FK, amc_id FK, `folio_enc bytea`, `folio_hash bytea`, `folio_last4`, status | UNIQUE (member_id, amc_id, folio_hash) |
| `holdings` | id, family_id, member_id, folio_id FK, scheme_id FK, **units NUMERIC(20,6) (materialised, ≥0)**, units_as_of_txn_id/at, first_txn_date, status (`ACTIVE/EXITED`), **platform_id FK NULL**, platform_source (`USER/SUGGESTED_ARN/UNSET`) | UNIQUE (folio_id, scheme_id). A *holding* is the unit of allocation. `units` is a cache recomputed from `transactions`; CHECK `units >= 0` |
| `platforms` | id, code (`ASSETPLUS/GROWW/DIRECT/OTHER`), name, kind (`DISTRIBUTOR/DIRECT/OTHER`), is_active | You choose the platform per holding (UI dropdown); user-extendable list |
| `platform_arns` | id, platform_id FK, arn (unique), note | Optional: maps an `ARN-xxxxxx` seen in SIP descriptions to a platform; on import, holdings with a mapped ARN get `platform_id` *suggested* (never overriding a user choice) |
| `holding_split_rules` | id, holding_id FK, bucket_type (`GOAL/GENERAL`), goal_id NULL, percent NUMERIC(9,6), effective_from, superseded_at | Optional target % applied to **new units** only; Σ percent = 100 per active rule set (deferred check). See 11 |

### 2.4 Transactions
`transactions` (immutable ledger; corrections = void + new row)
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| family_id, member_id, holding_id | FK | holding resolved from folio × scheme |
| txn_date | date NOT NULL | |
| settlement_date | date NULL | not in this source |
| txn_type | enum | `PURCHASE, SIP_PURCHASE, REDEMPTION, SWITCH_IN, SWITCH_OUT, DIVIDEND_PAYOUT, DIVIDEND_REINVEST, BONUS, STP_IN, STP_OUT, SWP, TRANSFER_IN, TRANSFER_OUT, CHARGE, NON_FINANCIAL, OTHER` |
| units | NUMERIC(20,6) | signed (+in / −out), 0 for NON_FINANCIAL |
| nav | NUMERIC(18,6) NULL | |
| gross_amount | NUMERIC(18,2) | signed same as units, as reported |
| stamp_duty, stt, other_charges | NUMERIC(18,2) NULL | NULL = unknown (not 0) |
| net_cash_flow | NUMERIC(18,2) | **investor perspective**: purchase negative, redemption positive, switch/non-cash = 0 for portfolio flows (see 06 §4) |
| is_cash_flow | bool | false for switch legs, reinvests, bonus, non-financial |
| source_id, import_batch_id, import_row_id | FK | provenance |
| original_description | text | verbatim |
| raw_payload | jsonb | verbatim source row |
| fingerprint | bytea(32) | see 07 §4; UNIQUE (member_id, fingerprint) WHERE status='ACTIVE' |
| status | `ACTIVE/VOIDED` | |
| voided_at, voided_by_batch_id, void_reason | | rollback support |

`transaction_links` (id, link_type=`SWITCH`, out_txn_id, in_txn_id, amount_diff, lag_days, method `AUTO/MANUAL`, UNIQUE out, UNIQUE in).

### 2.5 NAV
| Table | Columns | Notes |
|---|---|---|
| `nav_history` | id, scheme_id FK, nav_date, nav NUMERIC(18,6), source (`AMFI`), source_batch_id, version int, is_current bool, recorded_at | UNIQUE (scheme_id, nav_date) WHERE is_current. Corrections insert a new version; the old row is flagged `is_current=false`, never updated/deleted |
| `nav_corrections` | id, nav_history_old_id, nav_history_new_id, reason, corrected_by, corrected_at | audit |
| `nav_update_logs` | id, started_at, finished_at, source, file_hash, rows_total, rows_inserted, rows_unchanged, rows_corrected, rows_unmapped, status, error | one per ingestion; unmapped list in `nav_update_unmapped` |
| `nav_update_unmapped` | log_id, amfi_code, isin, name | |

### 2.6 Snapshots and reconciliation
| Table | Columns | Notes |
|---|---|---|
| `cas_reported_holdings` | id, import_batch_id, holding_id (nullable until matched), scheme_name_raw, folio_raw_hash, units, invested_value, current_value, reported_returns, category_raw, as_of_date | **CAS-reported** data, kept apart from derived units; never edited |
| `holdings_snapshots` | holding_id, snap_date, units, nav, nav_date, market_value, invested_cost, is_stale_nav | PK (holding_id, snap_date); range-partitionable by year; powers historical valuation and ML features |
| `reconciliation_runs` | id, family_id, trigger (`IMPORT/MANUAL/NIGHTLY`), import_batch_id, started_at, summary JSONB | |
| `reconciliation_items` | run_id, holding_id, check (`UNITS_TXN_VS_CAS`, `VALUE_VS_NAV`, `COST_VS_REPORTED`, `ALLOC_INVARIANT`, `CONTROL_TOTAL`), expected, actual, diff, severity, status (`OPEN/ACK/RESOLVED`), note | mismatches are **flagged, never adjusted** |

### 2.7 Imports
| Table | Columns | Notes |
|---|---|---|
| `import_batches` | id, family_id, member_id (resolved from PAN), source_id, file_name, file_sha256, file_path, uploaded_by, uploaded_at, confirmed_at, rolled_back_at, status (`UPLOADED/PREVIEWED/CONFIRMED/FAILED/ROLLED_BACK`), period_from, period_to, parser_version, counts JSONB, control_totals JSONB | UNIQUE (family_id, file_sha256) warns on identical file re-upload (allowed but flagged) |
| `import_rows` | id, batch_id FK, sheet, row_number, row_kind (`HOLDING/TRANSACTION/HEADER`), raw JSONB, normalised JSONB, status (`NEW/DUPLICATE/SOFT_DUPLICATE/ERROR/WARNING/NON_FINANCIAL/NEEDS_RESOLUTION/SKIPPED_BY_USER`), issues JSONB (code, severity, message), resolution JSONB, fingerprint | **every** source row stored, whatever its status |
| `classification_rules` | id, source_id, priority, regex, txn_type, is_cash_flow, notes, active | data-driven description → type |

### 2.8 Goals and allocation
| Table | Columns | Notes |
|---|---|---|
| `investment_goals` | id, family_id, owner_member_id, name, category (`EDUCATION/RETIREMENT/HOME/MARRIAGE/EMERGENCY/OTHER`), priority, status, notes | |
| `goal_members` | goal_id, member_id, role (`OWNER/BENEFICIARY/CONTRIBUTOR`) | |
| `goal_targets` | id, goal_id, target_amount_today, target_date, inflation_mode (`FIXED/INFLATION_ADJUSTED`), inflation_rate, expected_return_conservative/base/optimistic, sip_step_up_pct, effective_from, superseded_at | **versioned**: edits create a new row |
| `goal_allocations` | id, goal_id FK, holding_id FK, units NUMERIC(20,6) | **current balance**; UNIQUE (goal_id, holding_id); CHECK units > 0 (row removed at zero) |
| `general_allocations` | holding_id PK/FK, units NUMERIC(20,6) | one row per holding; CHECK units ≥ 0 |
| `allocation_pending` | holding_id PK/FK, units, caused_by_txn_id, created_at | units *awaiting a user decision* after a redemption/switch shortfall (see §6) |
| `goal_allocation_history` | id, holding_id, event_type (`ALLOCATE/TRANSFER/RELEASE/AUTO_ON_PURCHASE/AUTO_ON_REDEMPTION/PENDING_CREATED/PENDING_RESOLVED/REVERSAL`), from_bucket_type, from_goal_id, to_bucket_type, to_goal_id, units, policy_id, policy_version, caused_by_txn_id, reason, actor_user_id, created_at | **append-only** (UPDATE/DELETE blocked by trigger); buckets are `GOAL/GENERAL/PENDING` |
| `allocation_policies` | id, family_id, name, version, rule (`PROPORTIONAL` *(proposed default)*, `GENERAL_FIRST_THEN_PENDING`, `ASK`, `NAMED_GOAL_ORDER`), params JSONB, is_default, created_by | policy used is stamped on each history row |
| `goal_contributions` | id, goal_id, member_id, kind (`PLANNED/ACTUAL`), amount, contribution_date, sip_schedule_id NULL, txn_id NULL, note | actual contributions may link to a transaction |
| `goal_projections` | id, goal_id, goal_target_id, as_of, scenario (`CONSERVATIVE/BASE/OPTIMISTIC`), assumptions JSONB, allocated_value, future_target, projected_corpus, wealth_gap, required_sip, extra_monthly, engine_version, created_at | immutable; history of estimates |

### 2.9 SIP
`sip_schedules`: id, family_id, member_id, holding_id, amount, frequency, day_of_month, start_date, end_date, status (`ACTIVE/PAUSED/ENDED/INFERRED`), origin (`INFERRED_FROM_TXNS/MANUAL`), instalments_total (from `N/361` pattern), distributor_arn, next_due_date, goal_id NULL. The CAS shows executed instalments only; schedules are **inferred** from transaction cadence and user-editable.

### 2.10 Capital-gains lots (derived)
`tax_lots`: id, holding_id, open_txn_id, open_date, units_open, units_remaining, cost_per_unit, status. Closed by `lot_disposals` (lot_id, close_txn_id, units, proceeds, cost, holding_days, gain, term `SHORT/LONG`). Fully recomputable; rebuilt on each import.

### 2.11 Audit
`audit_logs` (id, at, user_id, family_id, entity_type, entity_id, action, before JSONB, after JSONB, request_id, ip). Append-only. PII values in diffs are masked.

### 2.12 Reserved for AI (created Phase 11, not before)
`ml_model_versions` (id, name, version, kind, trained_at, params, metrics), `ml_forecasts` (id, scope_type, scope_id, as_of, horizon_days, model_version_id, quantiles JSONB, inputs_hash, disclaimer_kind), `ml_feature_snapshots` (scope, as_of, features JSONB). `reference_series` for macro data.

## 3. Relationships summary
* Family 1—N Member 1—N Folio 1—N Holding N—1 Scheme.
* Holding 1—N Transaction (ledger); Batch 1—N ImportRow 0..1—1 Transaction.
* Holding 1—N GoalAllocation N—1 Goal; Holding 1—1 GeneralAllocation; Holding 0..1 AllocationPending.
* Goal 1—N GoalTarget (versioned) / Projection (immutable) / Contribution.

## 4. Indexing strategy
| Table | Index | Purpose |
|---|---|---|
| transactions | `(holding_id, txn_date, id)` | ledger replay, FIFO |
| transactions | `(member_id, txn_date DESC)` | member timeline |
| transactions | `(family_id, txn_date DESC)` | family timeline / recent txns |
| transactions | **UNIQUE** `(member_id, fingerprint) WHERE status='ACTIVE'` | idempotent import |
| transactions | `(import_batch_id)` | rollback |
| transactions | partial `(holding_id) WHERE txn_type='SIP_PURCHASE' AND status='ACTIVE'` | SIP analytics |
| nav_history | **UNIQUE** `(scheme_id, nav_date) WHERE is_current`; `(nav_date)` | latest/as-of NAV lookups (`ORDER BY nav_date DESC LIMIT 1`) |
| mutual_fund_schemes | UNIQUE `amfi_code`; partial UNIQUE `isin_growth`, `isin_reinvest`; trigram GIN on `lower(name)` (`pg_trgm`) | AMFI map + fuzzy match |
| scheme_aliases | UNIQUE `alias_normalised` | |
| holdings | UNIQUE `(folio_id, scheme_id)`; `(member_id)`; `(family_id) WHERE status='ACTIVE'` | |
| folios | UNIQUE `(member_id, amc_id, folio_hash)`; `(folio_hash)` | match on import |
| family_members | UNIQUE `(family_id, pan_hash)` | |
| holdings_snapshots | PK `(holding_id, snap_date)`; BRIN `(snap_date)` | history |
| import_rows | `(batch_id, row_number)`; `(batch_id, status)`; `(fingerprint)` | preview filtering |
| goal_allocations | UNIQUE `(goal_id, holding_id)`; `(holding_id)` | invariant check |
| goal_allocation_history | `(holding_id, created_at)`; `(goal_id, created_at)` | goal history |
| goal_projections | `(goal_id, as_of DESC)` | |
| audit_logs | `(entity_type, entity_id, at DESC)`; `(user_id, at DESC)` | |

Every FK column gets an index (lesson from past perf work: unindexed FKs bite on joins/deletes). A CI test fails if any FK lacks a covering index.

## 5. Integrity constraints (selected)
* `transactions`: `CHECK (sign(units)=sign(gross_amount) OR units=0 OR gross_amount=0)`; `CHECK (txn_type<>'NON_FINANCIAL' OR (units=0 AND gross_amount=0))`; `CHECK ((status='VOIDED') = (voided_at IS NOT NULL))`.
* `holdings.units >= 0`; `general_allocations.units >= 0`; `goal_allocations.units > 0`; `allocation_pending.units > 0`.
* `goal_targets`: `target_amount_today > 0`, `target_date > effective_from`, rates between −0.5 and 1.
* Composite FKs keep `family_id` consistent between member, holding, transaction.
* `import_batches` state machine enforced by CHECK + service; `ROLLED_BACK` requires `rolled_back_at`.
* Append-only enforcement: `BEFORE UPDATE OR DELETE` trigger raising exception on `goal_allocation_history`, `audit_logs`, `goal_projections`, `nav_history` (except flipping `is_current`), `import_rows` after confirm.
* Encrypted columns: `bytea` with `CHECK (octet_length(...) >= 29)` (nonce+tag+data) to catch accidental plaintext.

## 6. The allocation invariant (how it is enforced)
Requirement: **holding units = Σ goal units + General units**. We add a third explicit bucket, `PENDING`, so the invariant never has to be "temporarily false".

> **Corrected in Phase 6.** `PENDING` is an *unresolved debit* (units the goals still hold on paper but that already left the holding), so it is **subtracted**, not added. The original `+ pending` contradicted worked example A2 in doc 11.


```
holdings.units  =  Σ goal_allocations.units
                +  general_allocations.units
                -  allocation_pending.units
```
Enforcement, defence in depth:
1. **Service layer**: all allocation mutations in `AllocationService`, one transaction, `SELECT … FOR UPDATE` on the `holdings` row first.
2. **Deferred constraint trigger** on `goal_allocations`, `general_allocations`, `allocation_pending` **and** `holdings` (`CONSTRAINT TRIGGER … DEFERRABLE INITIALLY DEFERRED`): at COMMIT recompute the sum for each touched `holding_id` and raise if unequal. A bug cannot commit a violation.
3. **Nightly integrity job** writes `reconciliation_items(check='ALLOC_INVARIANT')`.

Transaction effects on allocation (all policy-stamped in history):
| Event | Default effect | If policy cannot decide |
|---|---|---|
| Purchase / SIP | +units by the holding's `holding_split_rules` if one exists; else to the linked goal if the SIP has `goal_id` (`AUTO_ON_PURCHASE`); else **General** | — |
| Switch-in (paired) | destination units mirror the buckets debited at the source, pro rata | unpaired ⇒ General + warning |
| Redemption / switch-out | Per family policy (proposed default `PROPORTIONAL`: every bucket loses units pro rata, largest-remainder rounding at 6 dp). `GENERAL_FIRST_THEN_PENDING` and `ASK` move the undecided part to **PENDING** and raise a decision task | The undecided units are recorded as a pending deficit (subtracted), so the invariant holds; goal values are provisional until decided → visible, never assumed |
| Import rollback | Reverse the auto events in reverse order (`REVERSAL`); refuse and require decision if user allocations made after the batch depend on those units | |

The policy is chosen explicitly by the family owner (Phase 6 asks on first use) and stamped with its version on every history row. Percent vs units rationale: 11-goal-split-methods.md.

## 7. Migration strategy
* **Alembic**, linear history, one revision per change set, naming `YYYYMMDD_HHMM_<slug>`; autogenerate then hand-review; raw SQL via `op.execute` for triggers/partial indexes/enum changes.
* Phase mapping: P2 baseline (`users, families, family_members, family_access, audit_logs`, extensions `pgcrypto, pg_trgm, citext`) → P3 imports/transactions/holdings → P4 NAV/snapshots → P6 goals/allocation → P7 projections → P8 SIP/access scoping → P11 ML tables.
* Every migration has `downgrade()`; CI runs `upgrade head → downgrade base → upgrade head` on an empty DB, and `alembic check` for model/migration drift.
* Expand-then-contract for breaking changes; data migrations separate from DDL revisions and idempotent.
* Seed data (investment sources, classification rules, asset-class map, default policy) via migrations marked as data revisions, **never** sample portfolio data.
* Backups before any production migration (Phase 10 runbook).
