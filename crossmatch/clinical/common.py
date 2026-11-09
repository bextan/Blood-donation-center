"""Common partition of the clinical database: the blood unit and the guard around it.

Two of the ten clinical tables are shared by all services: `unit` and its log. Everything
else belongs to exactly one service. The triggers below are the last line of defence. They
live in the database, so they bind every service, also a faulty one and one that does not
exist yet (ADR-4).
"""
from ..web import Problem

DB = "clinical"
QUARANTINE, AVAILABLE, RESERVED, ISSUED = "QUARANTINE", "AVAILABLE", "RESERVED", "ISSUED"
DISCARDED, RECALLED = "DISCARDED", "RECALLED"
ALLOWED = ((QUARANTINE, AVAILABLE), (QUARANTINE, DISCARDED), (AVAILABLE, RESERVED), (AVAILABLE, DISCARDED),
           (RESERVED, AVAILABLE), (RESERVED, ISSUED), (RESERVED, DISCARDED), (ISSUED, RECALLED))

SCHEMA = """
CREATE TABLE IF NOT EXISTS unit(
  id INTEGER PRIMARY KEY, donation_id INTEGER NOT NULL, product TEXT NOT NULL, blood_group TEXT,
  expires_on TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'QUARANTINE', UNIQUE(donation_id, product));
CREATE INDEX IF NOT EXISTS unit_search ON unit(product, status, blood_group, expires_on);
CREATE INDEX IF NOT EXISTS unit_donation ON unit(donation_id);
CREATE INDEX IF NOT EXISTS unit_expiry ON unit(status, expires_on);
CREATE TABLE IF NOT EXISTS unit_log(
  id INTEGER PRIMARY KEY, unit_id INTEGER NOT NULL REFERENCES unit(id), status TEXT NOT NULL, person TEXT NOT NULL,
  at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
CREATE INDEX IF NOT EXISTS unit_log_unit ON unit_log(unit_id);
"""

GUARD = f"""
CREATE TRIGGER IF NOT EXISTS guard_start BEFORE INSERT ON unit
WHEN NEW.status<>'QUARANTINE' OR NEW.blood_group IS NOT NULL OR EXISTS(SELECT 1 FROM unit WHERE id=NEW.id)
BEGIN SELECT RAISE(ABORT, 'guard: every unit starts new, untyped and in quarantine'); END;

CREATE TRIGGER IF NOT EXISTS guard_path BEFORE UPDATE OF status ON unit
WHEN (OLD.status, NEW.status) NOT IN (VALUES {", ".join(str(pair) for pair in ALLOWED)})
BEGIN SELECT RAISE(ABORT, 'guard: this change of status is not allowed'); END;

CREATE TRIGGER IF NOT EXISTS guard_tests BEFORE UPDATE OF status ON unit
WHEN NEW.status IN ('AVAILABLE','RESERVED','ISSUED') AND (
  NEW.blood_group IS NULL
  OR (SELECT count(DISTINCT test) FROM result WHERE donation_id=NEW.donation_id AND outcome='NEGATIVE'
      AND confirmed_by IS NOT NULL AND confirmed_by<>entered_by) < 4
  OR EXISTS(SELECT 1 FROM result WHERE donation_id=NEW.donation_id AND outcome='POSITIVE'))
BEGIN SELECT RAISE(ABORT, 'guard: not all tests are confirmed negative'); END;

CREATE TRIGGER IF NOT EXISTS guard_expiry BEFORE UPDATE OF status ON unit
WHEN NEW.status IN ('RESERVED','ISSUED') AND NEW.expires_on < date('now')
BEGIN SELECT RAISE(ABORT, 'guard: the unit has expired'); END;

CREATE TRIGGER IF NOT EXISTS guard_group BEFORE UPDATE OF blood_group ON unit
WHEN OLD.blood_group IS NOT NULL AND NEW.blood_group IS NOT OLD.blood_group
BEGIN SELECT RAISE(ABORT, 'guard: a blood group is never changed'); END;

CREATE TRIGGER IF NOT EXISTS guard_identity BEFORE UPDATE OF donation_id, product, expires_on ON unit
BEGIN SELECT RAISE(ABORT, 'guard: origin and expiry of a unit are never changed'); END;

CREATE TRIGGER IF NOT EXISTS guard_delete BEFORE DELETE ON unit
BEGIN SELECT RAISE(ABORT, 'guard: units are never deleted'); END;

CREATE TRIGGER IF NOT EXISTS guard_result_new BEFORE INSERT ON result
WHEN NEW.confirmed_by IS NOT NULL OR EXISTS(SELECT 1 FROM result WHERE donation_id=NEW.donation_id AND test=NEW.test)
BEGIN SELECT RAISE(ABORT, 'guard: results are entered once and confirmed later'); END;

CREATE TRIGGER IF NOT EXISTS guard_result_change BEFORE UPDATE OF donation_id, test, outcome, entered_by ON result
BEGIN SELECT RAISE(ABORT, 'guard: a result is never rewritten'); END;

CREATE TRIGGER IF NOT EXISTS guard_result_confirm BEFORE UPDATE OF confirmed_by ON result
WHEN OLD.confirmed_by IS NOT NULL OR NEW.confirmed_by IS OLD.entered_by
BEGIN SELECT RAISE(ABORT, 'guard: a second person confirms, once'); END;

CREATE TRIGGER IF NOT EXISTS guard_result_delete BEFORE DELETE ON result
WHEN OLD.confirmed_by IS NOT NULL OR OLD.outcome='POSITIVE'
BEGIN SELECT RAISE(ABORT, 'guard: this result cannot be taken back'); END;
"""


def add_unit(con, donation_id: int, product: str, expires_on: str, person: str) -> int:
    unit = con.execute("INSERT INTO unit(donation_id, product, expires_on) VALUES(?,?,?)",
                       (donation_id, product, expires_on)).lastrowid
    log(con, unit, QUARANTINE, person)
    return unit


def move(con, unit_id: int, old: str, new: str, person: str) -> bool:
    """Conditional update. False means: somebody else was faster."""
    if (old, new) not in ALLOWED:
        raise Problem(409, f"a unit cannot go from {old} to {new}")
    if con.execute("UPDATE unit SET status=? WHERE id=? AND status=?", (new, unit_id, old)).rowcount != 1:
        return False
    log(con, unit_id, new, person)
    return True


def set_group(con, donation_id: int, group: str) -> None:
    con.execute("UPDATE unit SET blood_group=? WHERE donation_id=?", (group, donation_id))


def log(con, unit_id: int, status: str, person: str) -> None:
    con.execute("INSERT INTO unit_log(unit_id, status, person) VALUES(?,?,?)", (unit_id, status, person))
