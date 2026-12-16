# 09 – Decisions, Risks and Open Questions

## A. Your answers and how they changed the design
| # | Your answer | Design consequence |
|---|---|---|
| Q1 | One file per PAN; dashboard shows **all PANs**; PAN mapped to the user name | Each `family_member` = a person with a name and one PAN (stored encrypted, shown masked as `XXXXXX123E`). Importing a file whose PAN is unknown opens a "map this PAN to a member" step (pick existing name or create one) — never auto-created. Dashboard defaults to **all members/PANs combined**, with a per-PAN/name breakdown and filter. See 01, 04 §2.1, 07 §2.5 |
| Q2 | Option to choose which platform a fund is on | New `platforms` + `platform_arns` tables and `holdings.platform_id` (user-selected, with a suggestion from `ARN-…` codes). Filters/reports by platform. See 04 §2.3 |
| Q3 | No idea | Proposal in **11-goal-split-methods.md**: hybrid (units stored, % as input), default policy `PROPORTIONAL`. **Needs your confirmation** |
| Q4 | Not sure | Keep placeholders (Conservative 8 %/7 % infl., Base 10 %/6 %, Optimistic 12 %/5 %), editable per goal and as family defaults; shown clearly as assumptions. Review in Phase 7 |
| Q5 | Multi-user login for future | Multi-user is in the schema from Phase 2 (`users`, `family_access`, per-member scoping). Phase 2 ships a single owner login; extra users are enabled in Phase 8 |
| Q6 | Local Docker for now | Dev + "local production-like" compose on this machine; HTTPS/hosting decision deferred. Phase 10 reduced to local hardened compose + documented path to a host |
| Q7 | Not sure | Benchmarks postponed: Phase 5 ships XIRR/CAGR/allocation first; benchmark comparison is the last, optional item and needs a data source decision then |
| Q8 | Later | Capital-gains report deferred (FIFO lots still built, as realised P/L needs them) |
| Q9 | Mutual funds only | Confirmed |
| Q10 | OpenAI API key | AI provider = OpenAI behind the `ForecastProvider`/LLM interface. Key lives only in `.env`/Docker secret (never in git, never in the DB or logs); only de-identified aggregates are sent; opt-in flag `ai_enabled` stays off until Phase 11. See 03 §8 |
| Q11 | Keep as sub-folder; don't touch other products | WealthPilot stays in `products/WealthPilot/`. All files and git ignore rules stay inside it; nothing outside this folder is modified |
| + | Split a scheme across goals: which is better | See 11: **units stored, percentages as input/display** |
| + | API to pull platform data | See 10: no usable official API for personal MF holdings from MF Central / Groww / AssetPlus; CAS upload remains primary; AMFI for NAV |

### Confirmed by you (2026-12-14)
1. Hybrid split with `PROPORTIONAL` default redemption policy: **yes**.
2. One PAN per family member: **yes**.
3. Initial platforms AssetPlus, Groww, Direct, Other: **yes**.
4. De-identified numeric aggregates may go to OpenAI in Phase 11 (nothing before): **yes**.

### New request added
FD-style gain calculation (how much am I earning, compared with an FD): specified in 06 §7A, requirement AN-5. Default FD rate 7 %, quarterly compounding, editable.

## B. Risks
| # | Risk | L / I | Mitigation |
|---|---|---|---|
| R1 | **Privacy**: workbook (PAN, mobile, e-mail, folios) is untracked in a git repo that may be pushed | Med / **High** | `.gitignore` rule in `WealthPilot/`; anonymised fixtures only; consider moving the file out of the repo; encryption + masking |
| R2 | No ISIN in CAS ⇒ scheme-mapping errors (Direct/Regular, Growth/IDCW, renamed/merged schemes) | Med / High | AMFI master, alias table, thresholds, user confirmation, no auto-merge across plan/option |
| R3 | Transaction sheet lacks folio ⇒ ambiguity if a scheme is in two folios | Low / Med | Resolution queue; `F.No` cross-check on switches |
| R4 | Source format changes | Med / Med | Label-based parsing, versioned parser, rules in DB, unknown ⇒ block |
| R5 | Other CAS variants (dividends, stamp duty, mergers, NFO, segregated portfolio) not in this sample | High / Med | Parser interface; fixtures per variant; unknown types blocked |
| R6 | XIRR numerical edge cases | Med / Med | Bracketed Brent + Decimal check, `null` + reason, no annualising < 1 yr |
| R7 | Statement starts 2024-03 for some holdings: realised P/L / cost basis incomplete | Med / Med | FIFO with "opening position unknown" warning; estimates labelled |
| R8 | Allocation invariant violated by bugs/concurrency | Low / **High** | Row locks + deferred constraint trigger + nightly check + property tests |
| R9 | Stale NAV / AMFI format change | Med / Med | Stale flags, update logs, saved AMFI samples in tests |
| R10 | Benchmark data licensing | Med / Low | Postponed (Q7) |
| R11 | Possible SWP labelled as redemption (2 rows) | Low / Low | Info warning; user can retag |
| R12 | Scope creep (14 modules) | High / Med | Phase gates; placeholder routes only |
| R13 | Projections/AI mistaken for advice | Low / Med | "Estimate" labels, disclaimers, no buy/sell recommendations in v1 |
| R14 | Platform APIs unavailable or restricted (10) | Certain / Low | CAS upload is primary; connector interface for later |
| R15 | Sending data to OpenAI later | Low / Med | De-identification gateway, opt-in, aggregates only, no PAN/folio/name |

## C. Assumptions
1. CAS amounts are gross of tax/charges, in INR.
2. `Invested Value` in the portfolio sheet is MF Central's cost of remaining units: a comparison figure, not the P/L source of truth.
3. A "holding" for allocation = (folio, scheme).
4. Transaction/NAV dates are IST calendar dates.
5. Positions are rebuilt from the supplied ledger; validated by unit reconciliation (23/23 matched in your file).
