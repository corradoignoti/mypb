"""Batch jobs on the PostgreSQL database (run as `python -m jobs.<name>`).

  jobs.migrate          apply pending migrations/*.sql
  jobs.import_correnti  replace impianti + prezzi_correnti from MIMIT CSVs
  jobs.append_storico   add one prezzo_alle_8 CSV (one day) to prezzi_storico
  jobs.manutenzione     create upcoming partitions, drop expired ones
  jobs.daily            all of the above, after downloading today's CSVs

All of them read the connection string from DATABASE_URL.
"""
