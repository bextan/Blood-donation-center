"""Testing the tests: plants faults, one at a time, in a copy of the project.

    python tests/planted_faults.py      about 3 minutes
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
C, P = "crossmatch/clinical/", "crossmatch/public/appointments.py"
FAULTS = [
    ("guard: path trigger removed", C + "common.py", "WHEN (OLD.status, NEW.status) NOT IN", "WHEN 0 AND (OLD.status, NEW.status) NOT IN"),
    ("guard: three tests are enough", C + "common.py", "AND confirmed_by IS NOT NULL AND confirmed_by<>entered_by) < 4", "AND confirmed_by IS NOT NULL AND confirmed_by<>entered_by) < 3"),
    ("guard: unconfirmed is enough", C + "common.py", "      AND confirmed_by IS NOT NULL AND confirmed_by<>entered_by) < 4", "      ) < 4"),
    ("guard: positive ignored", C + "common.py", "OR EXISTS(SELECT 1 FROM result WHERE donation_id=NEW.donation_id AND outcome='POSITIVE')", ""),
    ("guard: untyped units allowed", C + "common.py", "  NEW.blood_group IS NULL\n  OR (SELECT", "  (SELECT"),
    ("guard: expiry ignored", C + "common.py", "AND NEW.expires_on < date('now')", "AND 0"),
    ("guard: group may change", C + "common.py", "WHEN OLD.blood_group IS NOT NULL AND", "WHEN 0 AND"),
    ("guard: units may be deleted", C + "common.py", "BEFORE DELETE ON unit\n", "BEFORE DELETE ON unit WHEN 0\n"),
    ("guard: units may be replaced", C + "common.py", " OR EXISTS(SELECT 1 FROM unit WHERE id=NEW.id)", ""),
    ("guard: typed units may be inserted", C + "common.py", " OR NEW.blood_group IS NOT NULL OR", " OR"),
    ("guard: results may be replaced", C + "common.py", " OR EXISTS(SELECT 1 FROM result WHERE donation_id=NEW.donation_id AND test=NEW.test)", ""),
    ("guard: results may be rewritten", C + "common.py", "BEFORE UPDATE OF donation_id, test, outcome, entered_by ON result\n", "BEFORE UPDATE OF donation_id, test, outcome, entered_by ON result WHEN 0\n"),
    ("guard: own confirmation", C + "common.py", " OR NEW.confirmed_by IS OLD.entered_by", ""),
    ("guard: positive may be deleted", C + "common.py", " OR OLD.outcome='POSITIVE'\n", "\n"),
    ("guard: origin may change", C + "common.py", "BEFORE UPDATE OF donation_id, product, expires_on ON unit\n", "BEFORE UPDATE OF donation_id, product, expires_on ON unit WHEN 0\n"),
    ("move is not conditional", C + "common.py", "WHERE id=? AND status=?\", (new, unit_id, old)", "WHERE id=? AND ?<>''\", (new, unit_id, old)"),
    ("guard not installed", "crossmatch/launcher.py", ", common.GUARD)", ")"),
    ("guard message lost", "crossmatch/web.py", "except sqlite3.IntegrityError as exc:", "except ZeroDivisionError as exc:"),
    ("same person may confirm", C + "laboratory.py", "if any(r[\"entered_by\"] == staff for r in rows):", "if False:"),
    ("group typed once", C + "laboratory.py", "if any(r[\"blood_group\"] != group for r in rows):", "if False:"),
    ("earlier group ignored", C + "laboratory.py", "if earlier and earlier[0] != group:", "if False:"),
    ("donor not deferred", C + "laboratory.py", "    con.execute(\"INSERT OR IGNORE INTO deferral VALUES(?,?,?)\", (donor, donation, staff))\n", ""),
    ("look-back forgets reserved units", C + "laboratory.py", "for status in (QUARANTINE, AVAILABLE, RESERVED):", "for status in (QUARANTINE, AVAILABLE):"),
    ("look-back only this donation", C + "laboratory.py", "\"SELECT id FROM donation WHERE donor_id=?\", (donor,)", "\"SELECT id FROM donation WHERE id=?\", (donation,)"),
    ("look-back hits everybody", C + "laboratory.py", "\"SELECT id FROM donation WHERE donor_id=?\", (donor,)", "\"SELECT id FROM donation WHERE ?>0\", (donor,)"),
    ("no recall recorded", C + "laboratory.py", "            common.move(con, unit[\"id\"], ISSUED, RECALLED, staff)\n", ""),
    ("diagnosis shown", C + "donation.py", "\"please talk to our doctor\"", "\"positive test\""),
    ("deferred donor accepted", C + "donation.py", "if con.execute(\"SELECT 1 FROM deferral WHERE donor_id=?\", (donor_id,)).fetchone():", "if False:"),
    ("interval one day short", C + "donation.py", "INTERVAL_DAYS = 18, 70, 56", "INTERVAL_DAYS = 18, 70, 55"),
    ("minimum age 17", C + "donation.py", "= 18, 70, 56", "= 17, 70, 56"),
    ("birthday ignored", C + "donation.py", " - ((day.month, day.day) < (born.month, born.day))", ""),
    ("incompatible red cells", "crossmatch/vocabulary.py", "antigens(donor) <= antigens(recipient) and", ""),
    ("RhD ignored", "crossmatch/vocabulary.py", " and not (donor[-1] == \"+\" and recipient[-1] == \"-\")", ""),
    ("plasma like red cells", "crossmatch/vocabulary.py", "return antigens(recipient) <= antigens(donor)", "return antigens(donor) <= antigens(recipient)"),
    ("last expired first", C + "orders.py", "\"ORDER BY expires_on LIMIT ?\"", "\"ORDER BY expires_on DESC LIMIT ?\""),
    ("O- reserve not checked in plan", C + "orders.py", "limit = min(limit, max(0, o_negative_stock(con, today) - O_NEG_RESERVE))", "pass"),
    ("O- patients blocked by the reserve", C + "orders.py", "and order[\"blood_group\"] != \"O-\"", ""),
    ("order overfilled", C + "orders.py", "for unit in plan(con, order, order[\"wanted\"] - have):", "for unit in plan(con, order, order[\"wanted\"]):"),
    ("cancelled orders are filled", C + "orders.py", "if order[\"state\"] != \"OPEN\" or have", "if have"),
    ("only the first batch", C + "orders.py", "for start in range(0, len(waiting), batch):", "for start in range(0, min(len(waiting), batch), batch):"),
    ("urgency ignored", C + "orders.py", "WHERE reserved<wanted ORDER BY urgency DESC, id", "WHERE reserved<wanted ORDER BY id"),
    ("emergency has to wait", C + "orders.py", "if URGENCIES[urgency] == EMERGENCY else 0", "if False else 0"),
    ("foreign orders visible", C + "orders.py", "WHERE id=? AND hospital=?\"", "WHERE id=? AND ?<>''\""),
    ("cancelled order keeps units", C + "orders.py", "            common.move(con, unit, RESERVED, AVAILABLE, order[\"hospital\"])\n", "            pass\n"),
    ("incomplete dispatch", C + "orders.py", "if not order or len(units) < order[\"wanted\"]:", "if not order:"),
    ("expired units counted", C + "stock.py", "WHERE status=? AND expires_on>=? GROUP", "WHERE status=? AND expires_on>=?-9999 GROUP"),
    ("expiry one day early", C + "stock.py", "AND expires_on<? LIMIT ?", "AND expires_on<=? LIMIT ?"),
    ("cache never expires", C + "stock.py", "self.until = time.monotonic() + self.seconds", "self.until = float('inf')"),
    ("cache without lock", C + "stock.py", "        with self.lock:             # one thread computes, the others wait for its result\n            if", "        if True:\n            time.sleep(0.001)\n            if"),
    ("overbooking", P, "WHERE id=? AND booked<capacity\", (slot,)", "WHERE id=?\", (slot,)"),
    ("cancelling frees nothing", P, "        con.execute(\"UPDATE slot SET booked=booked-1 WHERE id=?\", (row[\"slot_id\"],))\n", ""),
    ("token not checked", P, " or not hmac.compare_digest(given, row[\"token_hash\"])", ""),
    ("token stored in clear", P, "(code, digest(token), slot,", "(code, token, slot,"),
    ("gateway passes on every header", "crossmatch/gateway.py", "            if self.headers.get(identity):\n                headers[identity] = self.headers[identity]", "            headers.update({h: self.headers[h] for h in IDENTITY.values() if self.headers.get(h)})"),
    ("staff name not required", "crossmatch/web.py", "        if not name:", "        if False:"),
    ("no rollback", "crossmatch/db.py", "con.execute(\"ROLLBACK\")", "con.execute(\"COMMIT\")"),
    ("service imports a service", C + "stock.py", "from . import common\n", "from . import common, orders\n"),
    ("service uses the network", C + "orders.py", "import sys\n", "import http.client\nimport sys\n"),
    ("foreign table written", C + "stock.py", "def throw_away(con, unit_id: int, status: str, reason: str, staff: str) -> None:\n", "def throw_away(con, unit_id: int, status: str, reason: str, staff: str) -> None:\n    con.execute(\"DELETE FROM allocation WHERE 0\")\n"),
    ("donor data in orders", C + "orders.py", "\"SELECT * FROM orders WHERE id=? AND hospital=?\"", "\"SELECT *, (SELECT name FROM donor) FROM orders WHERE id=? AND hospital=?\""),
]


def detected(name: str, rel: str, old: str, new: str) -> bool:
    work = Path(tempfile.mkdtemp(prefix="fault-")) / "m"
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns("__pycache__", "*.pdf", "img"))
    file = work / rel
    source = file.read_text("utf-8")
    assert old in source, f"cannot plant: {name}"
    file.write_text(source.replace(old, new, 1), "utf-8", newline="\n")
    run = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-f"], cwd=work,
                         capture_output=True, text=True, timeout=180)
    first = next((l for l in run.stderr.splitlines() if l.startswith(("FAIL:", "ERROR:"))), "")
    shutil.rmtree(work.parent, ignore_errors=True)
    print("detected" if run.returncode else "MISSED  ", name, "|", first.split("(")[0], flush=True)
    return run.returncode != 0


if __name__ == "__main__":
    found = sum(detected(*f) for f in FAULTS)
    print(f"{found} of {len(FAULTS)} planted faults detected")
    sys.exit(found != len(FAULTS))
