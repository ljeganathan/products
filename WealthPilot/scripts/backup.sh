#!/usr/bin/env bash
# Take a consistent backup of the database (pg_dump custom format), check it can be read, keep the newest $KEEP.
# Optional: set BACKUP_PASSPHRASE to encrypt the file (AES-256). Keep that passphrase AND your .env (PII keys) safe,
# separately from the backups: without the PII keys the encrypted folio numbers in a restored database are unreadable.
. "$(dirname "$0")/_lib.sh"
KEEP="${KEEP:-14}"
stamp="$(date +%Y%m%d-%H%M%S)"
out="$BACKUP_DIR/wp-$stamp.dump"
part="$out.part"
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$part"
n=$(docker compose exec -T db pg_restore --list < "$part" | grep -c . || true)
if [ "${n:-0}" -lt 10 ]; then rm -f "$part"; echo "Backup looks empty or unreadable; nothing kept." >&2; exit 1; fi
if [ -n "${BACKUP_PASSPHRASE:-}" ]; then
  out="$out.enc"
  openssl enc -aes-256-cbc -pbkdf2 -salt -pass env:BACKUP_PASSPHRASE -in "$part" -out "$out"
  rm -f "$part"
else
  mv "$part" "$out"
fi
echo "Backup written: $out ($(wc -c < "$out") bytes, $n catalogue entries)"
# keep the newest $KEEP files; never delete anything else
{ ls -1t "$BACKUP_DIR"/wp-*.dump "$BACKUP_DIR"/wp-*.dump.enc 2>/dev/null || true; } | tail -n +"$((KEEP + 1))" | while read -r old; do rm -f -- "$old"; echo "Removed old backup: $old"; done
exit 0
