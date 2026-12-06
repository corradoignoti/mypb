"""Monthly partitions of prezzi_storico."""
from datetime import date

from psycopg import sql


def month_start(d):
    return date(d.year, d.month, 1)


def add_months(d, n):
    m = d.year * 12 + (d.month - 1) + n
    return date(m // 12, m % 12 + 1, 1)


def partition_name(d):
    return f"prezzi_storico_{d.year:04d}_{d.month:02d}"


def ensure_partition(conn, d):
    """Create the partition holding day d, if missing."""
    start = month_start(d)
    conn.execute(
        sql.SQL(
            "CREATE TABLE IF NOT EXISTS {} PARTITION OF prezzi_storico "
            "FOR VALUES FROM ({}) TO ({})"
        ).format(
            sql.Identifier(partition_name(start)),
            sql.Literal(start),
            sql.Literal(add_months(start, 1)),
        )
    )


def list_partitions(conn):
    """Return [(name, month_start)] of the existing partitions, oldest first."""
    rows = conn.execute(
        "SELECT c.relname FROM pg_inherits i "
        "JOIN pg_class c ON c.oid = i.inhrelid "
        "JOIN pg_class p ON p.oid = i.inhparent "
        "WHERE p.relname = 'prezzi_storico' ORDER BY c.relname"
    ).fetchall()
    out = []
    for (name,) in rows:
        y, m = name.rsplit("_", 2)[-2:]
        out.append((name, date(int(y), int(m), 1)))
    return out
