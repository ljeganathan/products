# 03 – System Architecture

## 1. Context
```
 Browser (React SPA) ──HTTPS──► Nginx ──► FastAPI (uvicorn, 2+ workers) ──► PostgreSQL 16
                                   │              │
                                   │              ├─► Job runner (APScheduler in a separate `worker` container)
                                   │              │      • AMFI NAV daily  • snapshots  • integrity checks  • (future) ML jobs
                                   │              └─► Object storage: uploaded CAS files (local volume v1, S3-compatible later)
                                   └─► serves static SPA build
 External (outbound only): AMFI (NAV), benchmark data source, (future) Claude API for narrative insights
```
Compose services: `db`, `api`, `worker`, `web` (dev: Vite; prod: Nginx static), `nginx` (prod), `backup` (pg_dump cron, Phase 9/10).

## 2. Backend layering (strict, enforced by import-linter in CI)
```
app/
  api/v1/        routers: parse request → call service → map to response schema. No business logic.
  schemas/       Pydantic request/response models (never ORM objects)
  services/      use-cases & transactions (ImportService, AllocationService, GoalService, ...)
  domain/        PURE python, no DB/HTTP imports: money types, calculators, policies
    finance/     xirr.py, cagr.py, projections.py, lots.py (FIFO), returns.py
    importing/   parsers/ (mfcentral_xlsx.py), normaliser.py, classifier.py, fingerprint.py, switch_pairing.py, matching.py
    allocation/  policy.py (redemption allocation policies), invariants.py
  repositories/  SQLAlchemy queries; the only layer touching sessions
  models/        SQLAlchemy 2.x declarative models
  integrations/  amfi.py, benchmarks.py, (future) llm.py
  ml/            (empty in v1) ForecastProvider interface, feature builders  — see §8
  core/          config, security (argon2, jwt, crypto), logging, errors, deps
  jobs/          scheduled tasks
alembic/         migrations
tests/           unit (domain), integration (db), api, golden-file (real CAS fixtures, anonymised)
```
Rules: `domain/` imports nothing from the rest; `api` → `services` → `repositories`/`domain`; calculators take plain `Decimal`/`date` inputs and return plain results, so they are testable without a DB and reusable by a future ML module.

## 3. Frontend structure
```
src/
  app/ (router, providers)   features/<module>/ (api hooks, components, pages)
  components/ui (shadcn)     lib/ (axios client, formatters, query keys)
  types/ (generated from OpenAPI via openapi-typescript — single source of truth)
```
* React Router, Axios (interceptor: attach access token, single-flight refresh), TanStack Query for server state (added to the mandated stack; Axios remains the HTTP client), React Hook Form + Zod for forms, Recharts for charts.
* **No financial calculation in the UI**: UI only formats. All numbers arrive from the API as **strings** (decimal) and are displayed with `Intl.NumberFormat('en-IN')`; no `parseFloat` for money.
* Indian formatting: ₹, lakh/crore grouping, `dd-MMM-yyyy`.
* Sensitive fields arrive masked (`XXXXXX246`); "Reveal" is an explicit audited API call.

