# Phase 10: Local Docker hardening and runbook

The dev stack (`docker compose up`) is unchanged. Phase 10 adds a **production-like local stack**, backup and restore scripts, and a startup safety check. Hosting on the internet is still a later decision (see the end).

## The production-like stack
```
docker compose -f compose.prod.yml up -d --build      # build the images and start
docker compose -f compose.prod.yml ps                  # all four should be healthy / completed
```
Open **http://localhost:8080** (change with `WEB_PORT` in `.env`). It uses the same `.env` and, by default, **the same database volume** as the dev stack, so your data carries over. Run one stack at a time. Stop the other first: `docker compose down` (dev) or `docker compose -f compose.prod.yml down`.

| | Dev stack | Production-like stack |
|---|---|---|
| Code | mounted from your folder, reloads | built into the image, no reload |
| Web | Vite dev server (5173) | nginx serving the built site, proxying `/api` (one origin, no CORS) |
| Published ports | web 5173, api 8000, db 5433 | **only web, on 127.0.0.1** |
| Database network | open | **internal network with no internet route**; only the API reaches it |
| Containers | root-ish, writable | non-root (API: uid 10001), read-only filesystem, all capabilities dropped, `no-new-privileges`, memory and process limits, rotated logs |
| API docs | on | **off** |
| Cookie | `Secure` off | `Secure` on |
| Migrations | run when the API starts | a separate one-shot step that must succeed **before** the API starts |

Other details: one API worker on purpose (sign-in throttling and NAV jobs live in the process); nginx sends a Content-Security-Policy (scripts, styles and connections from this origin only), `X-Frame-Options: DENY`, `nosniff`, no referrer; built files are cached for a year, the page itself never; nginx replaces the client address it passes to the API so the sign-in throttle cannot be fooled by a spoofed header.

The database container cannot have a read-only filesystem (Postgres writes its data folder) and keeps only the five capabilities its start-up needs.

### Safe start-up check
With `APP_ENV=production` the API **refuses to start** unless: both PII keys are 32 random bytes in base64 and different from each other; the database password is at least 12 characters and not a common one; sign-in is on; CORS has no `*`. All problems are listed at once.

`COOKIE_SECURE=false` exists for one case: reaching the production stack over plain `http` on a LAN address (browsers accept Secure cookies only on `http://localhost` or HTTPS).

## Backups (do this before every upgrade, and now and then)
```
bash scripts/backup.sh                    # -> backups/wp-YYYYMMDD-HHMMSS.dump, keeps the newest 14 (KEEP=30 to change)
bash scripts/verify-backup.sh             # restores the newest backup into a scratch database, compares every table's row count with the live one, drops the scratch database
bash scripts/restore.sh [file]            # restores into a NEW scratch database and shows row counts (changes nothing live)
bash scripts/restore.sh [file] --replace  # replaces the live database; asks you to type REPLACE; takes a safety backup first
```
Use Git Bash on Windows. For the production stack put `COMPOSE_FILE=compose.prod.yml` in front (`COMPOSE_FILE=compose.prod.yml bash scripts/backup.sh`).

* A backup is checked as it is written; an empty or unreadable one is discarded and the script fails.
* **Encrypt backups you copy elsewhere:** `BACKUP_PASSPHRASE="..." bash scripts/backup.sh` writes `.dump.enc` (AES-256). Restore and verify need the same variable.
* The `backups/` folder is ignored by git.
* **Your `.env` matters as much as the backup.** Folio numbers are stored encrypted with `PII_ENC_KEY`; a restored database is useless for them without the same keys. Keep a copy of `.env` (or just the two keys) in a password manager, **separately** from the backups. If you lose the keys, the data is intact but folio numbers cannot be read back.
* **Copy backups off this computer** (external drive or cloud storage you trust, encrypted). A backup on the same disk does not survive the disk.

## Upgrading
1. `bash scripts/backup.sh` and `bash scripts/verify-backup.sh`
2. get the new code, then `docker compose -f compose.prod.yml up -d --build`. The migration step runs first; if it fails, the API does not start and the old data is untouched.
3. If something is wrong: `bash scripts/restore.sh --replace` with the backup from step 1 (and go back to the old code).

## Day to day
```
docker compose -f compose.prod.yml logs -f api       # live API log (sign-in, errors); logs are rotated automatically
docker compose -f compose.prod.yml restart api
docker compose -f compose.prod.yml exec api python -m app.cli reset-password you@example.com
```
Passwords and PAN are never logged. Restart policy is `unless-stopped`: the stack comes back by itself after Docker or the computer restarts.

## Fixes found while building this
* The health "ready" check located the migration files relative to the app package; in the built image that made it report "migrations pending" forever and the stack never became healthy. It now also looks in the working directory (test added).
* `pip` in the image had known issues (pip-audit); the production image upgrades it.

## Not done / later
* **Hosting beyond this computer** (a domain, HTTPS, a reverse proxy such as Caddy, off-site backups on a schedule, HSTS) is a separate decision. When you make it: put the proxy in front of the `web` service, set `CORS_ORIGINS` to your site, keep `COOKIE_SECURE` on, add `Strict-Transport-Security` once HTTPS works, and do not publish any port other than the proxy's.
* No automatic scheduled backups: run the script yourself, or schedule it with Windows Task Scheduler (`bash scripts/backup.sh`).
* Docker secrets instead of `.env`: not worth the complexity on one computer; `.env` is git-ignored and the startup check blocks weak values.
* Container image scanning and a read-only database container are not done.
* PII key rotation is not supported (it would re-encrypt every stored folio); treat the keys as permanent.
