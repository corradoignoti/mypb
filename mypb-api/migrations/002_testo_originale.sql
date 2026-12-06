-- Keep what the API needs to answer exactly as it did on SQLite:
--   riga       position in the CSV: SQLite returned rows in CSV order, which
--              decides the order of ties in /aroundme and of /gestore prezzi
--   *_testo    the CSV text of the values the API returns as strings
--              (latitudine, longitudine, prezzo, dtComu), so they are not
--              re-formatted from the typed columns
-- Filled by jobs.import_correnti; NULL until its first run after this migration.

ALTER TABLE impianti
    ADD COLUMN riga integer,
    ADD COLUMN latitudine_testo text,
    ADD COLUMN longitudine_testo text;

ALTER TABLE prezzi_correnti
    ADD COLUMN riga integer,
    ADD COLUMN prezzo_testo text,
    ADD COLUMN dt_comu_testo text;

-- /aroundme?sort=price: min price per impianto for one fuel
CREATE INDEX prezzi_correnti_carburante_idx ON prezzi_correnti (carburante, is_self);
