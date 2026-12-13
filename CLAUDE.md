# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

MyPB finds nearby Italian fuel stations (impianti) and compares prices. Two independent parts:

- `mypb-api/` — single-file Flask API (`app.py`) over a SQLite db `mypb.db`, Swagger docs via flasgger at `/apidocs/`. Being migrated to PostgreSQL: the batch jobs in `mypb-api/jobs/` already load it (schema in `mypb-api/migrations/`); `/status`, `/gestore` and `/aroundme` read SQLite or PostgreSQL according to `DB_BACKEND` (`sqlite` default | `postgres`), through the `load_*()` functions in `app.py`, which must return identical values on both backends (`scripts/compare_backends.py` diffs every response byte for byte). `/gestore/<id>/storico` and the `storicoDal`/`storicoAl` fields of `/status` always read PostgreSQL through a lazily created `psycopg_pool` pool (`pg_pool()`).
- `frontend/` — plain HTML/CSS/JS PWA, no build step, no framework. Italian UI, Material Design 3 styling, Leaflet/OpenStreetMap map, Nominatim for address geocoding, Chart.js (CDN + SRI) for the price history in the gestore tab. Chart colors come from CSS custom properties (`--series-self`, `--series-servito`, `--chart-grid`, `--chart-axis`, light and dark values), read at render time; self/servito keep their color whatever is shown. The aroundme table/map toggle is `.view-btn[data-view]`; the history period buttons reuse `.view-btn` with `data-periodo`, so scope selectors by data attribute. "Elettrico" in the fuel select switches the aroundme search to EV charging stations (`fuel=Elettrico&sort=distance`, optional `potenza`): fields that don't apply get `.mode-off` (not `.hidden`, which the "Ricerca avanzata" toggle owns); `ev-` ids in the gestore tab show connectors instead of prices and hide the history.

No test suite, linter, or formatter is configured.

## Commands

```bash
./dev.sh                              # PostgreSQL (compose service db) + migrations, API on :5000 (Flask debug/auto-reload), frontend on :8000 (FRONTEND_PORT to override); creates mypb-api/.venv if missing

# PostgreSQL jobs (run from mypb-api/, need DATABASE_URL; dev: postgresql://mypb:mypb-dev@127.0.0.1:5432/mypb)
python -m jobs.daily [--source-dir DIR]   # download CSVs, migrate, import_correnti, append_storico, manutenzione
python -m jobs.append_storico <csv> [--fonte archivio] [--force]   # one day into prezzi_storico (skips days already loaded)
python scripts/compare_backends.py      # SQLite vs PostgreSQL responses of /status, /gestore, /aroundme: must report 0 differences before DB_BACKEND=postgres
python -m jobs.backfill_storico [--dal D] [--al D] [--archivio-dir DIR]   # history from MIMIT quarterly archives (default last 365 days; re-runnable)
python -m jobs.import_pun               # EV charging stations from the PUN (GSE) into ricarica_stazioni/ricarica_connettori (~900 signed requests)

# Data (run from mypb-api/)
./download_mimit_csv.sh               # fetch prezzo_alle_8.csv + anagrafica_impianti_attivi.csv from mimit.gov.it into source-files/ (fails, keeping the old files, on HTTP errors or non-CSV content)
./import_source_files.sh              # rebuild mypb.db from source-files/*.csv (each CSV -> table of same name, full replace)

# Docker
docker compose up -d --build          # db (127.0.0.1:5432), api on host :9050, frontend on host :9080; requires mypb-api/mypb.db, API_BASE_URL and POSTGRES_PASSWORD in .env
./aggiorna-dati.sh                    # daily update (cron on the host): download CSVs once -> SQLite import -> jobs.daily --source-dir -> backup-db.sh; stops at the first failing step
./recupera-storico.sh                 # weekly cron: jobs.backfill_storico (last 365 days) with archives cached in archivio-mimit/; shares /tmp/mypb-db-jobs.lock with aggiorna-dati.sh (each waits up to 1h for the other)
./backup-db.sh [dest_dir]             # pg_dump to backups/, deletes dumps older than BACKUP_DAYS=3 days, verified with pg_restore --list; restore steps in the script header (recreate the db, then pg_restore: --clean fails on partitions)
```

## Architecture notes

- **Data is not committed.** `mypb.db` and `source-files/` are gitignored. The db is mounted read-only into the api container, so it can be swapped without rebuilding.
- **All db columns are TEXT.** The importer stores every CSV column as TEXT (column names keep spaces, e.g. `"Nome Impianto"`, so they must be quoted in SQL). Numeric comparisons in SQL need `CAST(... AS REAL)` — a bare `BETWEEN` on `Latitudine`/`Longitudine` does a string comparison and silently drops rows.
- **MIMIT CSV format:** line 1 is a banner (skipped), line 2 the pipe-separated header, no quoting (the data contains stray `"` characters, which is why the importer uses Python's `csv` with `QUOTE_NONE` instead of sqlite3 `.import`).
- **`/aroundme` flow:** bounding-box prefilter in SQL (~111 km/degree), then exact haversine filter in Python. With `sort=price`, it takes the min price per station for the given `fuel` (optionally filtered by `self`), sorts priced stations by price with distance as a tie-breaker (two stable sorts), and always puts stations without a price last regardless of `order`.
- **API responses use camelCase keys** mapped from db column names in `row_to_impianto()`; the frontend relies on these names.
- **Frontend API base URL** comes from `window.APP_CONFIG.apiBase` in `frontend/config.js`. In Docker, `docker-entrypoint.d/40-envsubst-config.sh` regenerates `config.js` from `config.js.template` using `API_BASE_URL` at container startup. That URL is called from the browser, so it must be publicly reachable (not `http://api:5000`).
- **PostgreSQL schema** (`mypb-api/migrations/NNN_*.sql`, applied in order by `jobs.migrate`; never edit an applied file, add a new one): typed snake_case columns, unlike SQLite; `impianti`/`prezzi_correnti` also keep the CSV text of values the API returns as strings (`*_testo`) and the CSV order (`riga`, the tie-breaker SQLite used implicitly), so the mobile apps already shipped get byte-identical `/v1` responses. `prezzi_storico` has one row per day per (impianto, carburante, is_self), range-partitioned by month (`prezzi_storico_YYYY_MM`, created by `jobs.storico.ensure_partition`, dropped after 13 months by `jobs.manutenzione`); `storico_snapshot` lists the loaded days, so a missing day means no data. `jobs.db.connect()` uses autocommit: wrap multi-statement writes in `with conn.transaction()`.
- **EV charging stations** (`fuel=Elettrico`, ids `ev-<locationId>`): PostgreSQL only, whatever `DB_BACKEND` says (`503` without it), so `compare_backends.py` does not cover them. `jobs.import_pun` talks to the PUN portal API with SigV4 written by hand (stdlib only, no boto/requests) and guest Cognito credentials; it refuses an import with fewer than half the current stations. A PUN location has no name: name/gestore/bandiera are the operator. No prices are exposed (PUN tariffs are sparse); power classes: `ac`, `dc` < 150 kW, `hpc` DC >= 150 kW (`HPC_MIN_KW`).
- **Service worker** (`sw.js`) does no caching; it exists only to meet PWA installability criteria.
- When changing API parameters or response shape, update the flasgger YAML docstring on the endpoint, the module docstring in `app.py`, and the API section of `README.md`.
