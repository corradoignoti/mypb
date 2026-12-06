"""Partition housekeeping for prezzi_storico.

- creates the partitions of the current month and of the next PARTIZIONI_FUTURE
  months, so inserts never fail for a missing partition;
- drops the partitions older than MESI_CONSERVATI full months (the API serves
  at most 365 days back; the extra month is a margin), and removes their
  days from storico_snapshot.

Usage: python -m jobs.manutenzione [--dry-run]
"""
import argparse
from datetime import date

from psycopg import sql

from jobs.db import connect
from jobs.storico import add_months, ensure_partition, list_partitions, month_start

MESI_CONSERVATI = 13
PARTIZIONI_FUTURE = 2


def manutenzione(conn, oggi=None, dry_run=False):
    oggi = oggi or date.today()
    current = month_start(oggi)
    cutoff = add_months(current, -MESI_CONSERVATI)  # partitions before this month go

    with conn.transaction():
        if not dry_run:
            for i in range(PARTIZIONI_FUTURE + 1):
                ensure_partition(conn, add_months(current, i))
        for name, start in list_partitions(conn):
            if start >= cutoff:
                continue
            print(f"manutenzione: {'would drop' if dry_run else 'dropping'} {name}")
            if not dry_run:
                conn.execute(sql.SQL("DROP TABLE {}").format(sql.Identifier(name)))
        if not dry_run:
            conn.execute("DELETE FROM storico_snapshot WHERE data < %s", (cutoff,))

    print(f"manutenzione: keeping data from {cutoff}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    with connect() as conn:
        manutenzione(conn, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
