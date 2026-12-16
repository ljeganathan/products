# WealthPilot – Phase 1: Requirements and Architecture

Status: **awaiting your approval. No application code has been written (Phase 2 not started).**

| # | Document | Contents |
|---|---|---|
| 01 | [Requirements](01-requirements.md) | Scope, roles, functional/non-functional requirements, AI-readiness |
| 02 | [CAS workbook inspection](02-cas-workbook-inspection.md) | Sheets, layout, formats, missing fields, transaction types, special cases |
| 03 | [Architecture](03-architecture.md) | Components, layering, security, money handling, AI enablement hooks |
| 04 | [Database design](04-database-design.md) | ER diagram, tables, indexes, constraints, allocation invariant, migrations |
| 05 | [API design](05-api-design.md) | `/api/v1` conventions and endpoints |
| 06 | [Financial calculations](06-financial-calculations.md) | XIRR, CAGR, P/L, projections, with independently computed test values |
| 07 | [Import and reconciliation](07-import-reconciliation.md) | Pipeline, dedup, rollback, reconciliation, Phase 3 acceptance criteria |
| 08 | [Implementation plan](08-implementation-plan.md) | Phases 2–11, exit criteria, testing strategy |
| 09 | [Decisions, risks, open questions](09-risks-and-open-questions.md) | Your answers mapped to design changes, 4 small open items, risk register |
| 10 | [Platform API feasibility](10-integration-feasibility.md) | Can we pull data from MF Central / Groww / AssetPlus / AA / AMFI? |
| 11 | [Goal split: % vs units](11-goal-split-methods.md) | Recommended hybrid method, policies, test cases |

Revision 2 (2026-12-14): incorporated your answers to Q1–Q11, added docs 10–11.
