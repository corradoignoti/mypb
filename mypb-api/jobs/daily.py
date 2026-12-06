"""Daily job, meant for cron: download today's MIMIT CSVs, then
migrate -> import_correnti -> append_storico -> manutenzione.

Usage: python -m jobs.daily [--source-dir DIR]
  --source-dir  use the CSVs already in DIR instead of downloading them

In Docker (from the repo root):
  docker compose run --rm api python -m jobs.daily
"""
import argparse
import os
import tempfile

from jobs import mimit
from jobs.append_storico import append_storico
from jobs.db import connect
from jobs.import_correnti import import_correnti
from jobs.manutenzione import manutenzione
from jobs.migrate import migrate


def run(conn, src):
    migrate(conn)
    prezzi_csv = os.path.join(src, "prezzo_alle_8.csv")
    import_correnti(conn, os.path.join(src, "anagrafica_impianti_attivi.csv"), prezzi_csv)
    append_storico(conn, prezzi_csv, fonte="giornaliero")
    manutenzione(conn)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source-dir")
    args = ap.parse_args()

    with connect() as conn:
        if args.source_dir:
            run(conn, args.source_dir)
            return
        with tempfile.TemporaryDirectory(prefix="mimit-") as tmp:
            for name in mimit.DAILY_FILES:
                print(f"daily: downloading {name}")
                mimit.download(f"{mimit.BASE_URL}/{name}", os.path.join(tmp, name))
            run(conn, tmp)


if __name__ == "__main__":
    main()
