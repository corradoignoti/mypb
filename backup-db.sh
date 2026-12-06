#!/usr/bin/env bash
#
# backup-db.sh — dump the PostgreSQL database (docker compose service `db`)
# to a file, check that the file can be read back, and keep only the most
# recent backups.
#
# Usage: ./backup-db.sh [dest_dir]
#   dest_dir      where to write the backups (default: $BACKUP_DIR or ./backups)
#   BACKUP_KEEP   how many backups to keep (default: 7)
#
# Files: <dest_dir>/mypb-YYYYmmdd-HHMMSS.dump (pg_dump custom format, compressed
# with gzip level 9 inside the dump: ~6% smaller than the default level 6, and
# pg_restore reads it directly; an external `gzip -9` gains nothing on it).
# A dump is written to a .part file and renamed only after pg_restore has
# read it back, so an interrupted or broken dump never replaces a good one.
#
# Restore: recreate the database empty, then load the dump into it
# (pg_restore --clean over an existing database fails on the partitions of
# prezzi_storico). Stops the API meanwhile; the cron job must not be running.
#   docker compose stop api
#   docker compose exec -T db psql -U mypb -d postgres -c "DROP DATABASE mypb WITH (FORCE)" -c "CREATE DATABASE mypb"
#   docker compose exec -T db pg_restore -U mypb -d mypb --no-owner --exit-on-error < backups/mypb-YYYYmmdd-HHMMSS.dump
#   docker compose start api

set -euo pipefail
export PATH=/usr/local/bin:/usr/bin:/bin:$PATH
cd "$(dirname "$0")"

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
    sed -n '3,24p' "$0" | sed 's/^# \{0,1\}//'
    exit 0
fi

DEST="${1:-${BACKUP_DIR:-backups}}"
KEEP="${BACKUP_KEEP:-7}"
if ! [[ "$KEEP" =~ ^[1-9][0-9]*$ ]]; then
    echo "backup: BACKUP_KEEP must be a positive integer, not '$KEEP'" >&2
    exit 1
fi

mkdir -p "$DEST"
ts="$(date +%Y%m%d-%H%M%S)"
out="$DEST/mypb-$ts.dump"
tmp="$out.part"
trap 'rm -f "$tmp"' EXIT

echo "backup: $(date "+%Y-%m-%dT%H:%M:%S%z") dumping database to $out"
docker compose exec -T db pg_dump -U mypb -d mypb --format=custom --compress=gzip:9 > "$tmp"

echo "backup: checking the dump can be read back"
docker compose exec -T db pg_restore --list < "$tmp" > /dev/null

mv "$tmp" "$out"
echo "backup: ok, $(du -h "$out" | cut -f1) in $out"

# rotation: keep the KEEP most recent mypb-*.dump files
old=$(ls -1t "$DEST"/mypb-*.dump | tail -n +$((KEEP + 1)))
for f in $old; do
    echo "backup: removing old backup $f"
    rm -f -- "$f"
done
