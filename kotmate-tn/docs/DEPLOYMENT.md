# Deployment — KOTMate TN on Hostinger VPS

This targets the existing Hostinger VPS (`187.127.129.35`,
`srv1721226.hstgr.cloud`, KVM 2) that already runs **n8n** (via its own
Traefik instance, bound to host ports 80/443) and **storemate-tn** deployed
alongside it on the same Traefik network. KOTMate TN joins that same VPS the
same way storemate-tn already does — a separate Docker Compose project, its
own Postgres, routed by hostname through the existing Traefik rather than
binding its own copy of ports 80/443.

Day-to-day development happens on Windows (`CLAUDE.md`), but the VPS itself
is Linux — every command below runs **over SSH on the VPS**, not the Windows
dev machine.

> Nothing here has been exercised against the real VPS yet. The Docker
> Compose stack builds and boots locally (backend gunicorn image, frontend
> nginx image, merged `docker-compose.prod.yml` + `docker-compose.traefik.yml`
> config) — the shape of every command below is standard
> Hostinger/Ubuntu/Docker/Traefik practice, matching what storemate-tn
> already runs successfully on this exact VPS. The certificate issuance and
> the final live smoke test are the two things that can only be verified on
> the real box.

## 0. Before you start: check headroom

Three stacks (n8n, storemate-tn, kotmate-tn) will now share this VPS. All
three are light (FastAPI/Postgres/nginx or equivalent), but KVM 2 is a
modest tier — do a quick sanity check before deploying:

```bash
free -h
docker stats --no-stream
df -h
```

If memory/disk is already tight, consider lowering `BACKEND_WORKERS` to 1
(see §3) before the first deploy rather than after something falls over.

## 1. Clone the repo and configure secrets

KOTMate TN is published into the same `ljeganathan/products` monorepo
storemate-tn already lives in (see kotmate-tn's own memory/CLAUDE.md notes on
the sync process — this doc assumes that repo is already the source of
truth on GitHub). On the VPS, reuse the same monorepo clone storemate-tn
already uses (or create one if this is the first product deployed):

```bash
# If a products/ clone doesn't already exist on this VPS:
git clone https://github.com/ljeganathan/products ~/products
cd ~/products/kotmate-tn

# If it already exists (storemate-tn was deployed first):
cd ~/products && git pull origin main
cd kotmate-tn
```

```bash
cp .env.example .env
nano .env   # fill in real POSTGRES_PASSWORD, APP_DB_PASSWORD, JWT_SECRET, etc.
```

Generate real secrets rather than leaving the placeholders:

```bash
openssl rand -base64 32   # → POSTGRES_PASSWORD
openssl rand -base64 32   # → APP_DB_PASSWORD
openssl rand -base64 48   # → JWT_SECRET
```

`.env` is gitignored — it never gets committed; production secrets live only
on the VPS and in GitHub Actions secrets (§6).

## 2. DNS

Point `app.kotmatetn.in` at the VPS's public IP (Hostinger hPanel → Domains
→ `kotmatetn.in` → DNS/Nameservers → add an **A record**, host `app`, value
`187.127.129.35`).

The apex domain (`kotmatetn.in`) is no longer free — it now hosts the
marketing/landing site (`landing/`, see docs/LANDING_PAGE.md). Add two more
**A records**: host `@` (apex) and host `www`, both value `187.127.129.35`.

Verify all three resolved: `dig +short app.kotmatetn.in`,
`dig +short kotmatetn.in`, `dig +short www.kotmatetn.in` should each print
the VPS IP.

## 3. Find the existing Traefik network + certresolver

storemate-tn already answered this when it was deployed — reuse the same
values rather than re-deriving them:

```bash
cat ~/products/storemate-tn/.env | grep -E '^TRAEFIK_'
```

If that file isn't available for some reason, derive it directly:

```bash
docker network ls | grep -i n8n        # → the network name, e.g. n8n_default
docker ps --filter name=traefik --format '{{.Names}}'
docker inspect <traefik-container-name> --format '{{json .Args}}' | grep -o 'certificatesresolvers\.[a-zA-Z0-9]*'
```

Set `TRAEFIK_NETWORK` and `TRAEFIK_CERT_RESOLVER` in `.env` (§1) to whatever
you find.

## 4. First launch

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml \
  -f docker-compose.traefik.yml up -d --build postgres backend nginx landing
