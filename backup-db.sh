#!/usr/bin/env bash
#
# backup-db.sh — dump the PostgreSQL database (docker compose service `db`)
# to a file, check that the file can be read back, then delete the backups
# older than BACKUP_DAYS days.
#
# Usage: ./backup-db.sh [dest_dir]
#   dest_dir      where to write the backups (default: $BACKUP_DIR or ./backups)
#   BACKUP_DAYS   delete mypb-*.dump files older than this many days (default: 3)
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
DAYS="${BACKUP_DAYS:-3}"
if ! [[ "$DAYS" =~ ^[1-9][0-9]*$ ]]; then
    echo "backup: BACKUP_DAYS must be a positive integer, not '$DAYS'" >&2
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

# rotation: delete the mypb-*.dump files last modified more than DAYS days
# ago. Reached only after a good new dump (set -e), so a failing backup
# never removes the old ones.
find "$DEST" -maxdepth 1 -type f -name 'mypb-*.dump' -mmin +$((DAYS * 24 * 60)) -print | while IFS= read -r f; do
    echo "backup: removing $f (older than $DAYS days)"
    rm -f -- "$f"
done
