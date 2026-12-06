-- Initial PostgreSQL schema: same data as the SQLite tables, with real types.
-- Applied by `python -m jobs.migrate` (see jobs/migrate.py).

-- anagrafica_impianti_attivi.csv (full replace on every import)
CREATE TABLE impianti (
    id_impianto   integer PRIMARY KEY,
    gestore       text,
    bandiera      text,
    tipo_impianto text,
    nome_impianto text,
    indirizzo     text,
    comune        text,
    provincia     text,
    latitudine    double precision,   -- NULL when the CSV value is not a number
    longitudine   double precision
);
CREATE INDEX impianti_lat_lon_idx ON impianti (latitudine, longitudine);

-- prezzo_alle_8.csv (full replace on every import)
CREATE TABLE prezzi_correnti (
    id_impianto integer      NOT NULL,
    carburante  text         NOT NULL,   -- descCarburante
    is_self     boolean      NOT NULL,
    prezzo      numeric(6,3) NOT NULL,
    dt_comu     timestamp    NOT NULL,   -- Italian local time, as in the CSV
    PRIMARY KEY (id_impianto, carburante, is_self)
);

-- One row per day per (impianto, carburante, self): the price at 8 a.m.
-- of that day. Partitioned by month (partitions are created on demand by
-- the jobs and dropped by jobs.manutenzione after the retention period).
CREATE TABLE prezzi_storico (
    data        date         NOT NULL,
    id_impianto integer      NOT NULL,
    carburante  text         NOT NULL,
    is_self     boolean      NOT NULL,
    prezzo      numeric(6,3) NOT NULL,
    dt_comu     timestamp    NOT NULL,
    PRIMARY KEY (id_impianto, carburante, is_self, data)
) PARTITION BY RANGE (data);

-- Which days are in prezzi_storico: a day missing here means "no data",
-- not "price unchanged".
CREATE TABLE storico_snapshot (
    data        date        PRIMARY KEY,
    fonte       text        NOT NULL,   -- 'giornaliero' | 'archivio'
    righe       integer     NOT NULL,
    imported_at timestamptz NOT NULL DEFAULT now()
);

-- One row per imported MIMIT file (replaces SQLite's import_info).
CREATE TABLE import_info (
    nome            text PRIMARY KEY,   -- 'prezzo_alle_8' | 'anagrafica_impianti_attivi'
    banner          text,
    data_estrazione date,
    righe           integer     NOT NULL,
    imported_at     timestamptz NOT NULL DEFAULT now()
);
