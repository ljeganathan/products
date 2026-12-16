# Phase 9: Reports, audit log, security hardening, QA

## What you get
1. **Reports** page
   * **Realised capital gains** from the FIFO lots: each sale is matched to the oldest units first, shown per financial year, asset class and term, with every sale lot by lot (bought date, days held, proceeds, cost, gain).
   * **Tax rules** (owner edits): holding-period months, short- and long-term rates and a yearly long-term exemption, per asset class, each with the date it takes effect. **Nothing is built in or seeded**, because tax rules change. A sale uses the latest rule dated on or before the sale. With no rule, the gain is still shown, the term reads "No rule" and no tax is estimated; the page tells you which classes are missing a rule.
   * **Excel downloads**: Holdings, Transactions, Capital gains. Folios show their last four digits; PAN is never included. Text that starts with `= + - @` is stored as text so a spreadsheet cannot run it as a formula.
2. **Audit log** (owner only): who changed what and when, filterable by kind, action and date, with a before/after view. Sign-ins, password changes and resets, access grants, session sign-outs, tax-rule changes and every earlier audited change appear here. The table is append-only in the database; the screen can only read it, and hides anything named like a password or token.
3. **Where you are signed in** (Your account): your active sessions with device and last activity, sign one out, or sign out everywhere else.
4. **Security hardening**: `nosniff`, `X-Frame-Options: DENY`, no referrer, same-origin resource policy and a restrictive permissions policy on every response; API responses are `no-store`, so financial data is not cached by the browser or a proxy; downloads are `no-store` too.
5. **Settings** was removed from the menu: assumptions live in Wealth Gap, and your account and sessions are under your name in the sidebar.

## How the gain is counted (so you can check it)
* FIFO per fund and folio. A switch-out is a sale at its amount; a switch-in opens a new lot at its amount.
* Each sale is split into the lots it consumed; proceeds are shared by units, the last piece takes the rounding remainder, so the pieces always add up to the sale.
* **Long term** means the sale date is *after* the purchase date plus the rule's months (exactly 12 months is still short for a 12-month rule).
* Tax estimate per bucket (financial year, asset class, term, and rule): gain minus the yearly exemption (long-term only), never below zero, times the rate. Losses net **inside** a bucket only. There is **no carry-forward and no set-off between buckets**, no surcharge, cess or indexation. If a rule changes mid-year, the year splits into two buckets, so the exemption is then a rough figure. It is informational only.

## Decisions and deviations
* **No refresh tokens.** The Phase 1 plan mentioned refresh-token rotation. Phase 8 used opaque server-side sessions instead, so there is nothing to rotate: each sign-in gets a fresh random token, it is stored only as a hash, it expires after 12 idle hours or 7 days, and it can be revoked at any time. Phase 9 adds the screen to see and revoke them. Lockout (5 wrong passwords, 15 minutes) and the per-address brake were already in Phase 8.
* **No PDF export.** Excel covers sharing with an accountant; a PDF would duplicate it. Say if you want one.
* **Member-limited viewers** can open capital gains and the three downloads for their own members only. They cannot see tax rules or the audit log.
* **Tests and scans** (below). `pip-audit` reports 12 issues, all in `pip` itself (the build tool in the container), none in the app's libraries; `bandit` finds nothing at medium severity or above; `npm audit` finds 0 in production dependencies.

## Not done
* No browser-automation test suite (Playwright) and no load test: the app is a single-family tool. The API and UI were exercised on a scratch database; backend behaviour is covered by tests.
* Gold, debt and hybrid funds all use whatever rule you enter for their class; there is no per-purchase-date regime switch beyond the effective dates.
* Failed sign-in attempts for an unknown email are not written to the audit log (they are throttled).

## Tests
`tests/test_phase9.py` (16): month arithmetic, term boundary, rule-in-force by date, tax estimate (exemption, losses, missing rates), lot pieces add up, report with and without rules, rule validation and update-in-place, who may do what (editor, member-limited viewer, signed-out), export workbooks and member scoping, formula defusing, no PAN or full folio in exports, audit view (who, filters, secret scrubbing, delete audited), security headers, session list and revoke.
