"""Appointments service (public): free places and bookings. Knows nothing about blood."""
import hashlib
import hmac
import secrets
import sys
from datetime import date

from .. import db
from ..web import Problem, Service

DB = "public"
SCHEMA = """
CREATE TABLE IF NOT EXISTS slot(
  id INTEGER PRIMARY KEY, day TEXT NOT NULL, time TEXT NOT NULL, capacity INTEGER NOT NULL,
  booked INTEGER NOT NULL DEFAULT 0, UNIQUE(day, time), CHECK(booked BETWEEN 0 AND capacity));
CREATE TABLE IF NOT EXISTS booking(
  code TEXT PRIMARY KEY, token_hash TEXT NOT NULL, slot_id INTEGER NOT NULL REFERENCES slot(id),
  name TEXT NOT NULL, contact TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'BOOKED');
"""
service = Service("appointments")


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@service.route("POST", "/slots")
def open_slot(req):
    req.staff
    day, capacity = date.fromisoformat(req.text("day", 10)), req.number("capacity")
    with db.transaction(DB) as con:
        slot = con.execute("INSERT OR IGNORE INTO slot(day, time, capacity) VALUES(?,?,?)",
                           (day.isoformat(), req.text("time", 5), max(capacity, 0))).lastrowid
    return {"slot": slot}


@service.route("GET", "/slots")
def free_slots(req):
    return {"slots": db.query(DB, "SELECT id, day, time, capacity-booked AS free FROM slot WHERE booked<capacity "
                                  "AND day>=? ORDER BY day, time LIMIT 40", (date.today().isoformat(),))}


@service.route("POST", "/bookings")
def book(req):
    code, token = "B-" + secrets.token_hex(4).upper(), secrets.token_urlsafe(16)
    with db.transaction(DB) as con:
        slot = req.number("slot")
        if con.execute("UPDATE slot SET booked=booked+1 WHERE id=? AND booked<capacity", (slot,)).rowcount != 1:
            raise Problem(409, "this time is no longer free")
        con.execute("INSERT INTO booking(code, token_hash, slot_id, name, contact) VALUES(?,?,?,?,?)",
                    (code, digest(token), slot, req.text("name", 100), req.text("contact", 120)))
    return {"code": code, "token": token}


@service.route("POST", "/bookings/<code>/cancel")
def cancel(req):
    with db.transaction(DB) as con:
        row = con.execute("SELECT * FROM booking WHERE code=?", (req.params["code"],)).fetchone()
        given = digest(req.headers.get("X-Token") or "")
        if row is None or not hmac.compare_digest(given, row["token_hash"]):
            raise Problem(404, "no booking with this code and token")
        if row["state"] != "BOOKED":
            raise Problem(409, "this booking cannot be cancelled any more")
        con.execute("UPDATE booking SET state='CANCELLED' WHERE code=?", (row["code"],))
        con.execute("UPDATE slot SET booked=booked-1 WHERE id=?", (row["slot_id"],))
    return {"code": row["code"], "state": "CANCELLED"}


@service.route("POST", "/arrivals")
def arrive(req):
    """Reception marks the person as arrived. If this fails, nothing medical is affected (ADR-3)."""
    req.staff
    code = req.text("code", 20)
    with db.transaction(DB) as con:
        if con.execute("UPDATE booking SET state='ARRIVED' WHERE code=? AND state='BOOKED'", (code,)).rowcount != 1:
            raise Problem(409, "no open booking with this code")
        row = con.execute("SELECT name, contact FROM booking WHERE code=?", (code,)).fetchone()
    return {"code": code, "name": row["name"], "contact": row["contact"]}


if __name__ == "__main__":
    db.create(DB, SCHEMA)
    service.main(int(sys.argv[1]))
