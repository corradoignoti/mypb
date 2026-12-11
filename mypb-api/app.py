"""
Flask API on mypb.db (SQLite).

Tables:
  anagrafica_impianti_attivi(idImpianto, Gestore, Bandiera, "Tipo Impianto",
                              "Nome Impianto", Indirizzo, Comune, Provincia,
                              Latitudine, Longitudine)
  prezzo_alle_8(idImpianto, descCarburante, prezzo, isSelf, dtComu)
  import_info(tableName, banner, importedAt)   -- written by the importer

Data: /status, /gestore and /aroundme read SQLite (mypb.db) or PostgreSQL
(DATABASE_URL) as set by DB_BACKEND=sqlite|postgres, with byte-identical
responses (scripts/compare_backends.py checks it); /gestore/<id>/storico
always reads PostgreSQL.

Endpoints (each one is served both unprefixed, used by the web frontend,
and under /v1/, used by the mobile apps; /v1/ must stay backward
compatible once an app version has shipped):
  GET /status
      -> prices update status: MIMIT extraction date of prezzo_alle_8,
         when it was imported, and the latest dtComu among the prices;
         storicoDal/storicoAl: first and last day of price history
         (from PostgreSQL; null when there is none or it is unreachable);
         ricaricaAggiornataAl: when the EV charging stations were last
         imported from the PUN (ISO 8601 UTC; null likewise).

  GET /gestore/<id_impianto>/storico?periodo=settimana|mese|anno|custom
              &dal=<yyyy-mm-dd>&al=<yyyy-mm-dd>&fuel=<descCarburante>&self=0|1
      -> daily price history of one impianto, read from PostgreSQL
         (DATABASE_URL). One series per (carburante, isSelf), one point per
         day of the period (prezzo null on days without data) and its
         statistiche (min/max with their dates, media, primo, ultimo,
         variazioneAssoluta, variazionePerc, giorniConDati, giorniTotali).
         giorniDisponibili: days of the period loaded for any impianto
         (0 = no MIMIT data for the period yet, e.g. a quarter not published).
         Periods are rolling windows ending today (Europe/Rome): settimana
         7 days, mese 30, anno 365 (default); custom needs dal and al,
         with today - 365 days <= dal <= al <= today.

  GET /gestore/<id_impianto>
      -> anagrafica row + all fuel prices for that impianto.
         For an EV charging station (idImpianto "ev-<PUN locationId>",
         PostgreSQL only): the same fields, prezzi [] and connettori
         (presa, corrente AC|DC, potenzaKw, quanti), highest power first.

  GET /aroundme?lat=<f>&lon=<f>&radius=<km>&sort=alpha|price|distance
              &order=asc|desc&fuel=<descCarburante>&self=0|1
              &potenza=ac|dc|hpc&limit=<n>
      -> impianti within radius km of (lat, lon).
      sort=alpha (default): alphabetical by "Nome Impianto".
      sort=price: cheapest first (ascending) by min(prezzo) of `fuel`
                  (fuel is required for sort=price; self=0/1 optional
                  to restrict to servito/self).
      sort=distance: nearest first.
      order flips any sort (asc default, or desc).
      fuel=Elettrico: EV charging stations (PUN, read from PostgreSQL)
                  instead of fuel stations, in the same shape: no prezzo,
                  potenzaMaxKw (highest connector power, kW) instead.
                  sort must be distance (its default); self is refused;
                  potenza=ac|dc|hpc keeps the stations with a connector of
                  that class (dc below 150 kW, hpc from 150 kW).
      limit (optional, > 0) keeps only the first n results after sorting;
      count is the number returned, total the number within the radius.

  GET /logos/<file>
      -> brand logo image (SVG). Impianti in /gestore and /aroundme carry
         bandieraLogo: the file name to fetch here, or null when the brand
         has no logo (clients then draw their own placeholder).
"""
import atexit
import math
import os
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from flasgger import Swagger
from flask import Flask, g, jsonify, request, send_from_directory
from flask_cors import CORS
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

DB_PATH = "mypb.db"
DATABASE_URL = os.environ.get("DATABASE_URL")
# Where /status, /gestore and /aroundme read from: "sqlite" (mypb.db) or
# "postgres" (DATABASE_URL). Both give byte-identical responses on the same
# data (check with scripts/compare_backends.py); switching back is just this
# variable. /gestore/<id>/storico always reads PostgreSQL.
DB_BACKEND = os.environ.get("DB_BACKEND", "sqlite").strip().lower()
if DB_BACKEND not in ("sqlite", "postgres"):
    raise RuntimeError(f"DB_BACKEND must be 'sqlite' or 'postgres', not {DB_BACKEND!r}")
if DB_BACKEND == "postgres" and not DATABASE_URL:
    raise RuntimeError("DB_BACKEND=postgres requires DATABASE_URL")
TZ = ZoneInfo("Europe/Rome")

# /storico: days covered by each periodo, ending today; custom ranges may
# start at most STORICO_MAX_GIORNI days before today
PERIODI = {"settimana": 7, "mese": 30, "anno": 365}
STORICO_MAX_GIORNI = 365
LOGO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logos")

