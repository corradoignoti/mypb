# MyPB

Flask API + web frontend to find nearby Italian fuel stations (impianti)
and compare prices, over `mypb.db` (SQLite), moving to PostgreSQL (see
[PostgreSQL and price history](#postgresql-and-price-history)). Mobile-first, installable as
a PWA, Material Design 3 styling, Italian UI.

Latest project version with daily updated data is available on [https://mypb.fizban.net](https://mypb.fizban.net)

```
mypb/
├── mypb-api/     Flask API (gestore, aroundme, Swagger docs)
├── frontend/     Static HTML/CSS/JS webapp (table + map views, PWA)
├── dev.sh        Run API + frontend together for local dev
├── license.txt   MIT
└── docker-compose.yml
```

## Get the code

```bash
git clone https://github.com/corradoignoti/mypb.git
cd mypb
```

Or, if you don't have `git`, download the ZIP and extract it:

```bash
curl -L -o mypb.zip https://github.com/corradoignoti/mypb/archive/refs/heads/master.zip
unzip mypb.zip && cd mypb-master
```

## Data

`mypb-api/mypb.db` holds two tables:

- `anagrafica_impianti_attivi` — station registry (idImpianto, Gestore,
  Bandiera, Nome Impianto, Indirizzo, Comune, Provincia, Latitudine,
  Longitudine, ...)
- `prezzo_alle_8` — fuel prices per station (idImpianto, descCarburante,
  prezzo, isSelf, dtComu)

The db file itself is not committed (see `mypb-api/.gitignore`). Rebuild it
from the CSVs in `mypb-api/source-files/` with:

```bash
cd mypb-api
./import_source_files.sh
```

## PostgreSQL and price history

The data is moving from SQLite to PostgreSQL, which also keeps one year of
daily price history per station. The batch jobs in `mypb-api/jobs/` load
PostgreSQL; `/gestore/<id>/storico` always reads it. `/status`, `/gestore`
and `/aroundme` read the database chosen by `DB_BACKEND` (`sqlite`, the
default, or `postgres`): both give byte-identical responses on the same data,
so apps already installed see no change.

Switching the API to PostgreSQL:

```bash
# 1. load the same MIMIT files into both databases (from mypb-api/)
./download_mimit_csv.sh && ./import_source_files.sh
python -m jobs.import_correnti source-files
# 2. compare every /gestore and a sample of /aroundme and /status: must print "0 differences"
python scripts/compare_backends.py
# 3. set DB_BACKEND=postgres in .env, then: docker compose up -d api
#    rollback: DB_BACKEND=sqlite, docker compose up -d api
```

In Docker, step 2 is `docker compose run --rm api python scripts/compare_backends.py`
(the container sees `mypb.db` through its mount).

To reproduce SQLite's answers exactly, `impianti` and `prezzi_correnti` keep
the CSV text of the values returned as strings (`*_testo` columns) and the
CSV row order (`riga`, used to order ties).

Tables (schema in `mypb-api/migrations/`, applied by `python -m jobs.migrate`):

- `impianti`, `prezzi_correnti` — same data as the SQLite tables, typed
  (`latitudine`/`longitudine` are `NULL` when the CSV value is not a number)
- `prezzi_storico` — price at 8 a.m. per day, station, fuel and self/servito,
  partitioned by month; partitions older than 13 months are dropped
- `storico_snapshot` — the days present in `prezzi_storico` (a missing day
  means no data, not an unchanged price)
- `import_info` — banner and time of the last import of each MIMIT file

Jobs (run from `mypb-api/`, with `DATABASE_URL` set):

```bash
python -m jobs.daily                        # download today's CSVs, then all the steps below
python -m jobs.daily --source-dir source-files   # same, on CSVs already downloaded
python -m jobs.migrate                      # apply pending migrations
python -m jobs.import_correnti [dir]        # replace impianti + prezzi_correnti
python -m jobs.append_storico <csv> [--fonte archivio] [--force]   # add one day to the history
python -m jobs.manutenzione [--dry-run]     # create next partitions, drop expired ones
python -m jobs.backfill_storico [--dal D] [--al D] [--archivio-dir DIR]   # fill the history from the MIMIT archive
```

`append_storico` skips a day already loaded, so every job can be re-run.
The MIMIT quarterly archive
(`https://opendatacarburanti.mise.gov.it/categorized/prezzo_alle_8/{YYYY}/{YYYY}_{Q}_tr.tar.gz`)
holds one `prezzo_alle_8-YYYYMMDD.csv` per day in the same format.
`jobs.backfill_storico` downloads the quarters covering `--dal`..`--al`
(default: the last 365 days), loads the days not yet in `storico_snapshot`
straight from the archives, and lists the days still missing. A quarter is
published only after it ends (404 until then, reported and skipped): re-run
the backfill then to fill it. In Docker:

```bash
docker compose run --rm api python -m jobs.backfill_storico
```

`./dev.sh` starts the `db` service and applies the migrations; locally,
`DATABASE_URL` is `postgresql://mypb:mypb-dev@127.0.0.1:5432/mypb` unless
`POSTGRES_PASSWORD` is set in `.env`.

## API (`mypb-api/`)

Every endpoint is also served under `/v1/` (e.g. `/v1/aroundme`). The mobile
apps use the `/v1/` routes, which must stay backward compatible once an app
version is in the stores; the web frontend keeps using the unprefixed ones.

### `GET /gestore/<id_impianto>`

Full registry data + all fuel prices for one station.

An EV charging station (`idImpianto` `ev-<PUN locationId>`, see
[EV charging stations](#ev-charging-stations)) has the same fields with
`prezzi: []` and `connettori`: one entry per (`presa`, `corrente`,
`potenzaKw`) with `quanti`, the number of such connectors, highest power
first. `presa` is the OCPI connector standard (e.g. `IEC_62196_T2`),
`corrente` `AC` or `DC`, `potenzaKw` the max power in kW (`null` if unknown).
`503` when PostgreSQL is unavailable.

```bash
curl "http://localhost:5000/gestore/59183"
```

### `GET /gestore/<id_impianto>/storico`

Daily price history of one station, with statistics, read from PostgreSQL
(`DATABASE_URL`; `503` when it is not configured or unreachable). Full
contract for the apps: [MyPB – Storico prezzi: piano e contratto API v1](https://claude.ai/artifact/4STdTAeXoVjF7KVDweVux5).

| param | required | default | notes |
|-------|----------|---------|-------|
| `periodo` | no | `anno` | rolling window ending today (Europe/Rome): `settimana` (7 days), `mese` (30), `anno` (365), or `custom` |
| `dal`, `al` | only with `custom` | — | `yyyy-mm-dd`, `today - 365 days <= dal <= al <= today`; rejected with other periods |
| `fuel` | no | — | exact `descCarburante` |
| `self` | no | — | `0` (servito) / `1` (self) |

One series per (`carburante`, `isSelf`) with at least one price recorded in
the period, with one point per day. A day without a row means the price did
not change, so it carries the last recorded price, also one from before the
period, with no day limit: `prezzo` is the price in force that day and
`dataPrezzo` the day it comes from (equal to `data` when recorded that day);
both are `null` only before the first known price. `statistiche` cover every
day with a price, carried ones included (a price that held 20 days weighs 20
days in `media`): `min`/`max` with the first day of the period they occur
(`dataMin`, `dataMax`), `media`, `primo` (price in force on the first day
with one), `ultimo` (price in force on the last day), `variazioneAssoluta`
(`ultimo - primo`), `variazionePerc` (2 decimals), `giorniConDati` (days with
a price recorded that day), `giorniCoperti` (days with a price, recorded or
carried), `giorniTotali`. `serie` is empty when the station has no
history in the period; `404` for an unknown station. `giorniDisponibili` is
the number of days of the period present in the history for any station:
`0` means there is no MIMIT data for the period yet (e.g. a quarter the
archive has not published), as opposed to a station without prices.

```bash
curl "http://localhost:5000/v1/gestore/3464/storico?periodo=mese&fuel=Benzina&self=1"
```

### `GET /aroundme`

Stations within a radius of a point.

| param    | required | default | notes |
|----------|----------|---------|-------|
| `lat`, `lon` | yes | — | client coordinates |
| `radius` | no | `5` | km |
| `sort`   | no | `alpha` (`distance` with `fuel=Elettrico`) | `alpha` (by nomeImpianto), `price` (cheapest first, ties broken by distance) or `distance` (nearest first) |
| `order`  | no | `asc` | `asc` / `desc` |
| `fuel`   | required if `sort=price` | — | e.g. `Benzina`, `Gasolio`; `Elettrico` for EV charging stations |
| `self`   | no | — | `0` (servito) / `1` (self); refused with `fuel=Elettrico` |
| `potenza` | no | — | only with `fuel=Elettrico`: `ac`, `dc` (below 150 kW) or `hpc` (DC from 150 kW), stations with at least one such connector |
| `limit`  | no | — | max results, applied after sorting |

`count` is the number of results returned, `total` the number of stations
within the radius (they differ only when `limit` cuts the list).

With `fuel=Elettrico` the results are EV charging stations instead of fuel
stations, in the same shape: `sort` must be `distance`, there is no `prezzo`,
and `potenzaMaxKw` is the highest power of their connectors in kW (of the
`potenza` class when given; `null` if unknown). The PUN has no station name,
so `nomeImpianto`, `gestore` and `bandiera` are the operator; `bandieraLogo`
and `tipoImpianto` are `null`, `provincia` is the full name ("Milano").
`503` when PostgreSQL is unavailable.

```bash
curl "http://localhost:5000/aroundme?lat=37.333935&lon=13.595533&radius=5&sort=price&fuel=Benzina"
```

### Brand logos

Every station in `/gestore` and `/aroundme` has a `bandieraLogo` field: the
file name of its brand logo, or `null` when the brand has none. Fetch the
image from `GET /logos/<file>` (or `/v1/logos/<file>`), e.g.
`/v1/logos/eni.svg`; responses are cacheable for a day. Clients draw their
own placeholder when it is `null` (the web frontend shows the brand's
initial in a circle coloured by a hash of the name).

Logos live in `mypb-api/logos/` and are mapped from the lowercased
`Bandiera` value in `BRAND_LOGOS` in `app.py`; sources are listed in
`mypb-api/logos/SOURCES.md`.

```bash
curl -O "http://localhost:5000/logos/eni.svg"
```

### `GET /status`

Prices update status, shown in the frontend footer.

- `dataEstrazione` — MIMIT extraction date of `prezzo_alle_8`, taken from
  the CSV banner line (`Estrazione del ...`)
- `dataImportazione` — ISO 8601 UTC timestamp of the import into `mypb.db`
- `ultimaComunicazione` — most recent `dtComu` among the prices
- `storicoDal`, `storicoAl` — first and last day of price history
  (`yyyy-mm-dd`, from PostgreSQL), `null` when there is none or PostgreSQL
  is unavailable
- `ricaricaAggiornataAl` — ISO 8601 UTC timestamp of the last import of the
  EV charging stations, `null` likewise

The first two come from the `import_info` table written by
`import_source_files.sh`; they are `null` for a db imported before that
table existed (re-run the importer).

```bash
curl "http://localhost:5000/status"
```

Interactive Swagger docs: `http://localhost:5000/apidocs/`

### EV charging stations

`fuel=Elettrico` in `/aroundme` and `ev-` ids in `/gestore` serve the EV
charging points of the [PUN](https://www.piattaformaunicanazionale.it/)
(Piattaforma Unica Nazionale, GSE), CC BY 4.0: credit "Dati colonnine: GSE,
Piattaforma Unica Nazionale". `jobs.import_pun` (a non-blocking step of
`aggiorna-dati.sh`) downloads them every day into PostgreSQL
(`ricarica_stazioni`, one row per PUN location, and `ricarica_connettori`);
a failed import keeps the previous day's data. The PUN has no open data file
anymore: the job calls its portal API with guest Cognito credentials (about
900 requests, a few minutes). No prices for now: the PUN tariffs are rare and
incomplete. Full contract for the apps:
[MyPB API: Elettrico](https://claude.ai/artifact/B5vwxZkoux1gijQMWFg7Ge).

```bash
curl "http://localhost:5000/v1/aroundme?lat=45.4642&lon=9.19&radius=2&fuel=Elettrico&potenza=dc&limit=5"
```

### Run locally

```bash
cd mypb-api
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py
```

Serves on `http://127.0.0.1:5000` (Flask dev server, `debug=True`).

## Frontend (`frontend/`)

Plain HTML/CSS/JS, no build step, mobile-first responsive layout themed
with Material Design 3 (Roboto, elevation, filled/outlined/tonal
buttons). Two tabs:

- **Qui attorno** — on load, tries to geolocate and runs a default search
  automatically (falls back to a warning explaining why sharing location
  helps if denied/unsupported). Search starts as a short form (Indirizzo,
  Usa posizione, Carburante); "Ricerca avanzata" reveals Lat/Lon, Raggio,
  Ordina per (Alfabetico / Prezzo / Distanza), Ordine, Tipo. Results show as a table (tap a row for
  details) or an OpenStreetMap/Leaflet map with numbered pins. Numbers
  display with Italian decimal notation (`1,959`). Above the results, an
  **Il più economico in zona** card highlights the cheapest station for
  the search (lowest price, ties to the nearest, as in the mobile apps;
  none with alphabetical sort): clicking it opens the station's details in
  the table view, or its popup in the map view, where its pin is green.
  **Elettrico** in the fuel picker searches EV charging stations instead
  (`fuel=Elettrico`, always nearest first): Ordina per and Tipo are hidden,
  a Potenza filter (Tutte / AC / DC below 150 kW / HPC from 150 kW, the
  API's `potenza`) appears, the last column and the map popups show the
  station's highest power (`potenzaMaxKw`) and there is no cheapest card.
- **Cerca gestore** — look up a single station by `idImpianto`. Its
  **Andamento prezzi** section charts the price history from
  `/gestore/<id>/storico` with [Chart.js](https://www.chartjs.org/) (loaded
  from jsDelivr with an SRI hash; if it fails to load, statistics and the
  daily table still work). It shows one fuel at a time, as two step lines for
  self and servito; a day without data breaks the line. Above the chart are
  the period presets (Settimana / Mese / Anno / Personalizzato, the last
  limited to the past 365 days) and the fuel picker. Below it are min / max /
  media / variazione per series, a "Dati parziali" note when some days have
  no data, and a collapsible day-by-day table. For a charging station
  (`ev-…` id) it shows the operator and a table of its connectors (presa
  with the OCPI standard mapped to its common name, e.g. `IEC_62196_T2_COMBO`
  → CCS Combo 2, corrente, potenza, quante) instead of prices, and no
  history.

The footer credits the data sources (MIMIT, GSE PUN as its CC BY 4.0
licence requires, OpenStreetMap) and shows when prices and charging
stations were last updated (`/status`).

`about.html` and `privacy.html` are linked from the footer.
`privacy-ios.html` is the privacy policy of the iOS app (its App Store
privacy policy URL) and `privacy-android.html` that of the Android app (its
Google Play privacy policy URL); keep each in sync with its app's in-app
Privacy screen.
The app is
installable (manifest + service worker); a dismissible banner prompts
"Aggiungi a Home" on supported browsers, with manual instructions on iOS
Safari.

The API base URL is set in `config.js` (defaults to
`http://127.0.0.1:5000`), templated from `config.js.template` at
container startup (see Docker section) — no runtime UI control for it.

### Run locally

```bash
cd frontend
python3 -m http.server 8000
```

Open `http://127.0.0.1:8000`. Make sure the API is running too, and that
its CORS config (`flask-cors`, already enabled in `app.py`) allows the
frontend's origin.

### Run both at once

```bash
./dev.sh
```

Creates `mypb-api/.venv` if missing, then runs the API (auto-reload) on
`:5000` and the frontend on `:8000` (override with `FRONTEND_PORT`).
Ctrl-C stops both.

## Docker deployment

```bash
# 1. build mypb.db if you haven't already (see Data section above)
cd mypb-api && ./import_source_files.sh && cd ..

# 2. set the public API URL the browser will call — replace with your
#    server's IP/domain and the api port (9050, mapped below) — and the
#    PostgreSQL password
cp .env.example .env
# edit .env: API_BASE_URL=http://203.0.113.10:9050, POSTGRES_PASSWORD=$(openssl rand -hex 24)

# 3. build and start both containers
docker compose up -d --build

# 4. check they're up
docker compose ps
curl http://203.0.113.10:9050/apidocs/
```

Open `http://203.0.113.10:9080` for the frontend.

Daily update, from cron on the Docker host (MIMIT publishes the CSVs once a
day; safe to re-run):

```cron
30 9 * * * /path/to/mypb/aggiorna-dati.sh >> /path/to/mypb/aggiorna-dati.log 2>&1
```

`aggiorna-dati.sh` downloads the MIMIT CSVs once and loads that same copy
into SQLite (`import_source_files.sh`) and PostgreSQL (`jobs.daily
--source-dir`), so the two databases always hold the same data; then it runs
`backup-db.sh`. Any failing step stops it with a non-zero exit code:
`download_mimit_csv.sh` fails on an HTTP error or on a file that is not a
MIMIT CSV, keeping the previous files, so a bad download never reaches the
databases. The log ends with `== ... end` after a successful run.

Weekly history backfill, also from cron:

```cron
0 10 * * 1 /path/to/mypb/recupera-storico.sh >> /path/to/mypb/recupera-storico.log 2>&1
```

`recupera-storico.sh` runs `jobs.backfill_storico` for the last 365 days.
Days already loaded are skipped, so it only loads data once MIMIT publishes
the quarterly archive covering a gap: the days of the quarter in progress
before the daily job started fill by themselves within a week of the
publication. Archives are kept in `archivio-mimit/` (downloaded once, deleted
after 400 days). It shares a lock with `aggiorna-dati.sh`: either waits up to
an hour for the other instead of writing at the same time.

### Backups

`backup-db.sh [dest_dir]` dumps PostgreSQL (`pg_dump`, custom format,
compressed with gzip level 9 inside the dump) to
`backups/mypb-YYYYmmdd-HHMMSS.dump` (or `dest_dir`, or `$BACKUP_DIR`),
checks the dump can be read back, then deletes the dumps older than
`$BACKUP_DAYS` days (default 3; only after a successful dump, so a failing
backup never removes the old ones). `aggiorna-dati.sh` runs it after every update; a dump with a year of
history is about 160 MB and takes about a minute. Copy `backups/` off the server too, e.g. with rsync.

Restore (recreate the database empty, then load the dump; `pg_restore
--clean` over an existing database fails on the history partitions):

```bash
docker compose stop api
docker compose exec -T db psql -U mypb -d postgres -c "DROP DATABASE mypb WITH (FORCE)" -c "CREATE DATABASE mypb"
docker compose exec -T db pg_restore -U mypb -d mypb --no-owner --exit-on-error < backups/mypb-YYYYmmdd-HHMMSS.dump
docker compose start api
```

- `db` — PostgreSQL 17, data in the `pgdata` volume, port `5432` bound to
  `127.0.0.1` only. `POSTGRES_PASSWORD` in `.env` is required.

- `api` — gunicorn-served Flask app, host port `9050` (container `5000`).
  `mypb.db` is mounted read-only from `mypb-api/mypb.db`, not baked into
  the image — it must exist before `docker compose up` (step 1).
- `frontend` — nginx-served static site, host port `9080` (container
  `80`). `API_BASE_URL` is templated into `config.js` at container
  startup, so the same image can target any API host. `nginx.conf`
  sends `Cache-Control: no-cache` for HTML/JS/CSS so browsers and CDNs
  (e.g. Cloudflare) revalidate them and pick up a new deploy immediately.

**`API_BASE_URL` must be reachable from the browser**, not just from the
Docker host — a container-internal name like `http://api:5000` will not
work, since the frontend's JS calls it client-side.

No TLS or reverse proxy is set up; both services are exposed as plain
HTTP. Put a reverse proxy (Caddy, nginx + certbot, ...) in front for a
public-facing deployment.

### Prebuilt images

`.github/workflows/docker-publish.yml` builds both images (linux/amd64 and
linux/arm64) on every push to `master` and pushes them to GitHub Container
Registry, tagged `latest` and `sha-<short commit>`:

- `ghcr.io/corradoignoti/mypb-api`
- `ghcr.io/corradoignoti/mypb-frontend`

To use them instead of building locally, replace `build:` with `image:` in
`docker-compose.yml` (e.g. `image: ghcr.io/corradoignoti/mypb-api:latest`)
and run `docker compose pull && docker compose up -d`. New packages on
GHCR are private by default — make them public in the package settings,
or `docker login ghcr.io` on the server first.

## License

MIT — see `license.txt`.
