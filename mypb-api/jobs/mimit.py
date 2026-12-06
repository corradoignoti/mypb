"""Download and parse MIMIT CSV files.

Format (daily files and the quarterly archive alike):
  line 1: banner "Estrazione del yyyy-mm-dd"
  line 2: header, "|"-separated (older archived files, e.g. 2025 Q4, use ";";
          read_csv detects which one from the header)
  line 3+: rows with the same separator, no quoting (the data contains
           stray `"`, hence csv.QUOTE_NONE)
"""
import csv
import math
import re
import urllib.request
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

BASE_URL = "https://www.mimit.gov.it/images/exportCSV"
DAILY_FILES = ("anagrafica_impianti_attivi.csv", "prezzo_alle_8.csv")

ANAGRAFICA_COLUMNS = [
    "idImpianto", "Gestore", "Bandiera", "Tipo Impianto", "Nome Impianto",
    "Indirizzo", "Comune", "Provincia", "Latitudine", "Longitudine",
]
PREZZI_COLUMNS = ["idImpianto", "descCarburante", "prezzo", "isSelf", "dtComu"]


def download(url, dest_path, timeout=120):
    req = urllib.request.Request(url, headers={"User-Agent": "mypb-jobs"})
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest_path, "wb") as out:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)


def banner_date(banner):
    """'Estrazione del 2026-11-21' -> date(2026, 11, 21), or None."""
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", banner or "")
    return date(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def read_csv(source, expected_columns, name=None):
    """Return (banner, rows): rows are lists padded/truncated to the header width.

    source is a file path or an open text stream (e.g. a member of a tar
    archive wrapped in io.TextIOWrapper). Raises ValueError if the header
    is not the expected one.
    """
    if isinstance(source, str):
        with open(source, newline="", encoding="utf-8") as f:
            return read_csv(f, expected_columns, name=source)
    banner = source.readline().strip()
    header_line = source.readline()
    # current files use "|"; archived files up to (at least) 2025 Q4 use ";"
    delimiter = next((d for d in ("|", ";") if d in header_line), "|")
    header = [c.strip() for c in header_line.rstrip("\r\n").split(delimiter)]
    reader = csv.reader(source, delimiter=delimiter, quoting=csv.QUOTE_NONE)
    if header != expected_columns:
        raise ValueError(f"{name or 'csv'}: unexpected header {header}")
    n = len(header)
    rows = [(row + [None] * n)[:n] for row in reader if row]
    return banner, rows


def to_int(s):
    try:
        return int(s.strip())
    except (AttributeError, ValueError):
        return None


def to_float(s):
    """Finite float, or None (also for 'nan'/'inf')."""
    try:
        f = float(s.strip())
    except (AttributeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def to_decimal(s):
    """Finite Decimal, or None."""
    try:
        d = Decimal(s.strip())
    except (AttributeError, InvalidOperation):
        return None
    return d if d.is_finite() else None


def to_timestamp(s):
    """'26/06/2026 19:00:20' -> datetime, or None."""
    try:
        return datetime.strptime(s.strip(), "%d/%m/%Y %H:%M:%S")
    except (AttributeError, ValueError):
        return None


def parse_prezzi(rows):
    """Return (records, skipped): records are
    (id_impianto, carburante, is_self, prezzo, dt_comu, prezzo_testo, dt_comu_testo):
    real types first, then the CSV text of prezzo and dtComu. carburante is
    kept exactly as in the CSV (the API matches `fuel` against it, as on
    SQLite). skipped counts rows with an invalid value (they would not fit
    the schema).
    """
    good, skipped = [], 0
    for id_, carb, prezzo, is_self, dt in rows:
        rec = (
            to_int(id_),
            carb,
            {"0": False, "1": True}.get((is_self or "").strip()),
            to_decimal(prezzo),
            to_timestamp(dt),
            prezzo,
            dt,
        )
        # numeric(6,3) holds < 1000; a price outside (0, 1000) is a data error
        if rec[0] is None or not (carb or "").strip() or None in rec[2:5] or not 0 < rec[3] < 1000:
            skipped += 1
            continue
        good.append(rec)
    return good, skipped


def parse_anagrafica(rows):
    """Return (records, skipped): records are the 10 anagrafica columns with
    id as int and coordinates as float (None when not a finite number), then
    the CSV text of latitudine and longitudine. Text columns are kept exactly
    as in the CSV, as the SQLite importer did.
    """
    good, skipped = [], 0
    for row in rows:
        id_ = to_int(row[0])
        if id_ is None:
            skipped += 1
            continue
        good.append((id_, *row[1:8], to_float(row[8]), to_float(row[9]), row[8], row[9]))
    return good, skipped