## 4. Money and number handling
| Layer | Representation |
|---|---|
| DB | `NUMERIC(18,2)` money; `NUMERIC(20,6)` units; `NUMERIC(18,6)` NAV; `NUMERIC(9,6)` rates |
| Python | `decimal.Decimal`, context precision 28, `ROUND_HALF_EVEN` only at presentation boundaries; amounts quantised to paise on persist |
| JSON | decimals serialised as strings |
| XIRR solver | only place using float64 (Brent's method with Decimal-based NPV verification of the root); result quantised to 6 dp |

## 5. Security architecture
* **Auth**: Argon2id; access JWT (15 min) in memory; refresh token (rotating, hashed in DB, 7 d, reuse-detection revokes family) in httpOnly+Secure+SameSite=Strict cookie; login rate limit + lockout backoff.
* **AuthZ**: dependency `require_member_access(member_id, level)` on every endpoint touching member data; consolidated endpoints filter to the caller's permitted members **in SQL**, not after the fact.
* **PII at rest**: PAN, folio, (optionally mobile/e-mail) AES-256-GCM encrypted in app layer; per-record random nonce; key ID stored for rotation; `HMAC-SHA256(pepper, normalised_value)` blind index for equality lookup; last-4 stored for display. Keys from env/Docker secret, never in repo.
* **Uploads**: size cap (10 MB), extension+magic-byte check, openpyxl read-only mode, row cap, parse in worker thread with timeout; files stored under random names, SHA-256 recorded.
* **Logging**: structured JSON; PII scrubber filter; no request bodies for import endpoints.
* **LLM boundary** (future): `ml/` and `integrations/llm.py` receive only de-identified aggregates (see §8.3).
* **Audit**: `audit_logs` (who, when, entity, action, before/after diff JSONB, request id, IP).

## 6. Transactions and concurrency
* One service call = one DB transaction (`session.begin()`); import confirm and rollback are single transactions.
* Allocation changes lock the holding row `SELECT … FOR UPDATE` before writing; invariant also guarded by a **deferred constraint trigger** (04 §6) so a bug in the service layer cannot persist a violation.
* Idempotency: import confirm keyed by `batch_id` + state machine (`UPLOADED → PREVIEWED → CONFIRMED | FAILED`, `CONFIRMED → ROLLED_BACK`); repeated confirm is a no-op.
* Derived tables (`holdings.units`, `tax_lots`, snapshots) are **recomputable** from the ledger; a repair job rebuilds and diffs them.

## 7. Technology decisions and deviations
| Topic | Decision | Why |
|---|---|---|
| XIRR | Own implementation in `domain/finance/xirr.py` | `numpy-financial` has IRR/NPV/PMT but **no XIRR (dated flows)**; it is still used for `pmt/fv/nper` cross-checks in tests |
| Pandas | Parsing/ETL only, not for money maths | Float64 default; all values converted to `Decimal` immediately |
| SciPy | Test-only dependency (reference `brentq`/`newton`) | Independent verification of own solver |
| TanStack Query | Added | Cache/invalidations for server state; stack list otherwise unchanged |
| PDF export | WeasyPrint or ReportLab (decide Phase 9) | |
| Scheduler | APScheduler in `worker` container | No broker needed for v1; Celery/Arq if load grows |
| Python | 3.11+ (3.11.0 on this machine; target 3.12 image) | |

## 8. AI enablement (future) – architecture hooks built now
Principle: **prediction is an add-on that reads the same audited ledger; it never writes financial facts.** Nothing below is built before Phase 11, but v1 must not preclude it.

### 8.1 What v1 must capture so ML is possible later
| Need | v1 provision |
|---|---|
| Long NAV history per scheme | `nav_history` full history backfill (AMFI historical) – not just latest NAV |
| Daily portfolio state | `holdings_snapshots` daily (units, value, NAV used) |
| Cash-flow behaviour | Normalised `transactions` incl. SIP/lump/redemption typing |
| Benchmarks & macro | `benchmark_values` history; room for CPI/rates series (`reference_series`, F) |
| Goal assumptions as of a date | `goal_projections` store the full assumption set + engine version, so predictions can later be back-tested against what actually happened |
| Reproducibility | Calculators are pure functions with a `ENGINE_VERSION` constant |

### 8.2 Planned capabilities (Phase 11+, in increasing risk)
1. **Explainable insights** (LLM, narrative only): "why did my XIRR fall", goal-risk summaries. Input = computed numbers, not raw data.
2. **Probabilistic goal projection**: Monte-Carlo / bootstrap over historical scheme/benchmark returns → probability of reaching target, replacing single-point Base/Optimistic/Conservative.
3. **Return/volatility forecasting** per scheme/asset class (statistical baselines first: historical mean/vol, EWMA, GARCH-style; ML only if it beats baselines in walk-forward back-tests).
4. **Anomaly & behaviour flags**: missed SIPs, concentration drift, overlap between funds, redemption-timing patterns.
5. **Recommendation-style outputs** (rebalancing suggestions) – last, and only with regulatory/disclaimer review.

### 8.3 Technical hooks
* `ml/interfaces.py`: `ForecastProvider(Protocol)` → `forecast(series_id, horizon, as_of) -> ForecastResult(quantiles, model_version, assumptions)`; implementations pluggable (statistical, scikit-learn, external).
* Reserved tables (created in Phase 11 migration, shown in 04 §3.12): `ml_model_versions`, `ml_forecasts`, `ml_feature_snapshots`. Every forecast row stores `as_of`, `model_version`, inputs hash, quantiles → auditable and back-testable.
* **Provider**: OpenAI (your choice) behind the same provider interface, so it can be swapped. API key only via env/Docker secret (`OPENAI_API_KEY`), never in git, DB or logs; not needed until Phase 11.
* **Privacy**: de-identification gateway `ml/privacy.py` — only scheme-level / bucket-level aggregates and ratios leave the DB layer; member names, PAN, folio, e-mail never; send numbers and scheme names only, with opt-in per family setting `ai_enabled` (default off).
* **Honesty guardrails**: every AI/forecast output carries `kind=ESTIMATE`, model version, horizon, and a disclaimer; UI labels it; it never changes holdings, allocations or reconciled values. Back-test scorecards (hit-rate, calibration) stored and shown next to forecasts.
* Feature flags in `settings` (`ai_enabled`, `ai_provider`).
