"""Donation service: who may donate, and what was collected."""
import sys
from datetime import date, timedelta

from .. import db
from ..vocabulary import SHELF_LIFE
from ..web import Problem, Service
from . import common
from .common import DB

SCHEMA = """
CREATE TABLE IF NOT EXISTS donor(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, born TEXT NOT NULL, contact TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS donation(
  id INTEGER PRIMARY KEY AUTOINCREMENT, donor_id INTEGER NOT NULL REFERENCES donor(id), collected_on TEXT NOT NULL,
  collected_by TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS donation_donor ON donation(donor_id, collected_on);
"""
MIN_AGE, MAX_AGE, INTERVAL_DAYS = 18, 70, 56
service = Service("donation")


def age_on(born: date, day: date) -> int:
    return day.year - born.year - ((day.month, day.day) < (born.month, born.day))


def obstacle(con, donor_id: int, today: date) -> str | None:
    """The reason why this person may not donate today, or None."""
    donor = con.execute("SELECT born FROM donor WHERE id=?", (donor_id,)).fetchone()
    if donor is None:
        raise Problem(404, "no such donor")
    if con.execute("SELECT 1 FROM deferral WHERE donor_id=?", (donor_id,)).fetchone():
        return "please talk to our doctor"                 # never a diagnosis on a screen
    if not MIN_AGE <= age_on(date.fromisoformat(donor["born"]), today) <= MAX_AGE:
        return f"donors are between {MIN_AGE} and {MAX_AGE} years old"
    last = con.execute("SELECT max(collected_on) FROM donation WHERE donor_id=?", (donor_id,)).fetchone()[0]
    if last and (today - date.fromisoformat(last)).days < INTERVAL_DAYS:
        return f"the next donation is possible on {date.fromisoformat(last) + timedelta(days=INTERVAL_DAYS)}"
    return None


@service.route("POST", "/donors")
def register(req):
    req.staff
    born = date.fromisoformat(req.text("born", 10))
    with db.transaction(DB) as con:
        donor = con.execute("INSERT INTO donor(name, born, contact) VALUES(?,?,?)",
                            (req.text("name", 100), born.isoformat(), req.text("contact", 120))).lastrowid
    return {"donor": donor}


@service.route("GET", "/donors/<donor>")
def eligibility(req):
    req.staff
    with db.connection(DB) as con:
        reason = obstacle(con, int(req.params["donor"]), date.today())
    return {"may_donate": reason is None, "reason": reason}


@service.route("POST", "/donations")
def collect(req):
    """One donation becomes three units, all of them in quarantine."""
    staff, donor, today = req.staff, req.number("donor"), date.today()
    with db.transaction(DB) as con:
        if reason := obstacle(con, donor, today):
            raise Problem(409, reason)
        donation = con.execute("INSERT INTO donation(donor_id, collected_on, collected_by) VALUES(?,?,?)",
                               (donor, today.isoformat(), staff)).lastrowid
        units = [common.add_unit(con, donation, product, (today + timedelta(days=days)).isoformat(), staff)
                 for product, days in SHELF_LIFE.items()]
    return {"donation": donation, "units": units}


if __name__ == "__main__":
    service.main(int(sys.argv[1]))
