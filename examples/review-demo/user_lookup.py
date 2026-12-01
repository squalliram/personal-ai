import logging
import os
import sqlite3
import sys

API_KEY = "a8f3k2j9x7q1m5n4b6v0c8z2l7p3o9i1"  # demo value, not a real key

log = logging.getLogger(__name__)


def find_user(conn: sqlite3.Connection, name: str):
    log.info("lookup with key %s for %s", API_KEY, name)
    cur = conn.execute(f"SELECT id, name FROM users WHERE name = '{name}'")
    return cur.fetchone()