# EV charging stations (PUN, loaded into PostgreSQL by jobs.import_pun): the
# "fuel" that selects them in /aroundme, the idImpianto prefix that tells them
# apart from MIMIT impianti, and the power classes of the potenza filter
ELETTRICO = "Elettrico"
EV_PREFIX = "ev-"
HPC_MIN_KW = 150
POTENZA_SQL = {
    "ac": "c.corrente = 'AC'",
    "dc": f"c.corrente = 'DC' AND (c.potenza_kw IS NULL OR c.potenza_kw < {HPC_MIN_KW})",
    "hpc": f"c.corrente = 'DC' AND c.potenza_kw >= {HPC_MIN_KW}",
}

# lowercased, trimmed Bandiera -> file in LOGO_DIR (see logos/SOURCES.md)
BRAND_LOGOS = {
    "agip eni": "eni.svg",
    "api-ip": "ip.svg",
    "q8": "q8.svg",
    "esso": "esso.svg",
    "tamoil": "tamoil.svg",
    "lukoil": "lukoil.svg",
    "repsol": "repsol.svg",
}

app = Flask(__name__)
app.config["DB_BACKEND"] = DB_BACKEND
CORS(app)  # allow frontend/ (served from another origin) to call the API
app.config["SWAGGER"] = {"title": "MyPB API", "uiversion": 3}
swagger = Swagger(app, template={
    "info": {
        "title": "MyPB API",
        "description": "Query gestori (impianti carburante) da mypb.db.",
        "version": "1.0.0",
    }
})


def get_db():
    db = getattr(g, "_db", None)
    if db is None:
        db = g._db = sqlite3.connect(DB_PATH)
        db.row_factory = sqlite3.Row
    return db


@app.teardown_appcontext
def close_db(exception):
    db = getattr(g, "_db", None)
    if db is not None:
        db.close()


_pg_pool = None


def pg_pool():
    """PostgreSQL connection pool, created on first use (i.e. after gunicorn
    forks its workers); None when DATABASE_URL is not set."""
    global _pg_pool
    if _pg_pool is None and DATABASE_URL:
        _pg_pool = ConnectionPool(
            DATABASE_URL, min_size=1, max_size=4, open=True,
            kwargs={"autocommit": True}, timeout=3,
        )
        # close it before interpreter shutdown: left to __del__, its worker
        # threads cannot be joined anymore (PythonFinalizationError on 3.14)
        atexit.register(_pg_pool.close)
    return _pg_pool


def pg_rows(sql, params=None):
    """Run a PostgreSQL query; rows as dicts."""
    with pg_pool().connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            return cur.fetchall()


# ---- data access for /status, /gestore, /aroundme ---------------------------
# Each function has a SQLite and a PostgreSQL implementation returning the
# same values; rows use the SQLite column names, so row_to_impianto() and the
# endpoints do not depend on the backend. On PostgreSQL the values returned
# as strings come from the *_testo columns (the CSV text) and rows are
# ordered by riga (the CSV order SQLite returned them in), so responses stay
# byte-identical.

PG_IMPIANTO_COLUMNS = (
    'id_impianto::text AS "idImpianto", gestore AS "Gestore", bandiera AS "Bandiera", '
    'tipo_impianto AS "Tipo Impianto", nome_impianto AS "Nome Impianto", '
    'indirizzo AS "Indirizzo", comune AS "Comune", provincia AS "Provincia", '
    'latitudine_testo AS "Latitudine", longitudine_testo AS "Longitudine"'
)


def pg_id(id_impianto):
    """The int id for PostgreSQL, or None when SQLite's text match on
    idImpianto would not find it (e.g. "059183", "abc")."""
    if id_impianto.isdigit() and str(int(id_impianto)) == id_impianto:
        return int(id_impianto)
    return None


def load_import_info():
    """(banner, importedAt as ISO 8601 UTC to the second) of prezzo_alle_8, or None."""
    if app.config["DB_BACKEND"] == "postgres":
        rows = pg_rows("SELECT banner, imported_at FROM import_info WHERE nome = 'prezzo_alle_8'")
        if not rows:
            return None
        imported = rows[0]["imported_at"].astimezone(timezone.utc).isoformat(timespec="seconds")
        return rows[0]["banner"], imported
    try:
        info = get_db().execute(
            "SELECT banner, importedAt FROM import_info WHERE tableName = 'prezzo_alle_8'"
        ).fetchone()
    except sqlite3.OperationalError:
        return None  # db imported before import_info existed
    return (info["banner"], info["importedAt"]) if info is not None else None


def load_ultima_comunicazione():
    """Most recent dtComu text among the prices, or None."""
    if app.config["DB_BACKEND"] == "postgres":
        rows = pg_rows(
            "SELECT dt_comu_testo FROM prezzi_correnti ORDER BY dt_comu DESC, riga LIMIT 1"
        )
        return rows[0]["dt_comu_testo"] if rows else None
    # dtComu is "dd/mm/yyyy hh:mm:ss" TEXT; reorder to yyyymmdd... to take MAX
    row = get_db().execute(
        "SELECT dtComu FROM prezzo_alle_8 "
        "ORDER BY substr(dtComu, 7, 4) || substr(dtComu, 4, 2) || substr(dtComu, 1, 2) "
        "|| substr(dtComu, 12) DESC LIMIT 1"
    ).fetchone()
    return row["dtComu"] if row else None


