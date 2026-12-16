# 10 – Can we pull data from the platforms by API? (feasibility)

Research date: 2026-12-14, from a handful of web searches. **Snippet-level findings, not verified against each provider's contract/terms.** Items marked "verify" must be checked before any build. Nothing here is built in v1 except the CAS upload and AMFI NAV.

## Summary
| Source | Official/legit API for *your* mutual fund holdings? | Verdict |
|---|---|---|
| **MF Central** | A CAS API exists but is for registered/fee-paying partners (e.g. via aggregators such as MProfit under its terms). In **Sept 2025 AMFI reportedly directed MF Central to stop sharing investor portfolio data with third-party apps**; current status unconfirmed (verify). | Not available to a personal app. Keep **manual CAS download → upload**. |
| **CAMS / KFintech (RTAs)** | Investor-facing CAS download/e-mail only. Direct API = commercial partnership. | Same as above; periodic CAS e-mail is a possible *future* input |
| **Account Aggregator (AA)** | The regulated route for consent-based MF holdings. CAMSfinserv is an RBI-licensed AA and has onboarded the AMCs it serves as information providers. But: AA access for apps is through a licensed FIU or a technology provider (fees, onboarding, compliance), and a **Sahamati advisory (Mar 2026) says RTAs disabled AA discovery/fetch for demat-held MF folios** (KFintech Nov 2025, CAMS 1 Mar 2026). | Technically legitimate, heavy for a family app. Revisit later; **partial coverage risk** |
| **Groww** | Official Groww API docs cover trading/market data/portfolio; the documented holdings call is for **stocks in the demat account**; no MF-units endpoint found. Daily-expiring token. | Not usable for mutual funds as far as found (verify at groww.in/trade-api/docs). Groww-bought funds still appear in the **MF Central CAS** |
| **AssetPlus** | No public API found. It is a distributor platform; integration would need a partnership/their written permission. | Not available. Use CAS; tag holdings as AssetPlus (see platform attribution) |
| **AMFI NAV** | Official daily text file (`NAVAll.txt`) and a historical-NAV download limited to ~90 days per request. No official JSON API. | **Use for Phase 4.** Third-party mirrors (mfapi.in, captnemo, amfipy) exist: treat as convenience/fallback, licensing and uptime **unverified**; never authoritative |

## What this means for the design
1. **CAS upload stays the primary, reliable ingestion path** — and it already captures holdings bought on Groww/AssetPlus, because both are distributors and the folios live at the RTAs.
2. We still add a `HoldingsSource` interface so a future connector (AA via a licensed provider, or a partner API) plugs into the same import pipeline (preview, dedup, reconcile). No credentials, OTPs or scraping are ever stored or used.
3. **Platform attribution** (your Q2): the CAS cannot say which platform a holding was bought on, so you choose it per holding; we pre-suggest from `ARN-…` codes in SIP descriptions once you map an ARN to a platform. See 04 §2.3.
4. Any future connector requires your explicit go-ahead and a check of that provider's terms.

## Sources
* [AMFI asks MF Central to stop sharing investor data with third-party apps – Business Standard](https://www.business-standard.com/amp/markets/mutual-fund/amfi-asks-mf-central-to-stop-sharing-investor-data-with-third-party-apps-125091801057_1.html)
* [Why AMFI blocked fintechs' access to investor data – Business Today](https://www.businesstoday.in/personal-finance/news/story/why-amfi-blocked-fintechs-access-to-investor-data-a-look-at-the-concerns-and-impact-494695-2025-09-18)
* [MF Central CAS API terms (MProfit)](https://www.mprofit.in/mfcentral-cas-api-terms/)
* [Sahamati advisory, March 2026 (demat MF folios on AA)](https://sahamati.org.in/wp-content/uploads/2026/03/Sahamati_Advisory_MemberSuccess_2026-03_02.pdf)
* [CAMSfinserv AA with AMCs](https://business-news-today.com/camsfinserv-integrates-17-amcs-on-account-aggregator-platform/)
* [Groww API – portfolio docs](https://groww.in/trade-api/docs/curl/portfolio)
* [AMFI NAV download](https://www.amfiindia.com/net-asset-value/nav-download)
* [mf.captnemo.in (third-party NAV mirror)](https://mf.captnemo.in/)
