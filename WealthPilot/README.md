# WealthPilot

Family mutual fund portfolio intelligence and goal planner. Design documents: `docs/phase1/`.
Current status: **Phase 10 (local Docker hardening) complete.** Per-phase notes are in `docs/phase*/`; the runbook (production-like stack, backups, restore, upgrades) is `docs/phase10/README.md`.

## Run locally (Docker)
```
copy .env.example .env      # then set POSTGRES_PASSWORD and the matching password inside DATABASE_URL
docker compose up --build
```
| Service | URL |
|---|---|
| Web app | http://localhost:5173 |
| API docs | http://localhost:8000/api/docs |
| Health | http://localhost:8000/api/v1/health and `/api/v1/health/ready` |
| PostgreSQL 16 | `127.0.0.1:5433` (user/password/db from `.env`) |

The API container applies migrations (`alembic upgrade head`) on start. Data lives in the Docker volume `wealthpilot_wp_pgdata`.

## Production-like stack and backups
```
docker compose -f compose.prod.yml up -d --build     # http://localhost:8080 (one stack at a time)
bash scripts/backup.sh                               # backups/ (git-ignored); verify with scripts/verify-backup.sh
```
Details, restore and upgrade steps: `docs/phase10/README.md`.

## Common commands
```
docker compose run --rm --no-deps api pytest             # backend tests (uses a throwaway database)
docker compose run --rm --no-deps api ruff check .       # lint
docker compose run --rm --no-deps api alembic revision --autogenerate -m "describe change"
docker compose exec web npm run build                    # frontend type-check + production build
docker compose down                                      # stop (keeps data)
docker compose down -v                                   # stop AND delete the database volume
```

## Rules
* Never commit `.env`, statements (`docs/*.xlsx`) or anything containing PAN/folio numbers.
* Every schema change goes through an Alembic migration.
* Money/units are `NUMERIC`/`Decimal`, never floats.
