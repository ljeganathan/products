# 05 – API Design (`/api/v1`)

## 1. Conventions
| Topic | Rule |
|---|---|
| Versioning | URL prefix `/api/v1`; OpenAPI 3.1 auto-generated; TypeScript types generated from it |
| Auth | `Authorization: Bearer <access JWT>`; refresh via httpOnly cookie |
| Money / units / NAV | JSON **strings** (`"1499.93"`), never numbers. Rates as strings (`"0.100527"`) |
| Dates | `YYYY-MM-DD`; instants ISO-8601 UTC |
| Pagination | `?limit=50&cursor=…` (keyset) for ledgers; `?page&page_size` allowed for small lists. Envelope: `{items, next_cursor, total?}` |
| Filtering | `member_id[]`, `from`, `to`, `scheme_id`, `txn_type[]`, `goal_id`, `q` |
| Errors | RFC 7807 `application/problem+json`: `{type, title, status, detail, code, errors:[{field, message}], request_id}`; stable machine `code`s (e.g. `IMPORT_UNKNOWN_TXN_TYPE`, `ALLOCATION_EXCEEDS_HOLDING`) |
| Idempotency | `Idempotency-Key` header supported on `POST /imports/*/confirm`, allocation POSTs |
| AuthZ | Each endpoint declares `(resource, level)`; consolidated endpoints are scoped in SQL to the caller's permitted members |
| PII | PAN/folio masked in all responses; `POST /family/members/{id}/reveal-pan` (audited, rate-limited) |
| Rate limits | login 5/min/IP; upload 10/hour/user |
| Estimates | any projection/forecast payload includes `"kind":"ESTIMATE"`, `assumptions`, `engine_version`, `disclaimer` |

## 2. Endpoints
Legend: **[S]** = from your suggested list; **[+]** = added.

### Authentication
| Method | Path | Notes |
|---|---|---|
| POST | `/auth/login` [S] | `{email,password}` → `{access_token, expires_in}` + refresh cookie |
| POST | `/auth/refresh` [S] | rotates refresh token |
| POST | `/auth/logout` [S] | revokes token family |
| GET | `/auth/me` [+] | user + accessible families/members + role |

### Family
| Method | Path | Notes |
|---|---|---|
| GET | `/family` [S] | |
| GET / POST | `/family/members` [S] | create member (name, relationship, PAN optional) |
| GET / PATCH | `/family/members/{id}` [+] | |
| POST | `/family/access` [+] | grant access (Owner) – Phase 8 |
| POST | `/family/members/{id}/reveal-pan` [+] | audited |

### Imports
| Method | Path | Notes |
|---|---|---|
| POST | `/imports/cas/upload` [S] | multipart; returns `batch_id`, status `PREVIEWED`, summary. Parses and validates, **writes only import tables**, never ledger tables |
| GET | `/imports/{batch_id}/preview` [S] | counts by status, control-total check, per-holding reconciliation preview, switch pairs, unresolved items; paged rows `?status=ERROR` |
| GET | `/imports/{batch_id}/rows` [+] | paged row-level detail (raw + normalised + issues) |
| POST | `/imports/{batch_id}/resolutions` [+] | resolve ambiguities: map scheme→ISIN, unknown txn type→canonical type, ambiguous folio, soft-duplicate keep/skip |
| POST | `/imports/{batch_id}/confirm` [S] | blocked while `NEEDS_RESOLUTION` or `ERROR` rows remain unless `accept_errors=[row ids]` explicitly passed; single transaction |
| POST | `/imports/{batch_id}/rollback` [S] | `{reason}`; voids batch transactions, reverses auto allocation events; refuses with `409 ROLLBACK_BLOCKED` + details if dependent user allocations exist |
| GET | `/imports/history` [S] | batches, status, counts, who/when |
| GET | `/imports/{batch_id}/reconciliation` [+] | reconciliation report (also CSV export) |

### Portfolio
| Method | Path | Notes |
|---|---|---|
| GET | `/portfolio/summary` [S] | `?member_id[]&as_of` invested, value, P/L, XIRR, as-of NAV date, stale flag |
| GET | `/portfolio/holdings` [S] | per holding: units, NAV, value, cost, P/L, XIRR, allocation split (goal/general/pending) |
| GET | `/portfolio/transactions` [S] | ledger, keyset-paged |
| GET | `/portfolio/performance` [S] | time series valuation vs invested; `?granularity=daily|monthly` |
| GET | `/portfolio/holdings/{id}` [+] | detail incl. lots, reconciliation status |
| GET | `/reconciliation/issues` [+] | open mismatches; PATCH to acknowledge/resolve with note |