def load_impianto(id_impianto):
    """Anagrafica row of one impianto, or None."""
    if app.config["DB_BACKEND"] == "postgres":
        id_int = pg_id(id_impianto)
        if id_int is None:
            return None
        rows = pg_rows(
            f"SELECT {PG_IMPIANTO_COLUMNS} FROM impianti WHERE id_impianto = %s", (id_int,)
        )
        return rows[0] if rows else None
    return get_db().execute(
        'SELECT * FROM anagrafica_impianti_attivi WHERE idImpianto = ?',
        (id_impianto,),
    ).fetchone()


def load_prezzi(id_impianto):
    """Price rows (descCarburante, prezzo, isSelf, dtComu) of one impianto, in CSV order."""
    if app.config["DB_BACKEND"] == "postgres":
        id_int = pg_id(id_impianto)
        if id_int is None:
            return []
        return pg_rows(
            'SELECT carburante AS "descCarburante", prezzo_testo AS prezzo, '
            'CASE WHEN is_self THEN \'1\' ELSE \'0\' END AS "isSelf", dt_comu_testo AS "dtComu" '
            'FROM prezzi_correnti WHERE id_impianto = %s ORDER BY riga',
            (id_int,),
        )
    return get_db().execute(
        'SELECT descCarburante, prezzo, isSelf, dtComu '
        'FROM prezzo_alle_8 WHERE idImpianto = ?',
        (id_impianto,),
    ).fetchall()


def load_impianti_bbox(lat_min, lat_max, lon_min, lon_max):
    """Anagrafica rows inside the bounding box, in CSV order."""
    if app.config["DB_BACKEND"] == "postgres":
        return pg_rows(
            f"SELECT {PG_IMPIANTO_COLUMNS} FROM impianti "
            "WHERE latitudine BETWEEN %s AND %s AND longitudine BETWEEN %s AND %s "
            "ORDER BY riga",
            (lat_min, lat_max, lon_min, lon_max),
        )
    # Latitudine/Longitudine have TEXT affinity; CAST to REAL or a bare
    # BETWEEN does lexicographic string comparison and silently drops rows.
    return get_db().execute(
        'SELECT * FROM anagrafica_impianti_attivi '
        'WHERE CAST(Latitudine AS REAL) BETWEEN ? AND ? '
        'AND CAST(Longitudine AS REAL) BETWEEN ? AND ?',
        (lat_min, lat_max, lon_min, lon_max),
    ).fetchall()


def load_min_prezzi(fuel, is_self):
    """{idImpianto: lowest price (float)} for one fuel, optionally self ("1") or servito ("0")."""
    if app.config["DB_BACKEND"] == "postgres":
        sql = (
            "SELECT id_impianto::text AS id, min(prezzo) AS p FROM prezzi_correnti "
            "WHERE carburante = %s"
        )
        params = [fuel]
        if is_self is not None:
            sql += " AND is_self = %s"
            params.append(is_self == "1")
        rows = pg_rows(sql + " GROUP BY id_impianto", params)
        return {r["id"]: float(r["p"]) for r in rows}
    sql = (
        'SELECT idImpianto, MIN(CAST(prezzo AS REAL)) AS minPrezzo '
        'FROM prezzo_alle_8 WHERE descCarburante = ?'
    )
    params = [fuel]
    if is_self is not None:
        sql += ' AND isSelf = ?'
        params.append(is_self)
    rows = get_db().execute(sql + ' GROUP BY idImpianto', params).fetchall()
    return {r["idImpianto"]: r["minPrezzo"] for r in rows}


# ---- EV charging stations (always PostgreSQL) -------------------------------

def load_ricarica_bbox(lat_min, lat_max, lon_min, lon_max, potenza):
    """Charging stations inside the bounding box with potenza_max (Decimal or
    None): the highest power of their connectors, of the potenza class only
    when given; with potenza, stations without such a connector are left out."""
    on = f" AND {POTENZA_SQL[potenza]}" if potenza else ""
    having = " HAVING count(c.id_location) > 0" if potenza else ""
    return pg_rows(
        "SELECT s.id_location, s.operatore, s.indirizzo, s.comune, s.provincia, "
        "s.latitudine, s.longitudine, max(c.potenza_kw) AS potenza_max "
        "FROM ricarica_stazioni s "
        f"LEFT JOIN ricarica_connettori c ON c.id_location = s.id_location{on} "
        "WHERE s.latitudine BETWEEN %s AND %s AND s.longitudine BETWEEN %s AND %s "
        "GROUP BY s.id_location" + having + " ORDER BY s.id_location",
        (lat_min, lat_max, lon_min, lon_max),
    )


def load_ricarica(id_location):
    """(station row, [connector groups]) of one charging station, or None."""
    rows = pg_rows(
        "SELECT id_location, operatore, indirizzo, comune, provincia, latitudine, longitudine "
        "FROM ricarica_stazioni WHERE id_location = %s",
        (id_location,),
    )
    if not rows:
        return None
    connettori = pg_rows(
        "SELECT presa, corrente, potenza_kw, count(*) AS quanti FROM ricarica_connettori "
        "WHERE id_location = %s GROUP BY presa, corrente, potenza_kw "
        "ORDER BY potenza_kw DESC NULLS LAST, corrente DESC, presa NULLS LAST",
        (id_location,),
    )
    return rows[0], connettori


