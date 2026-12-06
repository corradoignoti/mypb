"""Apply pending migrations/NNN_*.sql files in order, each in its own transaction.

Usage: python -m jobs.migrate
"""
import os
import re

from jobs.db import connect

MIGRATIONS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "migrations")


def migrate(conn):
    with conn.transaction():
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
    applied = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    files = sorted(f for f in os.listdir(MIGRATIONS_DIR) if re.match(r"^\d+_.+\.sql$", f))
    for name in files:
        if name in applied:
            continue
        with open(os.path.join(MIGRATIONS_DIR, name), encoding="utf-8") as f:
            sql = f.read()
        with conn.transaction():
            conn.execute(sql)
            conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (name,))
        print(f"migrate: applied {name}")


def main():
    with connect() as conn:
        migrate(conn)
    print("migrate: up to date")


if __name__ == "__main__":
    main()
