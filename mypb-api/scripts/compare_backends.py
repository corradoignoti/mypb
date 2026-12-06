"""Check that /status, /gestore and /aroundme answer byte for byte the same on
SQLite (mypb.db) and PostgreSQL (DATABASE_URL), before setting
DB_BACKEND=postgres.

Both databases must hold the same MIMIT files: the script compares the CSV
banners recorded by the two imports and stops if they differ. To load them
from the same CSVs (from mypb-api/):
  ./import_source_files.sh
  python -m jobs.import_correnti source-files

It calls, through Flask's test client, on both backends:
  - /v1/status (dataImportazione only checked for format: the two imports
    ran at different times)
  - /v1/gestore/<id> for EVERY idImpianto, plus invalid ids
  - /v1/aroundme around a sample of stations and fixed points, with random
    (seeded, so repeatable) combinations of radius/sort/order/fuel/self/limit,
    plus invalid parameters
and prints every difference. Exit code 0 only when all responses match.

Prints progress (with elapsed time and an estimate of the time left) every
--progress requests (default 1000); stopping it with Ctrl-C is safe, it
only reads.

Usage (from mypb-api/): python scripts/compare_backends.py [--step N] [--combos K] [--seed S] [--progress N]
  --step    use every N-th station as an /aroundme center (default 25)
  --combos  parameter combinations per center (default 12)
"""
import argparse
import difflib
import json
import os
import random
import re
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("DB_BACKEND", "sqlite")
import app as api  # noqa: E402

ISO_SECONDS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00$")
FUELS = ["Benzina", "Gasolio", "GPL", "Metano", "Blue Diesel", "HVO", "Non esiste"]
FIXED_POINTS = [
    (41.9028, 12.4964),   # Roma
    (45.4642, 9.19),      # Milano
    (40.8518, 14.2681),   # Napoli
    (37.333935, 13.595533),
    (0.0, 0.0),           # nowhere: rows with coordinates "" or "AV" must stay out
]


def banners_sqlite():
    db = sqlite3.connect(api.DB_PATH)
    try:
        return dict(db.execute("SELECT tableName, banner FROM import_info").fetchall())
    finally:
        db.close()


def banners_pg():
    return {r["nome"]: r["banner"] for r in api.pg_rows("SELECT nome, banner FROM import_info")}


def fetch(client, backend, url):
    api.app.config["DB_BACKEND"] = backend
    r = client.get(url)
    return r.status_code, r.get_data()


def normalize_status(body):
    """Replace dataImportazione with a marker after checking its format."""
    data = json.loads(body)
    v = data.get("dataImportazione")
    data["dataImportazione"] = "<ok>" if v is None or ISO_SECONDS.match(v) else f"<BAD FORMAT {v}>"
    return json.dumps(data, sort_keys=True).encode()


def aroundme_urls(centers, combos, rng):
    urls = []
    for lat, lon in centers:
        for _ in range(combos):
            q = {"lat": lat, "lon": lon, "radius": rng.choice([0.5, 2, 5, 15, 40])}
            if rng.random() < 0.5:
                q["sort"] = "price"
                q["fuel"] = rng.choice(FUELS)
                s = rng.choice([None, "0", "1"])
                if s is not None:
                    q["self"] = s
            elif rng.random() < 0.5:
                q["sort"] = "alpha"
            if rng.random() < 0.5:
                q["order"] = rng.choice(["asc", "desc"])
            if rng.random() < 0.3:
                q["limit"] = rng.choice([1, 3, 10])
            urls.append("/v1/aroundme?" + "&".join(f"{k}={v}" for k, v in q.items()))
    return urls


