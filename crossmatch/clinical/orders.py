"""Orders service: what hospitals need, which units they get, and the dispatch."""
import sys
import threading
import time
from datetime import date

from .. import db
from ..vocabulary import EMERGENCY, GROUPS, PRODUCTS, URGENCIES, compatible
from ..web import Problem, Service
from . import common
from .common import AVAILABLE, DB, ISSUED, RESERVED

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders(
  id INTEGER PRIMARY KEY AUTOINCREMENT, hospital TEXT NOT NULL, product TEXT NOT NULL, blood_group TEXT NOT NULL,
  wanted INTEGER NOT NULL, urgency INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'OPEN');
CREATE INDEX IF NOT EXISTS orders_open ON orders(state, urgency, id);
CREATE TABLE IF NOT EXISTS allocation(
  order_id INTEGER NOT NULL REFERENCES orders(id), unit_id INTEGER NOT NULL REFERENCES unit(id),
  PRIMARY KEY(order_id, unit_id));
CREATE INDEX IF NOT EXISTS allocation_unit ON allocation(unit_id);
"""
MAX_UNITS = 50
O_NEG_RESERVE = 20      # so many O- red cells are kept back for emergencies
BATCH, PAUSE_S = 20, 0.005
service = Service("orders")


def filled(con, order_id: int) -> list[int]:
    """Counted, never stored: a unit that was discarded or recalled falls out by itself."""
    return [r[0] for r in con.execute("SELECT u.id FROM allocation a JOIN unit u ON u.id=a.unit_id "
                                      "WHERE a.order_id=? AND u.status IN (?,?)", (order_id, RESERVED, ISSUED))]


def plan(con, order, missing: int) -> list[int]:
    """Choose units: identical group first, then compatible ones; first expired, first out."""
    units: list[int] = []
    today = date.today().isoformat()
    for group in compatible(order["product"], order["blood_group"]):
        limit = missing - len(units)
        if limit <= 0:
            break
        if protected(order, group):
            limit = min(limit, max(0, o_negative_stock(con, today) - O_NEG_RESERVE))
        units += [r[0] for r in con.execute(
            "SELECT id FROM unit WHERE product=? AND status=? AND blood_group=? AND expires_on>=? "
            "ORDER BY expires_on LIMIT ?", (order["product"], AVAILABLE, group, today, limit))]
    return units


def protected(order, group: str) -> bool:
    """O- red cells suit everybody, which is why everybody would take them."""
    return (group == "O-" and order["product"] == "red cells" and order["blood_group"] != "O-"
            and order["urgency"] < URGENCIES.index(EMERGENCY))


def o_negative_stock(con, today: str) -> int:
    return con.execute("SELECT count(*) FROM unit WHERE product='red cells' AND status=? AND blood_group='O-' "
                       "AND expires_on>=?", (AVAILABLE, today)).fetchone()[0]


def fill(con, order_id: int, person: str) -> int:
    """Search and reserve under the same lock (ADR-5). Returns how many units the order has now."""
    order = con.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    have = len(filled(con, order_id))
    if order["state"] != "OPEN" or have >= order["wanted"]:
        return have
    for unit in plan(con, order, order["wanted"] - have):
        if common.move(con, unit, AVAILABLE, RESERVED, person):
            con.execute("INSERT INTO allocation VALUES(?,?)", (order_id, unit))
            have += 1
    return have


@service.route("POST", "/orders")
def place(req):
    """An emergency is served at once. Everything else queues, so that urgency decides and not luck."""
    hospital, wanted = req.hospital, req.number("units")
    if not 1 <= wanted <= MAX_UNITS:
        raise Problem(400, f"units must be between 1 and {MAX_UNITS}")
    urgency = URGENCIES.index(req.choice("urgency", URGENCIES))
    values = (hospital, req.choice("product", PRODUCTS), req.choice("blood_group", GROUPS), wanted, urgency)
    with db.transaction(DB) as con:
        order = con.execute("INSERT INTO orders(hospital, product, blood_group, wanted, urgency) VALUES(?,?,?,?,?)",
                            values).lastrowid
        reserved = fill(con, order, hospital) if URGENCIES[urgency] == EMERGENCY else 0
    return {"order": order, "wanted": wanted, "reserved": reserved}


def own_order(con, req):
    row = con.execute("SELECT * FROM orders WHERE id=? AND hospital=?",
                      (int(req.params["order"]), req.hospital)).fetchone()
    if row is None:
        raise Problem(404, "no such order")
    return row


@service.route("GET", "/orders/<order>")
def show(req):
    with db.connection(DB) as con:
        order = own_order(con, req)
        units = [dict(r) for r in con.execute("SELECT u.id, u.blood_group, u.expires_on, u.status FROM allocation a "
                                              "JOIN unit u ON u.id=a.unit_id WHERE a.order_id=?", (order["id"],))]
    live = [u for u in units if u["status"] in (RESERVED, ISSUED)]
    return {"order": order["id"], "state": order["state"], "wanted": order["wanted"], "reserved": len(live),
            "units": live, "recalled": [u["id"] for u in units if u["status"] == "RECALLED"]}


@service.route("POST", "/orders/<order>/cancel")
def cancel(req):
    with db.transaction(DB) as con:
        order = own_order(con, req)
        if order["state"] != "OPEN":
            raise Problem(409, "this order is closed")
        for unit in filled(con, order["id"]):
            common.move(con, unit, RESERVED, AVAILABLE, order["hospital"])
        con.execute("DELETE FROM allocation WHERE order_id=?", (order["id"],))
        con.execute("UPDATE orders SET state='CANCELLED' WHERE id=?", (order["id"],))
    return {"order": order["id"], "state": "CANCELLED"}


@service.route("POST", "/orders/<order>/dispatch")
def dispatch(req):
    """Staff hand the units to the courier. Every unit passes the guard one last time."""
    staff, order_id = req.staff, int(req.params["order"])
    with db.transaction(DB) as con:
        order = con.execute("SELECT * FROM orders WHERE id=? AND state='OPEN'", (order_id,)).fetchone()
        units = filled(con, order_id) if order else []
        if not order or len(units) < order["wanted"]:
            raise Problem(409, "this order is not complete")
        for unit in units:
            common.move(con, unit, RESERVED, ISSUED, staff)
        con.execute("UPDATE orders SET state='DISPATCHED' WHERE id=?", (order_id,))
    return {"order": order_id, "state": "DISPATCHED", "units": units}


@service.route("GET", "/orders")
def open_orders(req):
    req.staff
    return {"orders": db.query(DB, """
        SELECT o.id, o.hospital, o.product, o.blood_group, o.wanted, o.urgency,
          (SELECT count(*) FROM allocation a JOIN unit u ON u.id=a.unit_id
           WHERE a.order_id=o.id AND u.status IN ('RESERVED','ISSUED')) AS reserved
        FROM orders o WHERE o.state='OPEN' ORDER BY o.urgency DESC, o.id LIMIT 50""")}


def fill_waiting(batch: int = BATCH, pause: float = PAUSE_S) -> int:
    """Serve incomplete orders, the most urgent first. A batch shares one commit, the expensive part."""
    waiting = db.query(DB, """SELECT id FROM (SELECT o.id, o.wanted, o.urgency,
        (SELECT count(*) FROM allocation a JOIN unit u ON u.id=a.unit_id
         WHERE a.order_id=o.id AND u.status IN ('RESERVED','ISSUED')) AS reserved
        FROM orders o WHERE o.state='OPEN') WHERE reserved<wanted ORDER BY urgency DESC, id""")
    for start in range(0, len(waiting), batch):
        with db.transaction(DB) as con:
            for row in waiting[start:start + batch]:
                fill(con, row["id"], "orders")
        time.sleep(pause)             # let the other services write
    return len(waiting)


def loop() -> None:
    while True:
        try:
            fill_waiting()
        except Exception as exc:
            print("orders:", type(exc).__name__, exc, file=sys.stderr, flush=True)
        time.sleep(0.2)


if __name__ == "__main__":
    threading.Thread(target=loop, daemon=True).start()
    service.main(int(sys.argv[1]))
