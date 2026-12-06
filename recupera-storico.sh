#!/usr/bin/env bash
#
# recupera-storico.sh — weekly price-history backfill, meant for cron on the
# Docker host.
#
# Runs jobs.backfill_storico (last 365 days) in the api container. It skips
# the days already loaded, so it only does work when MIMIT has published a
# quarterly archive covering missing days: the gap of the quarter in
# progress fills by itself within a week of its publication.
#
# The downloaded archives are kept in ./archivio-mimit/ (mounted in the
# container), so a quarter is downloaded once, not every week; archives not
# modified for more than 400 days are deleted, since the history only goes
# back 365 days.
#
# Usage: ./recupera-storico.sh
# Cron:  0 10 * * 1 /path/to/mypb/recupera-storico.sh >> /path/to/mypb/recupera-storico.log 2>&1

set -euo pipefail
export PATH=/usr/local/bin:/usr/bin:/bin:$PATH
cd "$(dirname "$0")"

# one database job at a time (shared with aggiorna-dati.sh)
if command -v flock >/dev/null 2>&1; then
    exec 9>/tmp/mypb-db-jobs.lock
    if ! flock -w 3600 9; then
        echo "recupera-storico: another database job still running after 1 hour, exiting" >&2
        exit 1
    fi
else
    echo "recupera-storico: warning: flock not found, no protection against overlapping runs" >&2
fi

ARCHIVE_DIR="archivio-mimit"
mkdir -p "$ARCHIVE_DIR"

echo "== $(date "+%Y-%m-%dT%H:%M:%S%z") start"
docker compose run --rm -T \
    -v "$PWD/$ARCHIVE_DIR:/app/archivio-mimit" \
    api python -m jobs.backfill_storico --archivio-dir archivio-mimit
find "$ARCHIVE_DIR" -maxdepth 1 -type f -name 'prezzo_alle_8_*_tr.tar.gz' -mtime +400 -print -delete
echo "== $(date "+%Y-%m-%dT%H:%M:%S%z") end"