INVALID_URLS = [
    "/v1/aroundme", "/v1/aroundme?lat=41.9", "/v1/aroundme?lat=x&lon=12",
    "/v1/aroundme?lat=41.9&lon=12.5&radius=0", "/v1/aroundme?lat=41.9&lon=12.5&radius=abc",
    "/v1/aroundme?lat=41.9&lon=12.5&sort=nope", "/v1/aroundme?lat=41.9&lon=12.5&order=up",
    "/v1/aroundme?lat=41.9&lon=12.5&sort=price", "/v1/aroundme?lat=41.9&lon=12.5&self=2",
    "/v1/aroundme?lat=41.9&lon=12.5&limit=0", "/v1/aroundme?lat=41.9&lon=12.5&limit=x",
    "/v1/gestore/abc", "/v1/gestore/999999999", "/v1/gestore/0", "/v1/gestore/-1",
    "/v1/gestore/%201", "/gestore/abc",
]


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--step", type=int, default=25)
    ap.add_argument("--combos", type=int, default=12)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--max-diffs", type=int, default=10, help="differences printed in full")
    ap.add_argument("--progress", type=int, default=1000, help="print progress every N requests")
    args = ap.parse_args()

    if not api.DATABASE_URL:
        sys.exit("DATABASE_URL is not set")
    bs, bp = banners_sqlite(), banners_pg()
    print(f"SQLite banners:     {bs}\nPostgreSQL banners: {bp}", flush=True)
    if bs != bp:
        sys.exit("The two databases were loaded from different MIMIT files: "
                 "import the same CSVs into both first (see the docstring).")

    db = sqlite3.connect(api.DB_PATH)
    ids_sqlite = [r[0] for r in db.execute("SELECT idImpianto FROM anagrafica_impianti_attivi")]
    coords = db.execute("SELECT Latitudine, Longitudine FROM anagrafica_impianti_attivi").fetchall()
    db.close()
    ids_pg = [r["id"] for r in api.pg_rows("SELECT id_impianto::text AS id FROM impianti ORDER BY riga")]
    ids = list(dict.fromkeys(ids_sqlite + ids_pg))
    if ids[:1]:
        INVALID_URLS.append(f"/v1/gestore/0{ids[0]}")

    centers = list(FIXED_POINTS)
    for lat, lon in coords[::args.step]:
        try:
            centers.append((float(lat), float(lon)))
        except (TypeError, ValueError):
            pass

    rng = random.Random(args.seed)
    urls = (
        ["/v1/status", "/status"]
        + [f"/v1/gestore/{i}" for i in ids] + ["/gestore/" + ids[0]]
        + aroundme_urls(centers, args.combos, rng)
        + INVALID_URLS
    )

    n_gestore = len(ids) + 1
    print(f"{len(urls)} requests to compare: 2 /status, {n_gestore} /gestore, "
          f"{len(urls) - 2 - n_gestore - len(INVALID_URLS)} /aroundme, {len(INVALID_URLS)} invalid. "
          f"Progress every {args.progress} requests.", flush=True)

    client = api.app.test_client()
    diffs = 0
    start = time.monotonic()
    with api.app.app_context():
        for n, url in enumerate(urls, 1):
            a = fetch(client, "sqlite", url)
            b = fetch(client, "postgres", url)
            if url.endswith("status") and a[0] == b[0] == 200:
                a, b = (a[0], normalize_status(a[1])), (b[0], normalize_status(b[1]))
                if b"BAD FORMAT" in a[1] + b[1]:
                    a = (a[0], a[1] + b" (format)")  # force a reported difference
            if a != b:
                diffs += 1
                if diffs <= args.max_diffs:
                    print(f"\nDIFF {url}: status {a[0]} vs {b[0]}")
                    sa = json.dumps(json.loads(a[1]), indent=1, sort_keys=True).splitlines() if a[1][:1] in b"{[" else [a[1].decode()]
                    sb = json.dumps(json.loads(b[1]), indent=1, sort_keys=True).splitlines() if b[1][:1] in b"{[" else [b[1].decode()]
                    print("\n".join(list(difflib.unified_diff(sa, sb, "sqlite", "postgres", lineterm=""))[:40]))
            if n % args.progress == 0 or n == len(urls):
                elapsed = time.monotonic() - start
                eta = elapsed / n * (len(urls) - n)
                print(f"... {n}/{len(urls)} ({n * 100 // len(urls)}%), {diffs} differences, "
                      f"{elapsed / 60:.1f} min elapsed, ~{eta / 60:.1f} min left, now: {url.split('?')[0]}",
                      flush=True)

    print(f"\n{len(urls)} requests compared ({len(ids)} gestore, {len(centers)} aroundme centers): "
          f"{diffs} differences")
    sys.exit(1 if diffs else 0)


if __name__ == "__main__":
    main()
