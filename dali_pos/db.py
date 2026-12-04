import os
from contextlib import contextmanager

import psycopg2
import psycopg2.extras

DB = dict(
    dbname=os.environ.get('DALI_DB_NAME', 'dali'),
    user=os.environ.get('DALI_DB_USER', 'postgres'),
    password=os.environ.get('DALI_DB_PASSWORD', 'postgres'),
    host=os.environ.get('DALI_DB_HOST', 'localhost'),
    port=int(os.environ.get('DALI_DB_PORT', '5432')),
)


def get_db():
    return psycopg2.connect(
        options='-c timezone=Asia/Manila',
        cursor_factory=psycopg2.extras.RealDictCursor,
        **DB,
    )


@contextmanager
def cursor(commit=False):
    """Open a connection, give a cursor, and always clean up.
    commit=True saves the changes; any error undoes them."""
    conn = get_db()
    cur = conn.cursor()
    try:
        yield cur
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()
