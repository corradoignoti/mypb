"""Add one day of prices (one prezzo_alle_8 CSV) to prezzi_storico.

The day is taken from the CSV banner ("Estrazione del yyyy-mm-dd"). A day
already in storico_snapshot is skipped, so running it twice is harmless;
--force reloads it, overwriting that day's prices.

Usage: python -m jobs.append_storico <csv> [--fonte giornaliero|archivio] [--force]
"""
import argparse

from jobs import mimit
from jobs.db import connect
from jobs.storico import ensure_partition


def append_storico(conn, csv_path, fonte="giornaliero", force=False, name=None):
    """csv_path: a file path, or an open text stream (then pass name for messages)."""
    csv_name = name or csv_path
    banner, rows = mimit.read_csv(csv_path, mimit.PREZZI_COLUMNS, name=csv_name)
    giorno = mimit.banner_date(banner)
    if giorno is None:
        raise ValueError(f"{csv_name}: no date in banner {banner!r}")

    already = conn.execute(
        "SELECT 1 FROM storico_snapshot WHERE data = %s", (giorno,)
    ).fetchone()
    if already and not force:
        print(f"append_storico: {giorno} already present, skipped")
        return False

    prezzi, skipped = mimit.parse_prezzi(rows)
    if not prezzi:
        raise RuntimeError(f"{csv_name}: no valid rows")

    conflict = (
        "DO UPDATE SET prezzo = EXCLUDED.prezzo, dt_comu = EXCLUDED.dt_comu"
        if force else "DO NOTHING"
    )
    with conn.transaction():
        ensure_partition(conn, giorno)
        conn.execute(
            "CREATE TEMP TABLE storico_in (id_impianto integer, carburante text, "
            "is_self boolean, prezzo numeric(6,3), dt_comu timestamp) ON COMMIT DROP"
        )
        with conn.cursor() as cur:
            with cur.copy(
                "COPY storico_in (id_impianto, carburante, is_self, prezzo, dt_comu) FROM STDIN"
            ) as copy:
                for rec in prezzi:
                    copy.write_row(rec[:5])
        conn.execute(
            "INSERT INTO prezzi_storico (data, id_impianto, carburante, is_self, prezzo, dt_comu) "
            "SELECT %s, id_impianto, carburante, is_self, prezzo, dt_comu FROM storico_in "
            "ON CONFLICT (id_impianto, carburante, is_self, data) " + conflict,
            (giorno,),
        )
        conn.execute(
            "INSERT INTO storico_snapshot (data, fonte, righe, imported_at) "
            "VALUES (%s, %s, %s, now()) "
            "ON CONFLICT (data) DO UPDATE SET fonte = EXCLUDED.fonte, "
            "righe = EXCLUDED.righe, imported_at = EXCLUDED.imported_at",
            (giorno, fonte, len(prezzi)),
        )

    print(f"append_storico: {giorno} <- {len(prezzi)} prezzi ({skipped} skipped, fonte={fonte})")
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("csv")
    ap.add_argument("--fonte", default="giornaliero", choices=["giornaliero", "archivio"])
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    with connect() as conn:
        append_storico(conn, args.csv, args.fonte, args.force)


if __name__ == "__main__":
    main()
