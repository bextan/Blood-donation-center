"""Database access shared by all services: connections and transactions, no tables."""
import os
import sqlite3
from contextlib import contextmanager

MAX_IDLE = 16
_pool: dict[str, list[sqlite3.Connection]] = {}   # list.append and list.pop are atomic


def path(side: str) -> str:
    return os.path.join(os.environ["CROSSMATCH_DATA"], f"{side}.db")


def connect(side: str) -> sqlite3.Connection:
    con = sqlite3.connect(path(side), timeout=10, isolation_level=None, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=FULL")
    con.execute("PRAGMA foreign_keys=ON")
    return con


@contextmanager
def connection(side: str):
    """Borrow a connection from the pool of this process (ADR-7). CROSSMATCH_POOL=0 switches the pool off."""
    pooled = os.environ.get("CROSSMATCH_POOL") != "0"
    idle = _pool.setdefault(path(side), [])
    try:
        con = idle.pop()
    except IndexError:
        con = connect(side)
    try:
        yield con
    finally:
        if pooled and not con.in_transaction and len(idle) < MAX_IDLE:
            idle.append(con)
        else:
            con.close()


def close_pool() -> None:
    while _pool:
        for con in _pool.popitem()[1]:
            con.close()


@contextmanager
def transaction(side: str):
    """All or nothing. IMMEDIATE takes the write lock first, so reads inside stay true."""
    with connection(side) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            yield con
            con.execute("COMMIT")
        except BaseException:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise


def query(side: str, sql: str, args=()) -> list[dict]:
    with connection(side) as con:
        return [dict(row) for row in con.execute(sql, args).fetchall()]


def create(side: str, *schemas: str) -> None:
    con = connect(side)
    for schema in schemas:
        con.executescript(schema)
    con.close()