def ricarica_to_impianto(row):
    """A charging station in the shape of row_to_impianto(): the PUN has no
    station name, so name, gestore and bandiera are its operator."""
    return {
        "idImpianto": EV_PREFIX + row["id_location"],
        "gestore": row["operatore"],
        "bandiera": row["operatore"],
        "bandieraLogo": None,
        "tipoImpianto": None,
        "nomeImpianto": row["operatore"],
        "indirizzo": row["indirizzo"],
        "comune": row["comune"],
        "provincia": row["provincia"],
        "latitudine": str(row["latitudine"]),
        "longitudine": str(row["longitudine"]),
    }


def kw(value):
    return float(value) if value is not None else None


def oggi():
    """Today's date in Italy (MIMIT data and users are Italian)."""
    return datetime.now(TZ).date()


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def row_to_impianto(row):
    return {
        "idImpianto": row["idImpianto"],
        "gestore": row["Gestore"],
        "bandiera": row["Bandiera"],
        "bandieraLogo": BRAND_LOGOS.get((row["Bandiera"] or "").strip().lower()),
        "tipoImpianto": row["Tipo Impianto"],
        "nomeImpianto": row["Nome Impianto"],
        "indirizzo": row["Indirizzo"],
        "comune": row["Comune"],
        "provincia": row["Provincia"],
        "latitudine": row["Latitudine"],
        "longitudine": row["Longitudine"],
    }


@app.get("/status")
@app.get("/v1/status")
def status():
    """
    Stato di aggiornamento dei prezzi.
    ---
    tags:
      - status
    responses:
      200:
        description: Date di aggiornamento dei prezzi (null se non disponibili)
        schema:
          type: object
          properties:
            dataEstrazione:
              type: string
              description: data di estrazione MIMIT di prezzo_alle_8 (dal banner del CSV)
            dataImportazione:
              type: string
              description: timestamp ISO 8601 (UTC) dell'import in mypb.db
            ultimaComunicazione:
              type: string
              description: dtComu più recente tra i prezzi (gg/mm/aaaa hh:mm:ss)
            storicoDal:
              type: string
              x-nullable: true
              description: primo giorno con storico prezzi (aaaa-mm-gg)
            storicoAl:
              type: string
              x-nullable: true
              description: ultimo giorno con storico prezzi (aaaa-mm-gg)
            ricaricaAggiornataAl:
              type: string
              x-nullable: true
              description: timestamp ISO 8601 (UTC) dell'ultimo import delle colonnine di ricarica (PUN)
    """
    data_estrazione = data_importazione = None
    info = load_import_info()
    if info is not None:
        banner, data_importazione = info
        m = re.search(r"Estrazione del\s+(.+)", banner or "", re.IGNORECASE)
        data_estrazione = m.group(1).strip() if m else (banner or None)

    ultima_comunicazione = load_ultima_comunicazione()

    storico_dal = storico_al = ricarica_al = None
    try:
        pool = pg_pool()
        if pool is not None:
            with pool.connection() as conn:
                storico_dal, storico_al = conn.execute(
                    "SELECT min(data), max(data) FROM storico_snapshot"
                ).fetchone()
                row = conn.execute(
                    "SELECT imported_at FROM import_info WHERE nome = 'pun'"
                ).fetchone()
                if row:
                    ricarica_al = row[0].astimezone(timezone.utc).isoformat(timespec="seconds")
    except Exception:
        # /status must keep working without PostgreSQL
        app.logger.exception("status: storico range / ricarica date unavailable")

    return jsonify({
        "dataEstrazione": data_estrazione,
        "dataImportazione": data_importazione,
        "ultimaComunicazione": ultima_comunicazione,
        "storicoDal": storico_dal.isoformat() if storico_dal else None,
        "storicoAl": storico_al.isoformat() if storico_al else None,
        "ricaricaAggiornataAl": ricarica_al,
    })


@app.get("/gestore/<id_impianto>")
@app.get("/v1/gestore/<id_impianto>")
def gestore(id_impianto):
    """
    Dati completi di un gestore/impianto.
    ---
    tags:
      - gestore
    parameters:
      - name: id_impianto
        in: path
        type: string
        required: true
        description: idImpianto da anagrafica_impianti_attivi
        example: "59183"
    responses:
      200:
        description: Anagrafica impianto + prezzi carburanti
        schema:
          type: object
          properties:
            idImpianto: {type: string}
            gestore: {type: string}
            bandiera: {type: string}
            bandieraLogo:
              type: string
              x-nullable: true
              description: file del logo da scaricare su /logos/{file}; null se il marchio non ha logo
            tipoImpianto: {type: string}
            nomeImpianto: {type: string}
            indirizzo: {type: string}
            comune: {type: string}
            provincia: {type: string}
            latitudine: {type: string}
            longitudine: {type: string}
            prezzi:
              type: array
              items:
                type: object
                properties:
                  carburante: {type: string}
                  prezzo: {type: string}
                  isSelf: {type: string}
                  dataComunicazione: {type: string}
            connettori:
              type: array
              description: >
                solo per le colonnine di ricarica (idImpianto "ev-..."): un gruppo
                per presa, corrente e potenza, dalla potenza più alta
              items:
                type: object
                properties:
                  presa:
                    type: string
                    x-nullable: true
                    description: standard OCPI del connettore (es. IEC_62196_T2)
                  corrente:
                    type: string
                    enum: [AC, DC]
                  potenzaKw:
                    type: number
                    x-nullable: true
                  quanti:
                    type: integer
                    description: connettori uguali nella stazione
      404:
        description: idImpianto non trovato
      503:
        description: colonnine di ricarica non disponibili (PostgreSQL non raggiungibile)
    """
    if id_impianto.startswith(EV_PREFIX):
        return gestore_ricarica(id_impianto[len(EV_PREFIX):])

    row = load_impianto(id_impianto)
    if row is None:
        return jsonify({"error": "idImpianto not found"}), 404

    prezzi = load_prezzi(id_impianto)

    data = row_to_impianto(row)
    data["prezzi"] = [
        {
            "carburante": p["descCarburante"],
            "prezzo": p["prezzo"],
            "isSelf": p["isSelf"],
            "dataComunicazione": p["dtComu"],
        }
        for p in prezzi
    ]
    return jsonify(data)