```

Naming `postgres backend nginx landing` explicitly matters: it means
Compose never creates any service that binds host ports 80/443, so there's
no collision with n8n's Traefik. `nginx` here is KOTMate TN's own frontend
container (built from `frontend/Dockerfile`'s `prod` target) — it serves the
built static bundle and proxies `/api`, `/uploads`, `/ws` to `backend`
itself (`frontend/nginx.conf`), so it's the single origin Traefik needs to
route to for `app.kotmatetn.in`. `landing` (built from `landing/Dockerfile`)
is a completely separate static container serving the marketing site at
`kotmatetn.in`/`www.kotmatetn.in` — see docs/LANDING_PAGE.md — with no
dependency on postgres/backend at all. The existing Traefik discovers both
via the Docker-label provider (`docker-compose.traefik.yml`, two separate
routers: `kotmate` and `kotmate-landing`) and requests+attaches a TLS cert
for each domain on its first real request — give it a few seconds before
testing.

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml \
  -f docker-compose.traefik.yml exec backend alembic upgrade head
```

Create the initial `product_owner` login (interactive prompt, no manual SQL
needed):

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml \
  -f docker-compose.traefik.yml exec backend python -m scripts.create_superuser
```

Visit `https://app.kotmatetn.in` — you should see the KOTMate TN login
screen over a valid TLS connection. Visit `https://kotmatetn.in` — you
should see the marketing/landing site over its own valid TLS connection.

## 5. Redeploying (`scripts/deploy.sh`)

```bash
bash scripts/deploy.sh
```

Pulls `main` (the whole `products` monorepo checkout — this only affects
`kotmate-tn/`'s own containers, not storemate-tn's running ones), backs up
the DB (§7), rebuilds/restarts `postgres backend nginx` via
`docker compose up -d --build`, applies any new Alembic migrations, and
prunes dangling images.

**Windows-friendly note**: this is a VPS-only script (bash, `docker compose
exec`, etc.) — you won't run it from the Windows dev machine. From Windows
you have two options:
- **Automatic**: merge to `main` → CI's `deploy` job (§6) SSHes in and runs
  it for you.
- **Manual**: `ssh root@187.127.129.35 "cd ~/products/kotmate-tn && bash scripts/deploy.sh"`
  from PowerShell, or open a normal SSH session and run it there directly.

## 6. CI/CD — gated deploy job

