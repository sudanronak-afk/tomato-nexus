"""Small synchronous database helper for assertions."""
import os

import psycopg
from psycopg.rows import dict_row

URL = os.environ["DATABASE_URL"].replace("+asyncpg", "")


def run(sql: str, *args) -> None:
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(sql, args or None)


def query(sql: str, *args) -> list[dict]:
    with psycopg.connect(URL, row_factory=dict_row) as c:
        return c.execute(sql, args or None).fetchall()
