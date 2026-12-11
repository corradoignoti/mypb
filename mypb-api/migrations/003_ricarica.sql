-- EV charging stations from the PUN (Piattaforma Unica Nazionale, GSE),
-- loaded by jobs.import_pun (full replace on every import, one transaction).
-- The API serves them as impianti with idImpianto 'ev-' || id_location.

-- One row per PUN location (a station: one or more EVSE)
CREATE TABLE ricarica_stazioni (
    id_location text PRIMARY KEY,         -- PUN locationId
    operatore   text,                     -- businessName of its EVSE
    indirizzo   text,
    comune      text,
    provincia   text,                     -- PUN "state": full name, not the code
    latitudine  double precision NOT NULL,
    longitudine double precision NOT NULL
);
CREATE INDEX ricarica_stazioni_lat_lon_idx ON ricarica_stazioni (latitudine, longitudine);

-- One row per connector of an EVSE
CREATE TABLE ricarica_connettori (
    id_location text NOT NULL,
    id_evse     text NOT NULL,
    presa       text,                     -- OCPI standard, e.g. IEC_62196_T2
    corrente    text NOT NULL CHECK (corrente IN ('AC', 'DC')),
    potenza_kw  numeric(6,1)              -- NULL when the PUN has no max power
);
CREATE INDEX ricarica_connettori_location_idx ON ricarica_connettori (id_location);

-- The import date goes in import_info (nome = 'pun', banner and
-- data_estrazione NULL): /status returns it as ricaricaAggiornataAl.