The workflow that actually runs on GitHub lives at
`ljeganathan/products/.github/workflows/kotmate-tn-deploy.yml` (root of the
monorepo — GitHub Actions only reads workflows from a repo's root), replacing
the old CI-only `kotmate-tn-ci.yml`. It's a combined "CI & Deploy" workflow,
same shape as storemate-tn-deploy.yml in the same directory:

- Same `backend`/`frontend` test jobs as before.
- A `deploy` job, gated on the GitHub **environment** named `production`
  (already configured on this repo with a required reviewer for
  storemate-tn's own deploy job — every deploy pauses for a manual click).
  Runs after both test jobs pass, only on a push to `main`.

The workflow file is already pushed, but it can't actually deploy until
these repo secrets exist — until then, the `deploy` job just fails at the
SSH step (harmless: `backend`/`frontend` CI still runs and passes normally).
One-time setup on `ljeganathan/products` (Settings, not code):

1. Settings → Environments → `production` should already exist (confirmed
   set up for storemate-tn) — if not, create it and add a required reviewer.
2. Settings → Environments → `production` → Environment secrets → add:
   - `KOTMATE_DEPLOY_HOST` — `187.127.129.35`
   - `KOTMATE_DEPLOY_USER` — `root` (this VPS only has a root account, same
     as storemate-tn's own deploy user)
   - `KOTMATE_DEPLOY_SSH_KEY` — private half of a **dedicated deploy-only**
     keypair (`ssh-keygen -t ed25519 -f kotmate_deploy_key -N ""`); add the
     public half to `~/.ssh/authorized_keys` for `root` on the VPS. Don't
     reuse a personal key.
   - `KOTMATE_DEPLOY_PATH` — `~/products/kotmate-tn` (adjust if the clone
     path on the VPS differs — see §1)

Once those 4 secrets exist: merging to `main` runs tests, waits for
approval, then SSHes in and runs `scripts/deploy.sh`.

## 7. Backups (`scripts/backup_db.sh`)

```bash
bash scripts/backup_db.sh
```

Writes a `pg_dump -Fc` (custom format, restorable and supports
selective/parallel restore) to `./backups/kotmate_<timestamp>.dump` and
prunes anything older than 14 days (`RETENTION_DAYS` env var to change it).
`scripts/deploy.sh` already calls this before every redeploy; for a standing
daily backup independent of deploys, add a crontab entry:

```bash
crontab -e
# Daily at 2 AM VPS time:
0 2 * * * cd ~/products/kotmate-tn && bash scripts/backup_db.sh >> ~/kotmate-backup.log 2>&1
```

Copy backups off the VPS periodically too (Hostinger's own snapshot feature,
or `rsync`/`scp` to another host) — a backup that only ever lives on the
same disk as the database doesn't protect against VPS loss.

### Restore runbook

```bash
COMPOSE="docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.traefik.yml"

# Stop the backend so nothing writes to the DB mid-restore.
$COMPOSE stop backend

# Restore into the running postgres container. --clean drops existing
# objects first so this is safe against a DB that already has (wrong) data;
# --if-exists silences "does not exist" noise on a truly empty target.
$COMPOSE exec -T postgres \
  pg_restore -U kotmate -d kotmate --clean --if-exists \
  < ./backups/kotmate_<timestamp>.dump

$COMPOSE start backend
```

## 7b. Connecting a local DB client (DBeaver etc.) to the live Postgres

`postgres` publishes no host port in production (`docker-compose.prod.yml`
sets `ports: !override []`), so it's only reachable from inside the VPS's
own Docker network — never directly from the internet, and not even from
the VPS's own `localhost`. Reaching it from a local GUI client (e.g.
DBeaver) means tunneling an SSH connection straight to the container's
internal Docker IP. This needs **no changes to any compose file** and no
container restart.

1. SSH into the VPS and find the `postgres` container's current internal
   IP:

   ```bash
   cd ~/products/kotmate-tn
   docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' \
     $(docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.traefik.yml ps -q postgres)
   ```

   Example output: `172.16.3.2`. This address can change if the `postgres`
   container is ever recreated (rare — a normal `scripts/deploy.sh` run
   usually leaves it untouched unless its own image/config changed) — if an
   existing tunnel/connection ever stops working, re-run this command and
   re-open the tunnel with whatever IP it prints now.

2. From the local machine (Windows), open an SSH tunnel in its own terminal
   window and leave it running — this window **is** the tunnel, closing it
   drops the connection:

   ```powershell
   ssh -i C:\Users\LENOVO\.ssh\hostinger_key -L 5555:172.16.3.2:5432 root@187.127.129.35
   ```

3. Connect with a plain Postgres/JDBC connection pointed at the local end of
   the tunnel — no SSH tab/tunnel config needed in the DB client itself,
   since the tunnel is already open as a separate SSH session:

   ```
   jdbc:postgresql://localhost:5555/kotmate
   ```

   Username/password are the VPS's `POSTGRES_USER`/`POSTGRES_PASSWORD` (from
   `.env` on the VPS — `cat .env | grep -E '^(POSTGRES_USER|POSTGRES_PASSWORD|POSTGRES_DB)='`,
   never commit or paste these anywhere).

A `-L 5555:localhost:5432` forward (forwarding to the VPS's *own* loopback
instead of the container's IP) will fail with "Connection refused" — nothing
listens on the VPS's own `127.0.0.1:5432` since Postgres's port is never
published to the host at all, only reachable at its Docker-internal IP as
above.

## 8. Final smoke test checklist (run against the live deployment)

- [ ] `https://app.kotmatetn.in` loads over a valid TLS connection.
- [ ] Log in as `product_owner`, a tenant `admin`, and a `pos_user` — each
      lands on the correct default route per `CLAUDE.md §5`.
- [ ] Complete a full POS sale: search an item, add to cart, finalize —
      server-recalculated total matches what the UI showed pre-submit.
- [ ] Kitchen Display / POS live updates work (`/ws/location/{id}` — confirm
      the websocket actually upgrades through the proxy, not just that the
      page loads: check the browser Network tab for a `101 Switching
      Protocols` response).
- [ ] Item image upload round-trips (`/uploads/...` served correctly through
      the proxy).
- [ ] `https://kotmatetn.in` and `https://www.kotmatetn.in` both load the
      landing site over a valid TLS connection (separate cert from
      `app.kotmatetn.in` — see docs/LANDING_PAGE.md).
- [ ] On the landing site: "Login" opens `https://app.kotmatetn.in`, "Start
      Free Trial"/"Book a Free Demo"/the floating WhatsApp button open a
      WhatsApp chat to the configured number, pricing toggle and FAQ
      accordion work, and no console errors on load.
- [ ] Confirm storemate-tn's own domain still loads correctly after
      kotmate-tn's deploy — the shared Traefik/n8n stack shouldn't have been
      touched, but this is the cheap way to prove it.

This checklist requires a live deployment to actually execute — it has not
been run against the real VPS in this environment. Everything upstream of it
(image builds, compose config, migrations, the app's own test suite) has
been verified locally as documented above.