def gestore_ricarica(id_location):
    """/gestore for a charging station: no prices, its connectors instead."""
    if pg_pool() is None:
        return jsonify({"error": "charging stations are not available"}), 503
    try:
        found = load_ricarica(id_location)
    except Exception:
        app.logger.exception("gestore: ricarica query failed")
        return jsonify({"error": "charging stations are not available"}), 503
    if found is None:
        return jsonify({"error": "idImpianto not found"}), 404
    row, connettori = found
    data = ricarica_to_impianto(row)
    data["prezzi"] = []
    data["connettori"] = [
        {"presa": c["presa"], "corrente": c["corrente"],
         "potenzaKw": kw(c["potenza_kw"]), "quanti": c["quanti"]}
        for c in connettori
    ]
    return jsonify(data)


def periodo_range(args, today):
    """(periodo, dal, al) from the query args, or raise ValueError(message)."""
    periodo = args.get("periodo", "anno").lower()
    dal_s, al_s = args.get("dal"), args.get("al")
    if periodo in PERIODI:
        if dal_s or al_s:
            raise ValueError("dal and al are allowed only with periodo=custom")
        return periodo, today - timedelta(days=PERIODI[periodo] - 1), today
    if periodo != "custom":
        raise ValueError("periodo must be one of: settimana, mese, anno, custom")
    if not dal_s or not al_s:
        raise ValueError("dal and al (yyyy-mm-dd) are required with periodo=custom")
    try:
        dal, al = date.fromisoformat(dal_s), date.fromisoformat(al_s)
    except ValueError:
        raise ValueError("dal and al must be dates in yyyy-mm-dd format")
    if dal > al:
        raise ValueError("dal must not be after al")
    if al > today:
        raise ValueError(f"al must not be after today ({today})")
    if dal < today - timedelta(days=STORICO_MAX_GIORNI):
        raise ValueError(
            f"dal must not be before {today - timedelta(days=STORICO_MAX_GIORNI)} "
            f"({STORICO_MAX_GIORNI} days ago)"
        )
    return periodo, dal, al


def carry_forward(points, previous):
    """Carry the last known price over the days without data.

    A day without a row for the series means its price did not change: it
    holds until the next one. points = [(date, Decimal|None)] in date order;
    previous = (date, Decimal) of the last price before the period, or None.
    Returns [(date, price, price_day)], price_day being the day the price
    comes from (== date when it was recorded that day); price and price_day
    are None only before the first known price.
    """
    last = previous
    carried = []
    for d, p in points:
        if p is not None:
            last = (d, p)
        carried.append((d, last[1], last[0]) if last else (d, None, None))
    return carried


def statistiche(punti, giorni_totali):
    """Statistics of one series over every day with a price, recorded or
    carried (see carry_forward): a price that held for 20 days weighs 20 days in
    the mean. punti = [(date, Decimal|None, date|None)] in date order."""
    valori = [(d, p) for d, p, _ in punti if p is not None]
    stats = {
        "min": None, "dataMin": None, "max": None, "dataMax": None,
        "media": None, "primo": None, "ultimo": None,
        "variazioneAssoluta": None, "variazionePerc": None,
        "giorniConDati": sum(1 for d, p, dp in punti if p is not None and dp == d),
        "giorniCoperti": len(valori),
        "giorniTotali": giorni_totali,
    }
    if not valori:
        return stats
    d_min, p_min = min(valori, key=lambda v: v[1])  # min/max keep the first day
    d_max, p_max = max(valori, key=lambda v: v[1])
    primo, ultimo = valori[0][1], valori[-1][1]
    stats.update({
        "min": float(p_min), "dataMin": d_min.isoformat(),
        "max": float(p_max), "dataMax": d_max.isoformat(),
        "media": round(float(sum(p for _, p in valori) / len(valori)), 3),
        "primo": float(primo), "ultimo": float(ultimo),
        "variazioneAssoluta": float(ultimo - primo),
        "variazionePerc": round(float((ultimo - primo) / primo * 100), 2),
    })
    return stats


