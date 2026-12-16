# Phase 8: Family access, sign-in, SIP management, fixed deposits everywhere

## What changed for you
1. **Sign-in is now on.** The first time you open WealthPilot you see *Create your owner account*. Your existing portfolio, goals, allocations and FDs are untouched; the account you create becomes the **owner** of them. Nothing can be read before that, and only one first-run setup is possible.
2. **Users & Access** (owners only): give a relative an account with a temporary password (they must choose their own at first sign-in), as **Owner / Editor / Viewer**, for **everyone in the family** or **only chosen members**. Turn off, reset the password of, or remove anyone. There is always at least one active owner.
3. **Member-limited viewers** (for example a parent who should see only their own funds): view-only, and they see only their members' funds, transactions, returns, SIPs and the dashboard totals, filtered in SQL. Goals, allocations, fixed deposits, projections, imports, NAV jobs and settings are closed to them (403).
4. **SIP Management**: schedules are worked out from your executed SIP instalments (at least 3 monthly ones), shown with amount, day, instalments paid of total, last instalment, next due, missed months, and where new units go (your split rule). *Coming up* lists the next 45 days. You can pause, end or resume a SIP; **edited SIPs are never overwritten** when you refresh. Statement amounts are net of stamp duty, so 4,999.75 is shown as 5,000. Weekly or quarterly SIPs are not inferred.
5. **Fixed deposits now appear across the app**: Dashboard (total investments = funds + FDs, gain including FD interest, a funds-vs-FD bar, FD card with next maturities, a maturity alert, asset-allocation slice, by-member split), Family Portfolio (per member), Investments (link banner), Goal Allocation (pointer), Goals (own table), Wealth Gap (projection).
6. **Dashboard** also shows monthly SIP total with missed/stopped flags.

## Sign-in design
* Argon2id password hashes; minimum 10 characters, no trivially guessable passwords, not the email name.
* **Opaque server-side sessions** (a deliberate change from the JWT idea in the Phase 1 doc): a random 256-bit token in an httpOnly, SameSite=Strict cookie (`Secure` in production); only its SHA-256 is stored, so a database leak gives no usable token and any session can be revoked at once. Idle limit 12 h, absolute limit 7 days.
* Wrong password: one generic message; five wrong attempts lock the account for 15 minutes; per-address brake of 10 attempts a minute. Unknown emails take the same time as wrong passwords.
* Changes need the `X-WP-Client` header in addition to the SameSite cookie (CSRF defence).
* Changing or resetting a password signs out the other devices; turning someone off ends their session immediately.
* **Every route except health and sign-in is protected by a router-level guard**, so a new endpoint is closed by default. A test fails if a family-level page appears in the member-limited allow-list.
* Audit rows written during a request are attributed to the signed-in user automatically; the audit table stays append-only.
* External credentials and OTPs are still never stored.

## If you forget the password
On the computer that runs WealthPilot:
```
docker compose exec api python -m app.cli reset-password you@example.com
docker compose exec api python -m app.cli list-users
```
The password is typed at a prompt, never on the command line. Setting `AUTH_ENABLED=false` in the API environment turns sign-in off for a throwaway local test only (every caller is then the owner).

## Known limits
* View-only roles still see the Add/Edit buttons; pressing one shows a clear "read-only" message instead of hiding it.
* One family per install; a user has access to one family.
* Refresh-token rotation, reuse detection, and an audit-log screen are Phase 9.
* The first-run setup is open to whoever reaches the API first. The API is bound to localhost only; do not expose it before the owner exists.
* SIP inference reads only what statements show: a SIP that started this month, or whose instalments were bought as one-off purchases, is not detected; add it by hand through the API (a form is not built yet).

## Tests
Access matrix through the real HTTP layer on throwaway databases: unauthenticated access to every area refused; viewer cannot write; editor cannot manage access; member-limited viewer sees only their member on every allowed endpoint, including attempts to ask for another member's id, and is shut out of every family-level page; another family's user sees nothing; owner grant/reset/remove flow; last owner cannot be removed or demoted; lockout and throttle; session idle/absolute expiry and revocation; first-run setup creates the owner of the existing family exactly once. Plus SIP inference rules, SIP service, and the combined funds-plus-FD overview.
