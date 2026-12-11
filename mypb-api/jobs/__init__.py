"""Batch jobs on the PostgreSQL database (run as `python -m jobs.<name>`).

  jobs.migrate          apply pending migrations/*.sql
  jobs.import_correnti  replace impianti + prezzi_correnti from MIMIT CSVs
  jobs.append_storico   add one prezzo_alle_8 CSV (one day) to prezzi_storico
  jobs.manutenzione     create upcoming partitions, drop expired ones
  jobs.daily            all of the above, after downloading today's CSVs
  jobs.backfill_storico fill prezzi_storico from the MIMIT quarterly archive
  jobs.import_pun       replace the EV charging stations from the PUN (GSE)

All of them read the connection string from DATABASE_URL.
"""