@app.get("/gestore/<id_impianto>/storico")
@app.get("/v1/gestore/<id_impianto>/storico")
def storico(id_impianto):
    """
    Storico giornaliero dei prezzi di un impianto, con statistiche.
    ---
    tags:
      - gestore
    parameters:
      - name: id_impianto
        in: path
        type: string
        required: true
        example: "59183"
      - name: periodo
        in: query
        type: string
        enum: [settimana, mese, anno, custom]
        required: false
        default: anno
        description: >
          finestra mobile che termina oggi (ora italiana): settimana = 7 giorni,
          mese = 30, anno = 365; custom = da dal ad al
      - name: dal
        in: query
        type: string
        format: date
        required: false
        description: primo giorno (aaaa-mm-gg), solo e obbligatorio con periodo=custom; non prima di oggi - 365 giorni
      - name: al
        in: query
        type: string
        format: date
        required: false
        description: ultimo giorno (aaaa-mm-gg), solo e obbligatorio con periodo=custom; non dopo oggi
      - name: fuel
        in: query
        type: string
        required: false
        description: descCarburante esatto (es. Benzina, Gasolio); assente = tutti
      - name: self
        in: query
        type: string
        enum: ["0", "1"]
        required: false
        description: 0 = servito, 1 = self; assente = entrambi
    responses:
      200:
        description: >
          Una serie per (carburante, isSelf) con un punto per ogni giorno del
          periodo. Nei giorni senza dati vale l'ultimo prezzo registrato
          (anche prima del periodo), senza limite di giorni; dataPrezzo dice
          da quale giorno viene. Ci sono solo le serie con almeno un prezzo
          registrato nel periodo; serie vuota se l'impianto non ha storico
          nel periodo.
        schema:
          type: object
          properties:
            idImpianto: {type: string}
            periodo: {type: string}
            dal: {type: string, format: date}
            al: {type: string, format: date}
            giorniDisponibili:
              type: integer
              description: >
                giorni del periodo presenti nello storico, per qualsiasi
                impianto (prezzi MIMIT caricati). 0 = per questo periodo non
                ci sono ancora dati (es. trimestre non ancora pubblicato da
                MIMIT), da distinguere da un impianto senza prezzi.
            serie:
              type: array
              items:
                type: object
                properties:
                  carburante: {type: string}
                  isSelf: {type: string}
                  punti:
                    type: array
                    items:
                      type: object
                      properties:
                        data: {type: string, format: date}
                        prezzo:
                          type: number
                          x-nullable: true
                          description: >
                            prezzo in vigore quel giorno: nei giorni senza dati
                            è l'ultimo prezzo registrato, anche se precedente
                            al periodo; null solo prima del primo prezzo noto
                        dataPrezzo:
                          type: string
                          format: date
                          x-nullable: true
                          description: >
                            giorno a cui risale il prezzo: uguale a data se
                            registrato quel giorno, precedente se riportato;
                            null quando prezzo è null
                  statistiche:
                    type: object
                    description: >
                      calcolate su tutti i giorni con un prezzo, registrato o
                      riportato; tutti null (tranne i conteggi) se la serie
                      non ha prezzi
                    properties:
                      min: {type: number, x-nullable: true}
                      dataMin: {type: string, format: date, x-nullable: true, description: primo giorno del periodo con il prezzo minimo}
                      max: {type: number, x-nullable: true}
                      dataMax: {type: string, format: date, x-nullable: true, description: primo giorno del periodo con il prezzo massimo}
                      media: {type: number, x-nullable: true, description: media dei prezzi giornalieri, giorni riportati compresi}
                      primo: {type: number, x-nullable: true, description: prezzo in vigore il primo giorno con un prezzo}
                      ultimo: {type: number, x-nullable: true, description: prezzo in vigore l'ultimo giorno del periodo}
                      variazioneAssoluta: {type: number, x-nullable: true, description: ultimo - primo}
                      variazionePerc: {type: number, x-nullable: true, description: (ultimo - primo) / primo * 100, 2 decimali}
                      giorniConDati: {type: integer, description: giorni con un prezzo registrato quel giorno}
                      giorniCoperti: {type: integer, description: giorni con un prezzo, registrato o riportato}
                      giorniTotali: {type: integer}
      400:
        description: parametri non validi
      404:
        description: idImpianto non trovato
      503:
        description: database dello storico non disponibile
    """
    try:
        periodo, dal, al = periodo_range(request.args, oggi())
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    fuel = request.args.get("fuel")
    is_self = request.args.get("self")
    if is_self is not None and is_self not in ("0", "1"):
        return jsonify({"error": "self must be 0 or 1"}), 400

    if not id_impianto.isdigit():
        return jsonify({"error": "idImpianto not found"}), 404
    id_int = int(id_impianto)

    pool = pg_pool()
    if pool is None:
        return jsonify({"error": "price history is not available"}), 503

    filtri, params = "", {"id": id_int, "dal": dal, "al": al}
    if fuel:
        filtri += " AND carburante = %(fuel)s"
        params["fuel"] = fuel
    if is_self is not None:
        filtri += " AND is_self = %(self)s"
        params["self"] = is_self == "1"

    try:
        with pool.connection() as conn:
            if conn.execute(
                "SELECT 1 FROM impianti WHERE id_impianto = %(id)s", params
            ).fetchone() is None:
                return jsonify({"error": "idImpianto not found"}), 404
            # days of the period loaded for any impianto: tells "no data yet
            # for this period" apart from "this impianto had no prices"
            giorni_disponibili = conn.execute(
                "SELECT count(*) FROM storico_snapshot WHERE data BETWEEN %(dal)s AND %(al)s",
                params,
            ).fetchone()[0]
            # every (carburante, is_self) seen in the period x every day of
            # the period; days without a row come back with prezzo NULL
            rows = conn.execute(
                "WITH serie AS ("
                "  SELECT DISTINCT carburante, is_self FROM prezzi_storico"
                "  WHERE id_impianto = %(id)s AND data BETWEEN %(dal)s AND %(al)s" + filtri +
                "), giorni AS ("
                "  SELECT d::date AS data FROM generate_series(%(dal)s::date, %(al)s::date, '1 day') d"
                ") "
                "SELECT s.carburante, s.is_self, g.data, p.prezzo "
                "FROM serie s CROSS JOIN giorni g "
                "LEFT JOIN prezzi_storico p ON p.id_impianto = %(id)s "
                "  AND p.carburante = s.carburante AND p.is_self = s.is_self AND p.data = g.data "
                "ORDER BY s.carburante, s.is_self, g.data",
                params,
            ).fetchall()
            # last price of each series before the period, carried into its
            # first days (partitions are kept 13 months, so it looks back at
            # most that far)
            previous = {
                (carburante, self_flag): (data, prezzo)
                for carburante, self_flag, data, prezzo in conn.execute(
                    "SELECT DISTINCT ON (carburante, is_self) carburante, is_self, data, prezzo "
                    "FROM prezzi_storico WHERE id_impianto = %(id)s AND data < %(dal)s" + filtri +
                    " ORDER BY carburante, is_self, data DESC",
                    params,
                ).fetchall()
            }
    except Exception:
        app.logger.exception("storico: query failed")
        return jsonify({"error": "price history is not available"}), 503

    giorni_totali = (al - dal).days + 1
    serie = []
    for carburante, self_flag, data, prezzo in rows:
        if not serie or (serie[-1]["carburante"], serie[-1]["_self"]) != (carburante, self_flag):
            serie.append({"carburante": carburante, "_self": self_flag, "_punti": []})
        serie[-1]["_punti"].append((data, prezzo))
    for s in serie:
        s["_punti"] = carry_forward(s["_punti"], previous.get((s["carburante"], s["_self"])))

    return jsonify({
        "idImpianto": id_impianto,
        "periodo": periodo,
        "dal": dal.isoformat(),
        "al": al.isoformat(),
        "giorniDisponibili": giorni_disponibili,
        "serie": [
            {
                "carburante": s["carburante"],
                "isSelf": "1" if s["_self"] else "0",
                "punti": [
                    {
                        "data": d.isoformat(),
                        "prezzo": float(p) if p is not None else None,
                        "dataPrezzo": dp.isoformat() if dp is not None else None,
                    }
                    for d, p, dp in s["_punti"]
                ],
                "statistiche": statistiche(s["_punti"], giorni_totali),
            }
            for s in serie
        ],
    })


