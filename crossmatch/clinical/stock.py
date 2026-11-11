"""Stock service: what is on the shelves, what expires, what has to be thrown away."""
import os
import sys
import threading
import time
from datetime import date

from .. import db
from ..vocabulary import GROUPS, PRODUCTS
from ..web import Problem, Service
from . import common
from .common import AVAILABLE, DB, DISCARDED, QUARANTINE, RESERVED

SCHEMA = """
CREATE TABLE IF NOT EXISTS discard(
  unit_id INTEGER PRIMARY KEY REFERENCES unit(id), reason TEXT NOT NULL, person TEXT NOT NULL,
  at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
"""
REASONS = ("damaged", "cooling interrupted", "wrong label")
CHUNK, PAUSE_S = 50, 0.02
CACHE_S = float(os.environ.get("CROSSMATCH_CACHE_S", "1"))   # a second does not matter to a person looking (ADR-6)
service = Service("stock")


class Cache:
    """Keeps one answer for a moment. Only for looking: allocation never uses it."""

    def __init__(self, compute, seconds: float):
        self.compute, self.seconds = compute, seconds
        self.lock, self.value, self.until = threading.Lock(), None, 0.0

    def get(self):
        with self.lock:             # one thread computes, the others wait for its result
            if time.monotonic() >= self.until:
                self.value = self.compute()
                self.until = time.monotonic() + self.seconds
            return self.value


def count_levels() -> dict:
    rows = db.query(DB, "SELECT product, blood_group, count(*) AS n, min(expires_on) AS first FROM unit "
                        "WHERE status=? AND expires_on>=? GROUP BY product, blood_group",
                    (AVAILABLE, date.today().isoformat()))
    found = {(r["product"], r["blood_group"]): r for r in rows}
    return {p: {g: {"units": found[p, g]["n"], "next_expiry": found[p, g]["first"]} if (p, g) in found
                else {"units": 0, "next_expiry": None} for g in GROUPS} for p in PRODUCTS}


levels = Cache(count_levels, CACHE_S)


@service.route("GET", "/levels")
def show_levels(req):
    return {"levels": levels.get()}


def expire_chunk(today: str, staff: str, size: int) -> int:
    with db.transaction(DB) as con:
        rows = con.execute("SELECT id, status FROM unit WHERE status IN (?,?,?) AND expires_on<? LIMIT ?",
                           (QUARANTINE, AVAILABLE, RESERVED, today, size)).fetchall()
        for row in rows:
            throw_away(con, row["id"], row["status"], "expired", staff)
    return len(rows)


def throw_away(con, unit_id: int, status: str, reason: str, staff: str) -> None:
    if not common.move(con, unit_id, status, DISCARDED, staff):
        raise Problem(409, "the unit has just changed, please look again")
    con.execute("INSERT INTO discard(unit_id, reason, person) VALUES(?,?,?)", (unit_id, reason, staff))


@service.route("POST", "/expiry")
def expire(req):
    staff, total = req.staff, 0
    while done := expire_chunk(date.today().isoformat(), staff, CHUNK):
        total += done
        time.sleep(PAUSE_S)
    return {"discarded": total}


@service.route("POST", "/units/<unit>/discard")
def discard(req):
    staff, unit, reason = req.staff, int(req.params["unit"]), req.choice("reason", REASONS)
    with db.transaction(DB) as con:
        row = con.execute("SELECT status FROM unit WHERE id=?", (unit,)).fetchone()
        if row is None or row["status"] not in (QUARANTINE, AVAILABLE, RESERVED):
            raise Problem(409, "this unit is not in our store")
        throw_away(con, unit, row["status"], reason, staff)
    return {"unit": unit, "status": DISCARDED}


@service.route("GET", "/units/<unit>/history")
def history(req):
    """From vein to vein: every step of one unit."""
    req.staff
    return {"history": db.query(DB, "SELECT status, person, at FROM unit_log WHERE unit_id=? ORDER BY id",
                                (int(req.params["unit"]),))}


if __name__ == "__main__":
    service.main(int(sys.argv[1]))
