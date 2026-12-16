#!/usr/bin/env bash
# Prove a backup is usable: restore it into a scratch database, compare every table's row count with the live
# database, then drop the scratch database. Nothing live is changed. Exit code 1 on any difference.
. "$(dirname "$0")/_lib.sh"
file="${1:-$(latest_backup)}"
[ -n "$file" ] && [ -f "$file" ] || { echo "No backup file found." >&2; exit 1; }
name="wp_verify_$(date +%Y%m%d%H%M%S)"
trap 'drop_db "$name" >/dev/null 2>&1 || true' EXIT
restore_into "$file" "$name"
live="$(counts "$(live_db)")"; back="$(counts "$name")"
if [ "$live" = "$back" ]; then
  echo "OK: $file restores cleanly and matches the live database ($(echo "$back" | wc -l) tables)."
else
  echo "DIFFERENCES between the live database and $file (the live one may have changed since the backup):"
  diff <(echo "$live") <(echo "$back") || true
  exit 1
fi
