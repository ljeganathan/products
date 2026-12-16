# 08 – Phase-wise Implementation Breakdown

Rule: one phase at a time; each ends with demo + tests + docs update + **your approval** before the next starts.
Every phase's exit gate: CI green (lint, mypy, pytest, vitest, `alembic upgrade/downgrade` roundtrip), docs updated, no PII in logs.

| Phase | Scope | Key deliverables | Exit criteria (tests) |
|---|---|---|---|
| **1** *(this)* | Requirements, inspection, architecture, DB, API, calc specs | `docs/phase1/*` | Your approval; open questions in 09 answered |
| **2** Foundation | Monorepo (`backend/`, `frontend/`, `deploy/`), FastAPI skeleton, SQLAlchemy 2 + Alembic baseline, Docker Compose (db/api/web), `/health`, `/health/ready`, Vite+TS+Tailwind+shadcn shell with router, axios client, OpenAPI→TS types, CI, `.env.example`, minimal auth tables + login stub for dev | `docker compose up` gives working stack; web page shows API + DB status | Health tests; migration roundtrip; lint/type clean; secrets not in repo |
| **3** CAS import | Parser, normaliser, classifier, matching (AMFI-lite scheme master stub from `NAVAll.txt`), fingerprint/dedup, switch pairing, preview, resolutions, confirm, rollback, history, reconciliation report, import UI (upload → preview → resolve → confirm) | Working import on **your real workbook** | The 9 acceptance criteria in 07 §8; golden-file tests with an **anonymised** fixture; property test: parse→normalise is lossless against `raw` |
| **4** Portfolio & NAV | AMFI NAV daily + historical backfill, scheme/ISIN mapping UI, correction history, update logs, holdings valuation, daily snapshots, family consolidation, dashboard v1 | Accurate family dashboard (value, invested, P/L, allocation) | NAV idempotence; stale-NAV flag; Σ member = family; value matches CAS `Current Value` within NAV-date tolerance |
| **5** Analytics | XIRR/CAGR/absolute/realised (FIFO lots), scheme & SIP performance, historical valuation, benchmark replay, concentration | Tested analytics module + UI | Reference tests X1–X5, C1, R1, F1–F5 (FD-style view); cross-check vs scipy & spreadsheet; property tests |
| **6** Goals & allocation | Goal CRUD (versioned targets), allocation manager (allocate/transfer/release), pending-decision workflow, policies, history, deferred invariant trigger | Working allocation manager | A1–A2; Hypothesis invariant tests; concurrency test (two simultaneous allocations); DB-level violation attempt rejected |
| **7** Projections | Fixed/inflation targets, 3 scenarios, SIP/wealth gap, persisted projections, wealth-gap dashboard, formula docs | Planning engine | G1–G7; monotonic scenario property; "estimate" labelling checked in UI tests |
| **8** Family & SIP | Member mgmt, per-member vs consolidated reports, SIP inference/tracking/upcoming, access scoping | Family portfolio mgmt | AuthZ matrix tests (member A cannot read member B through any endpoint incl. aggregates) |
| **9** Reports, security, QA | Excel/PDF exports, real auth hardening (refresh rotation, lockout), audit log UI, backup/restore scripts + restore drill, capital-gains report, security review (OWASP ASVS L2 checklist), coverage targets | Production-ready candidate | Restore drill passes; dependency/vuln scan clean; pen-test checklist; ≥90 % coverage on `domain/` |
| **10** Deployment | **Local Docker** (hardened production-like compose, Nginx, pg_dump schedule + retention, structured logging, basic monitoring, runbook). Internet hosting/HTTPS decision deferred (your Q6) | Runs locally in Docker | Smoke tests; backup restore verified into a fresh container |
| **11+** AI (future) | See 03 §8: back-test harness, statistical baselines, probabilistic goal projection, LLM narrative insights (de-identified), anomaly flags | Optional | Walk-forward back-tests beat naive baseline or the feature stays off; privacy gateway tests |

## Phase 2 detailed task list (first to be built after approval)
1. Repo layout + tooling (uv or pip-tools, ruff, mypy, pytest; pnpm/npm, eslint, vitest).
2. Compose: `postgres:16` (named volume, healthcheck), `api`, `web`; `.env.example`; separate `compose.dev.yml` / `compose.prod.yml`.
3. Config via pydantic-settings; secrets from env/Docker secrets.
4. SQLAlchemy 2.x base, naming convention for constraints, UUID/timestamps mixins, Alembic env wired to metadata, baseline migration with extensions.
5. `/health` (process), `/health/ready` (DB `SELECT 1` + alembic head match).
6. Frontend shell with 14 nav sections as placeholder routes (no fake data), API status badge.
7. CI workflow.
**Environment note:** on this machine Docker Desktop's engine was not running and `psql` is not installed; Docker Desktop must be started before Phase 2 verification (Python 3.11.0 and Node 24 are present).

## Testing strategy
| Level | Tooling | Scope |
|---|---|---|
| Unit (pure) | pytest, Hypothesis | `domain/` calculators, parsers, classifiers |
| DB integration | pytest + real PostgreSQL (testcontainers/compose), transaction-per-test | constraints, triggers, indexes, migrations |
| API | pytest + httpx | authz matrix, validation, error shapes |
| Golden/regression | anonymised real CAS fixture | import end-to-end |
| Frontend | vitest + Testing Library; Playwright smoke (Phase 9) | forms, formatting, critical flows |
| Non-functional | locust/pgbench smoke, `pip-audit`, `npm audit`, bandit | Phase 9 |
Test data policy: fixtures are synthetic or irreversibly anonymised; **real PAN/folio/name never committed**; no dummy data inside production code paths.
