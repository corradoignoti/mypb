"""Replace impianti and prezzi_correnti with the content of the MIMIT CSVs.

Both tables are emptied and reloaded in ONE transaction, so the API never
sees them empty or half loaded.

Usage: python -m jobs.import_correnti [source_dir]   (default: source-files)
"""
import os
import sys

from jobs import mimit
from jobs.db import connect


def import_correnti(conn, anagrafica_csv, prezzi_csv):
    a_banner, a_rows = mimit.read_csv(anagrafica_csv, mimit.ANAGRAFICA_COLUMNS)
    p_banner, p_rows = mimit.read_csv(prezzi_csv, mimit.PREZZI_COLUMNS)
    impianti, a_skipped = mimit.parse_anagrafica(a_rows)
    prezzi, p_skipped = mimit.parse_prezzi(p_rows)
    if not impianti or not prezzi:
        raise RuntimeError("import_correnti: a CSV has no valid rows, keeping current data")

    with conn.transaction():
        conn.execute("TRUNCATE impianti, prezzi_correnti")
        with conn.cursor() as cur:
            # riga = position in the CSV: the API orders ties by it, as
            # SQLite returned rows in CSV order
            with cur.copy(
                "COPY impianti (id_impianto, gestore, bandiera, tipo_impianto, nome_impianto, "
                "indirizzo, comune, provincia, latitudine, longitudine, "
                "latitudine_testo, longitudine_testo, riga) FROM STDIN"
            ) as copy:
                for riga, rec in enumerate(impianti):
                    copy.write_row((*rec, riga))
            with cur.copy(
                "COPY prezzi_correnti (id_impianto, carburante, is_self, prezzo, dt_comu, "
                "prezzo_testo, dt_comu_testo, riga) FROM STDIN"
            ) as copy:
                for riga, rec in enumerate(prezzi):
                    copy.write_row((*rec, riga))
        for nome, banner, n in (
            ("anagrafica_impianti_attivi", a_banner, len(impianti)),
            ("prezzo_alle_8", p_banner, len(prezzi)),
        ):
            conn.execute(
                "INSERT INTO import_info (nome, banner, data_estrazione, righe, imported_at) "
                "VALUES (%s, %s, %s, %s, now()) "
                "ON CONFLICT (nome) DO UPDATE SET banner = EXCLUDED.banner, "
                "data_estrazione = EXCLUDED.data_estrazione, righe = EXCLUDED.righe, "
                "imported_at = EXCLUDED.imported_at",
                (nome, banner, mimit.banner_date(banner), n),
            )

    print(f"import_correnti: {len(impianti)} impianti ({a_skipped} skipped), "
          f"{len(prezzi)} prezzi ({p_skipped} skipped)")


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else "source-files"
    with connect() as conn:
        import_correnti(
            conn,
            os.path.join(src, "anagrafica_impianti_attivi.csv"),
            os.path.join(src, "prezzo_alle_8.csv"),
        )


if __name__ == "__main__":
    main()
