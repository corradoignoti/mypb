"""Fill prezzi_storico from the MIMIT quarterly archive.

Each archive is a .tar.gz with one prezzo_alle_8-YYYYMMDD.csv per day, in the
same format as the daily file:
  https://opendatacarburanti.mise.gov.it/categorized/prezzo_alle_8/{YYYY}/{YYYY}_{Q}_tr.tar.gz

Days already in storico_snapshot are skipped (without reading their file),
so the job can be re-run at any time: e.g. early 2027 to fill Q4 2026, which
MIMIT publishes only after the quarter ends. A quarter not published yet
(HTTP 404) is reported and skipped. At the end, the days of the range still
missing are listed.

CSVs are read straight from the archive, never extracted to disk.

Usage: python -m jobs.backfill_storico [--dal YYYY-MM-DD] [--al YYYY-MM-DD]
                                       [--archivio-dir DIR]
  --dal           first day (default: today - 365 days)
  --al            last day (default: yesterday)
  --archivio-dir  keep the downloaded .tar.gz files here and reuse them on
                  the next run (default: a temporary directory, deleted)
"""
import argparse
import io
import os
import re
import tarfile
import tempfile
import urllib.error
from datetime import date, timedelta

from jobs import mimit
from jobs.append_storico import append_storico
from jobs.db import connect

ARCHIVE_URL = "https://opendatacarburanti.mise.gov.it/categorized/prezzo_alle_8/{y}/{y}_{q}_tr.tar.gz"
MEMBER_RE = re.compile(r"(?:^|/)prezzo_alle_8-(\d{4})(\d{2})(\d{2})\.csv$")


def quarters(dal, al):
    """Yield (year, quarter) covering dal..al."""
    y, q = dal.year, (dal.month - 1) // 3 + 1
    while (y, q) <= (al.year, (al.month - 1) // 3 + 1):
        yield y, q
        y, q = (y, q + 1) if q < 4 else (y + 1, 1)


def quarter_days(y, q):
    start = date(y, 3 * (q - 1) + 1, 1)
    end = date(y + 1, 1, 1) if q == 4 else date(y, 3 * q + 1, 1)
    return {start + timedelta(i) for i in range((end - start).days)}


def loaded_days(conn, dal, al):
    rows = conn.execute(
        "SELECT data FROM storico_snapshot WHERE data BETWEEN %s AND %s", (dal, al)
    ).fetchall()
    return {r[0] for r in rows}


def fetch_archive(y, q, directory):
    """Return the local path of the archive, downloading it if needed; None on 404."""
    path = os.path.join(directory, f"prezzo_alle_8_{y}_{q}_tr.tar.gz")
    if os.path.exists(path):
        return path
    url = ARCHIVE_URL.format(y=y, q=q)
    print(f"backfill: downloading {url}")
    try:
        mimit.download(url, path + ".part", timeout=600)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            print(f"backfill: {y} Q{q} not published yet (404), skipped")
            if os.path.exists(path + ".part"):
                os.remove(path + ".part")
            return None
        raise
    os.replace(path + ".part", path)
    return path


def load_archive(conn, path, wanted):
    """Load the archive's days that are in `wanted`; return the days loaded."""
    done = set()
    with tarfile.open(path, "r:gz") as tar:
        for member in tar:
            m = MEMBER_RE.search(member.name)
            if not member.isfile() or not m:
                continue
            day = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            if day not in wanted:
                continue
            raw = tar.extractfile(member)
            try:
                with io.TextIOWrapper(raw, encoding="utf-8", newline="") as f:
                    append_storico(conn, f, fonte="archivio", name=member.name)
            except (ValueError, RuntimeError, UnicodeDecodeError) as e:
                # one unreadable day must not stop the backfill: it stays
                # missing and is listed at the end
                print(f"backfill: ERROR {member.name}: {e}")
                continue
            done.add(day)
    return done


def backfill(conn, dal, al, archivio_dir):
    if dal > al:
        raise SystemExit(f"backfill: --dal {dal} is after --al {al}")
    every_day = {dal + timedelta(i) for i in range((al - dal).days + 1)}
    present = loaded_days(conn, dal, al)

    for y, q in quarters(dal, al):
        wanted = (quarter_days(y, q) & every_day) - present
        if not wanted:
            print(f"backfill: {y} Q{q} already complete, skipped")
            continue
        path = fetch_archive(y, q, archivio_dir)
        if path is None:
            continue
        done = load_archive(conn, path, wanted)
        print(f"backfill: {y} Q{q}: {len(done)} days loaded")

    missing = sorted(every_day - loaded_days(conn, dal, al))
    if missing:
        print(f"backfill: {len(missing)} days still without data:")
        for start, end in ranges(missing):
            print(f"  {start}" + (f" .. {end}" if end != start else ""))
    else:
        print(f"backfill: {dal} .. {al} complete")


def ranges(days):
    """Group sorted days into (first, last) runs of consecutive days."""
    out = []
    for d in days:
        if out and d == out[-1][1] + timedelta(1):
            out[-1][1] = d
        else:
            out.append([d, d])
    return [tuple(r) for r in out]


def main():
    oggi = date.today()
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dal", type=date.fromisoformat, default=oggi - timedelta(365))
    ap.add_argument("--al", type=date.fromisoformat, default=oggi - timedelta(1))
    ap.add_argument("--archivio-dir")
    args = ap.parse_args()

    with connect() as conn:
        if args.archivio_dir:
            os.makedirs(args.archivio_dir, exist_ok=True)
            backfill(conn, args.dal, args.al, args.archivio_dir)
        else:
            with tempfile.TemporaryDirectory(prefix="mimit-archivio-") as tmp:
                backfill(conn, args.dal, args.al, tmp)


if __name__ == "__main__":
    main()
