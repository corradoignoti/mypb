import os
import sys

import psycopg


def connect():
    url = os.environ.get("DATABASE_URL")
    if not url:
        sys.exit("DATABASE_URL is not set (e.g. postgresql://mypb:secret@127.0.0.1:5432/mypb)")
    # autocommit: each `with conn.transaction()` block is a real transaction
    # of its own, and statements outside one are not left in an implicit,
    # long-running transaction.
    return psycopg.connect(url, autocommit=True)