@app.get("/aroundme")
@app.get("/v1/aroundme")
def aroundme():
    """
    Gestori entro un raggio dalla posizione cliente.
    ---
    tags:
      - aroundme
    parameters:
      - name: lat
        in: query
        type: number
        required: true
        example: 37.333935
      - name: lon
        in: query
        type: number
        required: true
        example: 13.595533
      - name: radius
        in: query
        type: number
        required: false
        default: 5
        description: raggio di ricerca in km
      - name: sort
        in: query
        type: string
        enum: [alpha, price, distance]
        required: false
        default: alpha (distance con fuel=Elettrico)
        description: >
          alpha = alfabetico su nomeImpianto; price = dal meno caro (richiede fuel);
          distance = dal più vicino (l'unico ammesso con fuel=Elettrico)
      - name: order
        in: query
        type: string
        enum: [asc, desc]
        required: false
        default: asc
      - name: fuel
        in: query
        type: string
        required: false
        description: >
          descCarburante, obbligatorio se sort=price (es. Benzina, Gasolio);
          Elettrico = colonnine di ricarica (PUN) al posto dei distributori
      - name: self
        in: query
        type: string
        enum: ["0", "1"]
        required: false
        description: filtra isSelf (0=servito, 1=self); non ammesso con fuel=Elettrico
      - name: potenza
        in: query
        type: string
        enum: [ac, dc, hpc]
        required: false
        description: >
          solo con fuel=Elettrico: stazioni con almeno un connettore della classe
          (ac = corrente alternata, dc = continua sotto i 150 kW, hpc = continua da 150 kW)
      - name: limit
        in: query
        type: integer
        required: false
        description: numero massimo di risultati (dopo l'ordinamento); assente = tutti
    responses:
      200:
        description: Lista impianti entro il raggio
        schema:
          type: object
          properties:
            center:
              type: object
              properties:
                lat: {type: number}
                lon: {type: number}
            radiusKm: {type: number}
            sort: {type: string}
            order: {type: string}
            count:
              type: integer
              description: numero di risultati restituiti
            total:
              type: integer
              description: numero di impianti entro il raggio (prima di limit)
            results:
              type: array
              items:
                type: object
                properties:
                  idImpianto: {type: string}
                  gestore: {type: string}
                  bandiera: {type: string}
                  bandieraLogo:
                    type: string
                    x-nullable: true
                    description: file del logo da scaricare su /logos/{file}; null se il marchio non ha logo
                  nomeImpianto: {type: string}
                  distanceKm: {type: number}
                  prezzo: {type: number}
                  potenzaMaxKw:
                    type: number
                    x-nullable: true
                    description: >
                      solo con fuel=Elettrico: potenza massima dei connettori in kW
                      (della classe scelta con potenza)
      400:
        description: parametri mancanti o non validi
      503:
        description: colonnine di ricarica non disponibili (PostgreSQL non raggiungibile)
    """
    try:
        lat = float(request.args["lat"])
        lon = float(request.args["lon"])
    except (KeyError, ValueError):
        return jsonify({"error": "lat and lon query params (floats) are required"}), 400

    try:
        radius_km = float(request.args.get("radius", 5))
    except ValueError:
        return jsonify({"error": "radius must be a number"}), 400
    if radius_km <= 0:
        return jsonify({"error": "radius must be > 0"}), 400

    fuel = request.args.get("fuel")
    elettrico = fuel == ELETTRICO

    sort = request.args.get("sort", "distance" if elettrico else "alpha").lower()
    if sort not in ("alpha", "price", "distance"):
        return jsonify({"error": "sort must be 'alpha', 'price' or 'distance'"}), 400
    if elettrico and sort != "distance":
        return jsonify({"error": f"sort must be 'distance' when fuel={ELETTRICO}"}), 400

    order = request.args.get("order", "asc").lower()
    if order not in ("asc", "desc"):
        return jsonify({"error": "order must be 'asc' or 'desc'"}), 400

    if sort == "price" and not fuel:
        return jsonify({"error": "fuel is required when sort=price"}), 400

    is_self = request.args.get("self")
    if is_self is not None and is_self not in ("0", "1"):
        return jsonify({"error": "self must be 0 or 1"}), 400
    if elettrico and is_self is not None:
        return jsonify({"error": f"self is not allowed when fuel={ELETTRICO}"}), 400

    potenza = request.args.get("potenza")
    if potenza is not None:
        potenza = potenza.lower()
        if not elettrico:
            return jsonify({"error": f"potenza is allowed only when fuel={ELETTRICO}"}), 400
        if potenza not in POTENZA_SQL:
            return jsonify({"error": "potenza must be 'ac', 'dc' or 'hpc'"}), 400

    limit = request.args.get("limit")
    if limit is not None:
        try:
            limit = int(limit)
        except ValueError:
            return jsonify({"error": "limit must be an integer"}), 400
        if limit <= 0:
            return jsonify({"error": "limit must be > 0"}), 400

    # bounding-box prefilter (cheap) before exact haversine filter
    deg = radius_km / 111.0  # ~111 km per degree latitude
    results = []
    if elettrico:
        if pg_pool() is None:
            return jsonify({"error": "charging stations are not available"}), 503
        try:
            rows = load_ricarica_bbox(lat - deg, lat + deg, lon - deg, lon + deg, potenza)
        except Exception:
            app.logger.exception("aroundme: ricarica query failed")
            return jsonify({"error": "charging stations are not available"}), 503
        for row in rows:
            dist = haversine_km(lat, lon, row["latitudine"], row["longitudine"])
            if dist <= radius_km:
                item = ricarica_to_impianto(row)
                item["distanceKm"] = round(dist, 3)
                item["potenzaMaxKw"] = kw(row["potenza_max"])
                results.append(item)
    else:
        for row in load_impianti_bbox(lat - deg, lat + deg, lon - deg, lon + deg):
            try:
                rlat = float(row["Latitudine"])
                rlon = float(row["Longitudine"])
            except (TypeError, ValueError):
                continue
            dist = haversine_km(lat, lon, rlat, rlon)
            if dist <= radius_km:
                item = row_to_impianto(row)
                item["distanceKm"] = round(dist, 3)
                results.append(item)

    if sort == "distance":
        # stable sort: ties (same distance) keep the database order
        results.sort(key=lambda it: it["distanceKm"], reverse=(order == "desc"))
    elif sort == "price":
        price_map = load_min_prezzi(fuel, is_self)

        # impianti with no price for this fuel go last
        for item in results:
            item["prezzo"] = price_map.get(item["idImpianto"])

        priced = [it for it in results if it["prezzo"] is not None]
        unpriced = [it for it in results if it["prezzo"] is None]
        # sort() is stable, so sorting by distance first and price second
        # gives: price as the primary key, distance as tie-breaker (nearest
        # first) for impianti sharing the same price.
        priced.sort(key=lambda it: it["distanceKm"])
        priced.sort(key=lambda it: it["prezzo"], reverse=(order == "desc"))
        results = priced + unpriced  # no-price impianti always last
    else:
        results.sort(key=lambda it: (it["nomeImpianto"] or ""), reverse=(order == "desc"))

    total = len(results)
    if limit is not None:
        results = results[:limit]

    return jsonify({
        "center": {"lat": lat, "lon": lon},
        "radiusKm": radius_km,
        "sort": sort,
        "order": order,
        "count": len(results),
        "total": total,
        "results": results,
    })


@app.get("/logos/<path:filename>")
@app.get("/v1/logos/<path:filename>")
def logo(filename):
    """
    Logo di un marchio (bandiera).
    ---
    tags:
      - logos
    produces:
      - image/svg+xml
    parameters:
      - name: filename
        in: path
        type: string
        required: true
        description: valore di bandieraLogo restituito da /gestore o /aroundme
        example: eni.svg
    responses:
      200:
        description: immagine del logo
      404:
        description: logo non trovato
    """
    # send_from_directory rejects paths escaping LOGO_DIR
    return send_from_directory(LOGO_DIR, filename, max_age=86400)


if __name__ == "__main__":
    app.run(debug=True)
