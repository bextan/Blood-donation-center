"""Laboratory service: test results, release from quarantine, look-back and recall."""
import sys

from .. import db
from ..vocabulary import GROUPS, TESTS
from ..web import Problem, Service
from . import common
from .common import AVAILABLE, DB, DISCARDED, ISSUED, QUARANTINE, RECALLED, RESERVED

SCHEMA = """
CREATE TABLE IF NOT EXISTS result(
  donation_id INTEGER NOT NULL REFERENCES donation(id), test TEXT NOT NULL, outcome TEXT NOT NULL,
  blood_group TEXT NOT NULL, entered_by TEXT NOT NULL, confirmed_by TEXT, PRIMARY KEY(donation_id, test));
CREATE TABLE IF NOT EXISTS deferral(
  donor_id INTEGER PRIMARY KEY REFERENCES donor(id), donation_id INTEGER NOT NULL REFERENCES donation(id),
  decided_by TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recall(
  unit_id INTEGER PRIMARY KEY REFERENCES unit(id), because_of INTEGER NOT NULL REFERENCES donation(id),
  at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
"""
service = Service("laboratory")


@service.route("POST", "/donations/<donation>/results")
def enter(req):
    """First person: all four outcomes and the blood group."""
    staff, donation = req.staff, int(req.params["donation"])
    group = req.choice("blood_group", GROUPS)
    outcomes = {t: req.choice(t, ("NEGATIVE", "POSITIVE")) for t in TESTS}
    with db.transaction(DB) as con:
        if not con.execute("SELECT 1 FROM donation WHERE id=?", (donation,)).fetchone():
            raise Problem(404, "no such donation")
        if con.execute("SELECT 1 FROM result WHERE donation_id=? AND confirmed_by IS NOT NULL", (donation,)).fetchone():
            raise Problem(409, "these results are already confirmed")
        if con.execute("SELECT 1 FROM result WHERE donation_id=? AND outcome='POSITIVE'", (donation,)).fetchone():
            raise Problem(409, "a positive result cannot be corrected here, please call the doctor")
        con.execute("DELETE FROM result WHERE donation_id=?", (donation,))
        con.executemany("INSERT INTO result(donation_id, test, outcome, blood_group, entered_by) VALUES(?,?,?,?,?)",
                        [(donation, t, o, group, staff) for t, o in outcomes.items()])
    return {"donation": donation, "state": "waiting for a second person"}


@service.route("POST", "/donations/<donation>/confirm")
def confirm(req):
    """Second person: types the blood group again, independently. Then everything happens at once."""
    staff, donation = req.staff, int(req.params["donation"])
    group = req.choice("blood_group", GROUPS)
    with db.transaction(DB) as con:
        rows = con.execute("SELECT * FROM result WHERE donation_id=? AND confirmed_by IS NULL", (donation,)).fetchall()
        check_confirmation(con, donation, rows, group, staff)
        con.execute("UPDATE result SET confirmed_by=? WHERE donation_id=?", (staff, donation))
        if all(r["outcome"] == "NEGATIVE" for r in rows):
            common.set_group(con, donation, group)
            released = change_units(con, donation, QUARANTINE, AVAILABLE, staff)
            return {"donation": donation, "released": released}
        return {"donation": donation, "released": 0, **react_to_positive(con, donation, staff)}


def check_confirmation(con, donation: int, rows, group: str, staff: str) -> None:
    if not rows:
        raise Problem(409, "there is nothing to confirm")
    if any(r["entered_by"] == staff for r in rows):
        raise Problem(409, "a second person has to confirm")
    if any(r["blood_group"] != group for r in rows):
        raise Problem(409, "the two blood groups differ, please type again")
    earlier = con.execute("""SELECT u.blood_group FROM unit u JOIN donation d ON d.id=u.donation_id
        WHERE u.blood_group IS NOT NULL AND d.donor_id=(SELECT donor_id FROM donation WHERE id=?) LIMIT 1""",
                          (donation,)).fetchone()
    if earlier and earlier[0] != group:
        raise Problem(409, "the blood group differs from earlier donations, the sample may be mixed up")


def react_to_positive(con, donation: int, staff: str) -> dict:
    """Defer the donor and find everything the same person ever gave, wherever it is now."""
    donor = con.execute("SELECT donor_id FROM donation WHERE id=?", (donation,)).fetchone()[0]
    con.execute("INSERT OR IGNORE INTO deferral VALUES(?,?,?)", (donor, donation, staff))
    discarded = recalled = 0
    for row in con.execute("SELECT id FROM donation WHERE donor_id=?", (donor,)).fetchall():
        for status in (QUARANTINE, AVAILABLE, RESERVED):
            discarded += change_units(con, row["id"], status, DISCARDED, staff)
        for unit in con.execute("SELECT id FROM unit WHERE donation_id=? AND status=?", (row["id"], ISSUED)).fetchall():
            common.move(con, unit["id"], ISSUED, RECALLED, staff)
            con.execute("INSERT INTO recall(unit_id, because_of) VALUES(?,?)", (unit["id"], donation))
            recalled += 1
    return {"discarded": discarded, "recalled": recalled}


def change_units(con, donation: int, old: str, new: str, staff: str) -> int:
    units = con.execute("SELECT id FROM unit WHERE donation_id=? AND status=?", (donation, old)).fetchall()
    return sum(common.move(con, u["id"], old, new, staff) for u in units)


@service.route("GET", "/donations")
def worklist(req):
    """What the laboratory still has to do: no results yet, or not confirmed yet."""
    req.staff
    return {"donations": db.query(DB, """
        SELECT d.id AS donation, d.collected_on, max(r.entered_by) AS entered_by, count(r.test) AS results
        FROM donation d LEFT JOIN result r ON r.donation_id=d.id
        GROUP BY d.id HAVING count(r.confirmed_by)=0 ORDER BY d.id LIMIT 50""")}


if __name__ == "__main__":
    service.main(int(sys.argv[1]))
