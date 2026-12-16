# Shared helpers for the backup scripts. Run them from anywhere with bash (Git Bash on Windows is fine).
# Use the production stack with:  COMPOSE_FILE=compose.prod.yml bash scripts/backup.sh
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
BACKUP_DIR="${BACKUP_DIR:-backups}"
mkdir -p "$BACKUP_DIR"

psql_db()   { docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -v ON_ERROR_STOP=1 -At "$@"' sh "$@" </dev/null; }
# row count of every table in a database, "table|count" per line
counts() {
  psql_db -d "$1" -c "select table_name || '|' || (xpath('/row/c/text()', query_to_xml(format('select count(*) as c from %I', table_name), false, true, '')))[1]::text
                      from information_schema.tables where table_schema='public' and table_type='BASE TABLE' order by 1"
}
live_db()   { docker compose exec -T db sh -c 'printf %s "$POSTGRES_DB"' </dev/null; }
# plain-text dump file, whether it was written encrypted or not
open_backup() {
  case "$1" in
    *.enc) : "${BACKUP_PASSPHRASE:?this backup is encrypted: set BACKUP_PASSPHRASE}"
           openssl enc -d -aes-256-cbc -pbkdf2 -pass env:BACKUP_PASSPHRASE -in "$1" ;;
    *) cat "$1" ;;
  esac
}
restore_into() {   # restore_into <backup file> <new database name>
  docker compose exec -T db sh -c "createdb -U \"\$POSTGRES_USER\" '$2'" </dev/null
  open_backup "$1" | docker compose exec -T db sh -c "pg_restore -U \"\$POSTGRES_USER\" -d '$2' --no-owner --exit-on-error"
}
drop_db()   { docker compose exec -T db sh -c "dropdb -U \"\$POSTGRES_USER\" --if-exists --force '$1'" </dev/null; }
latest_backup() { { ls -1t "$BACKUP_DIR"/wp-*.dump "$BACKUP_DIR"/wp-*.dump.enc 2>/dev/null || true; } | head -n 1; }