### NAV and schemes
| Method | Path | Notes |
|---|---|---|
| GET | `/schemes?q=` [+] | search; `/schemes/{id}/nav?from&to` |
| POST | `/nav/refresh` [+] | admin: trigger AMFI ingestion; `GET /nav/update-logs` |
| POST | `/schemes/{id}/aliases` [+] | confirm CAS name → scheme mapping |

### Goals and allocation
| Method | Path | Notes |
|---|---|---|
| GET / POST | `/goals` [S] | |
| GET / PUT / DELETE | `/goals/{goal_id}` [S/+] | PUT creates a new `goal_targets` version; DELETE only if no units allocated (else must release first) |
| POST | `/goals/{goal_id}/allocations` [S] | `{holding_id, units, source: GENERAL|goal_id}` → validated, locked, audited |
| POST | `/goals/{goal_id}/transfers` [S] | `{holding_id, units, to_goal_id|GENERAL}` |
| POST | `/goals/{goal_id}/release` [+] | release units back to General |
| GET | `/goals/{goal_id}/projection` [S] | `?scenario&as_of`; optional `POST` with what-if overrides (not persisted) |
| GET | `/goals/{goal_id}/history` [S] | allocation history |
| GET / POST | `/goals/{goal_id}/contributions` [+] | |
| GET | `/allocations/holdings/{holding_id}` [+] | split table for the allocation manager |
| GET | `/allocations/pending` [+] | decisions needed after redemptions/switches; `POST /allocations/pending/{holding_id}/resolve` `{distribution:[{goal_id|GENERAL, units}]}` |
| GET / PUT | `/allocation-policies` [+] | |
| GET / PUT | `/allocations/holdings/{holding_id}/split-rule` [+] | target % for new units; `POST …/resplit` re-splits existing units (audited) |
| POST | `/goals/{goal_id}/allocations` accepts `units` **or** `percent` | percent converted to units server-side (largest remainder), response returns both |
| GET / POST / PATCH | `/platforms`, `/platforms/arns` [+] | platform list and ARN→platform map |
| PATCH | `/portfolio/holdings/{id}/platform` [+] | choose the platform for a holding |

### SIP
| GET / POST / PATCH | `/sips` [+] | inferred + manual schedules; `GET /sips/upcoming`; `GET /sips/{id}/performance` |

### Analytics
| Method | Path | Notes |
|---|---|---|
| GET | `/analytics/xirr` [S] | `?scope=family|member|scheme|goal|sip&id&from&to`; returns value, flows used count, method, warnings |
| GET | `/analytics/cagr` [S] | |
| GET | `/analytics/allocation` [S] | `?by=amc|member|asset_class|scheme` |
| GET | `/analytics/benchmarks` [S] | `?benchmark=&scope=` same-cash-flows-in-index comparison |
| GET | `/analytics/wealth-gap` [S] | all goals, scenario selector |
| GET | `/analytics/concentration` [+] | HHI, top-N, overlap flags |
| GET | `/analytics/returns-summary` [+] | FD-style view: gain ₹/%, effective annual rate, avg gain/month, trailing returns; `?scope&id&as_of` |
| GET | `/analytics/fd-comparison` [+] | `?scope&id&fd_rate=0.07&compounding=quarterly` → FD value, FD gain, MF gain, excess over FD |
| POST | `/tools/fd-calculator` [+] | stateless what-if: amount/SIP, rate, tenure, compounding → maturity & interest (Phase 7) |
| GET | `/analytics/realised` [+] | realised P&L by FY |

### Reports
| GET | `/reports/family-portfolio` [S] | `?format=json|xlsx|pdf` |
| GET | `/reports/goal-performance` [S] | |
| GET | `/reports/transactions` [S] | |
| GET | `/reports/capital-gains` [S] | `?fy=2025-26` |

### System
`GET /health` (liveness), `GET /health/ready` (DB + migrations head), `GET /meta/version`.

## 3. Key payload examples
`POST /imports/cas/upload` → `201`
```json
{
  "batch_id": "…", "status": "PREVIEWED",
  "member": {"id": "…", "match": "PAN_MATCHED|NEW_MEMBER_REQUIRED", "pan_masked": "XXXXXX…E"},
  "period": {"from": "2023-01-01", "to": "2026-12-14"},
  "counts": {"rows": 325, "new": 0, "duplicate": 0, "non_financial": 13, "error": 0, "warning": 0, "needs_resolution": 0},
  "control_totals": {"invested": {"reported": "…", "derived": "…", "ok": true}, "units_by_holding_ok": 23, "units_by_holding_mismatch": 0},
  "switch_pairs": {"paired": 4, "unpaired": 0},
  "can_confirm": true
}
```
`POST /goals/{id}/allocations` error:
```json
{"type":"…/allocation-exceeds-holding","title":"Allocation exceeds available units","status":422,
 "code":"ALLOCATION_EXCEEDS_HOLDING","detail":"Requested 40.000000, available in General 30.000000","request_id":"…"}
```
