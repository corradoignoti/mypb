#!/usr/bin/env bash
#
# aggiorna-dati.sh — daily update, meant for cron on the Docker host.
#
# Downloads the MIMIT CSVs ONCE and loads that same copy into both databases,
# so SQLite and PostgreSQL always hold the same data:
#   1. mypb-api/download_mimit_csv.sh   -> mypb-api/source-files/
#   2. mypb-api/import_source_files.sh  -> mypb-api/mypb.db (SQLite)
#   3. jobs.daily --source-dir          -> PostgreSQL: migrations, current
#                                          prices, price history, partitions
#   4. jobs.import_pun                  -> PostgreSQL: EV charging stations (PUN)
#   5. backup-db.sh                     -> backups/ (PostgreSQL dump)
# Any failing step stops the script (exit code != 0), so a bad download
# never reaches the databases. Step 4 is the exception: the PUN is another
# source, so its failure is logged and the script goes on (yesterday's
# charging stations stay in place).
#
# Usage: ./aggiorna-dati.sh
# Cron:  30 9 * * * /path/to/mypb/aggiorna-dati.sh >> /path/to/mypb/aggiorna-dati.log 2>&1

set -euo pipefail
export PATH=/usr/local/bin:/usr/bin:/bin:$PATH
cd "$(dirname "$0")"

# one database job at a time: this script and recupera-storico.sh share the
# lock; wait up to an hour for the other one instead of skipping the day
# (flock is part of util-linux, present on Linux servers)
if command -v flock >/dev/null 2>&1; then
    exec 9>/tmp/mypb-db-jobs.lock
    if ! flock -w 3600 9; then
        echo "aggiorna-dati: another database job still running after 1 hour, exiting" >&2
        exit 1
    fi
else
    echo "aggiorna-dati: warning: flock not found, no protection against overlapping runs" >&2
fi

echo "== $(date "+%Y-%m-%dT%H:%M:%S%z") start"
(cd mypb-api && ./download_mimit_csv.sh)
(cd mypb-api && ./import_source_files.sh)
docker compose run --rm -T \
    -v "$PWD/mypb-api/source-files:/app/source-files:ro" \
    api python -m jobs.daily --source-dir source-files
docker compose run --rm -T api python -m jobs.import_pun \
    || echo "aggiorna-dati: warning: jobs.import_pun failed, keeping the previous charging stations" >&2
./backup-db.sh
echo "== $(date "+%Y-%m-%dT%H:%M:%S%z") end"
