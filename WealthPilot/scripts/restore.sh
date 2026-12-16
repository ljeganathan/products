#!/usr/bin/env bash
# Restore a backup.
#   bash scripts/restore.sh [file]            -> into a NEW scratch database, prints row counts, changes nothing live
#   bash scripts/restore.sh [file] --replace  -> replaces the live database (asks you to type REPLACE; takes a safety backup first)
. "$(dirname "$0")/_lib.sh"
file=""; replace=0
for a in "$@"; do case "$a" in --replace) replace=1 ;; *) file="$a" ;; esac; done
file="${file:-$(latest_backup)}"
[ -n "$file" ] && [ -f "$file" ] || { echo "No backup file found." >&2; exit 1; }
if [ "$replace" = 0 ]; then
  name="wp_restore_$(date +%Y%m%d%H%M%S)"
  restore_into "$file" "$name"
  echo "Restored $file into database $name. Row counts:"
  counts "$name" | column -t -s'|'
  echo "Look around, then remove it with:  docker compose exec -T db sh -c 'dropdb -U \"\$POSTGRES_USER\" $name'"
  exit 0
fi
echo "This REPLACES the live database '$(live_db)' with $file."
echo "Everything entered after that backup is lost. A safety backup of the current state is taken first."
read -r -p "Type REPLACE to continue: " ok
[ "$ok" = "REPLACE" ] || { echo "Cancelled."; exit 1; }
bash "$(dirname "$0")/backup.sh"
db="$(live_db)"
docker compose stop web api >/dev/null 2>&1 </dev/null || true
docker compose exec -T db sh -c "dropdb -U \"\$POSTGRES_USER\" --force '$db' && createdb -U \"\$POSTGRES_USER\" '$db'" </dev/null
open_backup "$file" | docker compose exec -T db sh -c "pg_restore -U \"\$POSTGRES_USER\" -d '$db' --no-owner --exit-on-error"
docker compose start api web >/dev/null 2>&1 </dev/null || true
echo "Restored. Start the app again if it is not running (docker compose up -d)."
