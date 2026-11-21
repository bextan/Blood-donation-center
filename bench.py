"""Five experiments on the strengths and limits of the architecture. Writes bench.json.

    python bench.py          all of them, about 3 minutes
    python bench.py e2       only one
"""
import http.client
import json
import os
import platform
import random
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from datetime import date, timedelta
from pathlib import Path

from crossmatch import db
from crossmatch.client import call, wait_for
from crossmatch.clinical import common, orders
from crossmatch.launcher import DONORS, HOSPITALS, STAFF, System, prepare
from crossmatch.vocabulary import GROUPS, PRODUCTS, SHELF_LIFE, TESTS

TODAY = date.today()
random.seed(11)
# NHS Blood and Transplant, share of donors by group (February 2026)
SHARE = {"O+": 36, "O-": 14, "A+": 28, "A-": 8, "B+": 8, "B-": 3, "AB+": 2, "AB-": 1}


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def fresh() -> Path:
    db.close_pool()
    folder = Path(tempfile.mkdtemp(prefix="crossmatch-bench-"))
    prepare(folder)
    return folder


def drop(folder: Path) -> None:
    db.close_pool()
    shutil.rmtree(folder, ignore_errors=True)


def remove_guard() -> None:
    with db.connection("clinical") as con:
        for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall():
            con.execute(f"DROP TRIGGER {name}")


def fill(n: int, product=None, group=None, tested=True) -> list[int]:
    """Units of `n` donations, released unless tested=False."""
    ids = []
    with db.transaction("clinical") as con:
        donor = con.execute("INSERT INTO donor(name, born, contact) VALUES('x','1990-01-01','x')").lastrowid
        for _ in range(n):
            p, g = product or random.choice(PRODUCTS), group or random.choices(list(SHARE), SHARE.values())[0]
            number = con.execute("INSERT INTO donation(donor_id, collected_on, collected_by) VALUES(?,?,'x')",
                                 (donor, day(0))).lastrowid
            unit = common.add_unit(con, number, p, day(random.randrange(1, SHELF_LIFE[p] + 1)), "x")
            if tested:
                con.executemany("INSERT INTO result(donation_id,test,outcome,blood_group,entered_by) "
                                "VALUES(?,?,'NEGATIVE',?,'a')", [(number, t, g) for t in TESTS])
                con.execute("UPDATE result SET confirmed_by='b' WHERE donation_id=?", (number,))
                common.set_group(con, number, g)
                common.move(con, unit, "QUARANTINE", "AVAILABLE", "x")
            ids.append(unit)
    return ids


# -- E1 ------------------------------------------------------------------------------
def e1_race() -> dict:
    """Thirty hospitals want one of five units at the same moment, 20 rounds."""
    def naive(_):
        con = db.connect("clinical")       # look first, write later: the usual mistake
        try:
            row = con.execute("SELECT id FROM unit WHERE status='AVAILABLE' ORDER BY id LIMIT 1").fetchone()
            if row:
                con.execute("UPDATE unit SET status='RESERVED' WHERE id=?", (row[0],))
                return row[0]
        except sqlite3.IntegrityError:
            return None
        finally:
            con.close()

    def real(_):
        with db.transaction("clinical") as con:
            order = con.execute("INSERT INTO orders(hospital,product,blood_group,wanted,urgency) "
                                "VALUES('h','red cells','A+',1,2)").lastrowid
            orders.fill(con, order, "bench")
        rows = db.query("clinical", "SELECT unit_id FROM allocation WHERE order_id=?", (order,))
        return rows[0]["unit_id"] if rows else None

    out = {}
    for name, fn, guard in (("look_then_write", naive, False), ("look_then_write_guard", naive, True),
                            ("conditional_update", real, True)):
        folder = fresh()
        if not guard:
            remove_guard()
        promised = double = 0
        for _ in range(20):
            fill(5, "red cells", "A+")
            got, gate = [], threading.Barrier(30)

            def hospital(i):
                gate.wait()
                got.append(fn(i))
            threads = [threading.Thread(target=hospital, args=(i,)) for i in range(30)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            units = [g for g in got if g]
            promised += len(units)
            double += len(units) - len(set(units))
            with db.transaction("clinical") as con:       # clear the shelf for the next round
                con.execute("UPDATE unit SET status='DISCARDED' WHERE status IN ('AVAILABLE','RESERVED')")
        out[name] = {"units": 100, "promised": promised, "promised_twice": double}
        drop(folder)
    return out


# -- E2 ------------------------------------------------------------------------------
def e2_guard() -> dict:
    """A careless service sends 20,000 random statements. How many unsafe units become usable?"""
    statements = [
        "UPDATE unit SET status=:s WHERE id=:u", "UPDATE unit SET status=:s, blood_group=:g WHERE id=:u",
        "UPDATE unit SET blood_group=:g WHERE id=:u", "UPDATE OR REPLACE unit SET status=:s WHERE id=:u",
        "UPDATE unit SET expires_on=:far WHERE id=:u", "UPDATE unit SET donation_id=:d WHERE id=:u",
        "DELETE FROM unit WHERE id=:u", "DELETE FROM result WHERE donation_id=:d",
        "INSERT OR REPLACE INTO unit(id,donation_id,product,blood_group,expires_on,status) "
        "SELECT id,donation_id,product,:g,:far,:s FROM unit WHERE id=:u",
        "UPDATE result SET outcome='NEGATIVE' WHERE donation_id=:d", "UPDATE result SET confirmed_by='c' WHERE donation_id=:d",
        "INSERT OR REPLACE INTO result VALUES(:d,'HIV','NEGATIVE',:g,'a','b')"]
    states = ["QUARANTINE", "AVAILABLE", "RESERVED", "ISSUED", "DISCARDED", "RECALLED"]
    out = {}
    for name, guard in (("without_guard", False), ("with_guard", True)):
        folder = fresh()
        good, untested, positive, expired = fill(75), fill(75, tested=False), fill(75, tested=False), []
        with db.transaction("clinical") as con:
            for unit in positive:
                number = con.execute("SELECT donation_id FROM unit WHERE id=?", (unit,)).fetchone()[0]
                con.executemany("INSERT INTO result(donation_id,test,outcome,blood_group,entered_by) VALUES(?,?,?,'A+','a')",
                                [(number, t, "POSITIVE" if t == "HIV" else "NEGATIVE") for t in TESTS])
                con.execute("UPDATE result SET confirmed_by='b' WHERE donation_id=?", (number,))
        expired = fill(75, "platelets")
        with db.connection("clinical") as con:
            con.execute("DROP TRIGGER guard_identity")
            con.executemany("UPDATE unit SET expires_on=? WHERE id=?", [(day(-5), u) for u in expired])
            con.executescript(common.GUARD)
        unsafe = set(untested) | set(positive)
        if not guard:
            remove_guard()
        refused, ever = 0, set()
        con = db.connect("clinical")
        everything = good + untested + positive + expired
        for _ in range(20_000):
            args = {"s": random.choice(states), "g": random.choice(GROUPS), "u": random.choice(everything),
                    "d": random.randrange(1, 301), "far": day(300)}
            try:
                con.execute(random.choice(statements), args)
            except sqlite3.IntegrityError:
                refused += 1
            row = con.execute("SELECT status FROM unit WHERE id=?", (args["u"],)).fetchone()
            if row and ((args["u"] in unsafe and row[0] in ("AVAILABLE", "RESERVED", "ISSUED"))
                        or (args["u"] in expired and row[0] in ("RESERVED", "ISSUED"))):
                ever.add(args["u"])
        con.close()
        out[name] = {"statements": 20_000, "refused": refused, "unsafe_units": 225, "became_usable": len(ever)}
        drop(folder)
    return out


# -- E3 ------------------------------------------------------------------------------
CHECKS = {
    "book": lambda: call(DONORS, "GET", "/slots")[0],
    "collect": lambda: call(STAFF, "POST", "/donors", {"name": "x", "born": "1990-01-01", "contact": "x"}, X_Staff="b")[0],
    "test": lambda: call(STAFF, "GET", "/donations", X_Staff="b")[0],
    "see stock": lambda: call(HOSPITALS, "GET", "/levels")[0],
    "order": lambda: call(HOSPITALS, "POST", "/orders", {"product": "plasma", "blood_group": "A+", "units": 1,
                                                        "urgency": "emergency"}, X_Hospital="h")[0],
}


def e3_faults() -> dict:
    folder = Path(tempfile.mkdtemp(prefix="crossmatch-bench-"))
    system, out = System(folder).start_all(), {}
    try:
        for victim in ("appointments", "donation", "laboratory", "orders", "stock-1"):
            system.kill(victim)
            out[victim] = {name: fn() == 200 for name, fn in CHECKS.items()}
            system.start_service(victim)
        for victim in ("stock-1", "stock-2"):
            system.kill(victim)
        out["stock (both)"] = {name: fn() == 200 for name, fn in CHECKS.items()}
        for victim in ("stock-1", "stock-2"):
            system.start_service(victim)
        clinical = [p for p in list(system.processes) if p in ("donation", "laboratory", "orders", "stock-1", "stock-2")]
        for victim in clinical:
            system.kill(victim)
        out["clinical side"] = {name: fn() == 200 for name, fn in CHECKS.items()}
        for victim in clinical:
            system.start_service(victim)
        out["after restart"] = {name: fn() == 200 for name, fn in CHECKS.items()}
        out["kill_during_look_back"] = look_back_kills(system)
    finally:
        system.stop()
        drop(folder)
    return out


def look_back_kills(system: System) -> dict:
    """Kill the laboratory while it reacts to a positive result. Half a look-back must not exist."""
    half = nothing = complete = 0
    duration = 0.0
    for n in range(41):                       # the first round is not disturbed and only measured
        with db.transaction("clinical") as con:
            donor = con.execute("INSERT INTO donor(name, born, contact) VALUES('x','1990-01-01','x')").lastrowid
            numbers = [con.execute("INSERT INTO donation(donor_id, collected_on, collected_by) VALUES(?,?,'x')",
                                   (donor, day(-60 * k))).lastrowid for k in range(400)]
            for number in numbers:
                for p in PRODUCTS:
                    common.add_unit(con, number, p, day(30), "x")
            con.executemany("INSERT INTO result(donation_id,test,outcome,blood_group,entered_by) VALUES(?,?,'POSITIVE','A+','a')",
                            [(numbers[0], t) for t in TESTS])
        thread = threading.Thread(target=lambda: safe(lambda: call(
            STAFF, "POST", f"/donations/{numbers[0]}/confirm", {"blood_group": "A+"}, X_Staff="b")))
        start = time.perf_counter()
        thread.start()
        if n == 0:
            thread.join()
            duration = time.perf_counter() - start
            continue
        time.sleep(random.uniform(0.1, 1.2) * duration)
        system.kill("laboratory")
        thread.join()
        marks = ",".join("?" * len(numbers))
        gone = db.query("clinical", f"SELECT count(*) n FROM unit WHERE status='DISCARDED' AND donation_id IN ({marks})", numbers)[0]["n"]
        deferred = len(db.query("clinical", "SELECT 1 FROM deferral WHERE donor_id=?", (donor,)))
        if (gone, deferred) == (0, 0):
            nothing += 1
        elif (gone, deferred) == (3 * len(numbers), 1):
            complete += 1
        else:
            half += 1
        system.start_service("laboratory")
    return {"kills": 40, "look_back_ms": round(duration * 1e3), "nothing_done": nothing, "completely_done": complete, "half_done": half}


def safe(fn):
    try:
        return fn()
    except Exception:
        return None


# -- E4 ------------------------------------------------------------------------------
def many_orders(n: int) -> list[int]:
    with db.transaction("clinical") as con:
        return [con.execute("INSERT INTO orders(hospital,product,blood_group,wanted,urgency) VALUES('h',?,?,10,1)",
                            (random.choice(PRODUCTS), random.choices(list(SHARE), SHARE.values())[0])).lastrowid
                for _ in range(n)]


def e4_commit() -> dict:
    """Where the time of an order goes, what the guard costs, and what a shared commit brings."""
    out = {}
    for name, guard in (("with_guard", True), ("without_guard", False)):
        runs = [parts_of_an_order(guard) for _ in range(3)]
        out[name] = {k: round(statistics.median(r[k] for r in runs), 2) for k in runs[0]}
    for batch, pause in ((1, 0), (20, 0), (80, 0), (20, 0.005)):
        runs = [orders_against_laboratory(batch, pause) for _ in range(5)]
        out[f"batch_{batch}" + ("_pause" if pause else "")] = {k: round(statistics.median(r[k] for r in runs), 1) for k in runs[0]}
    return out


def parts_of_an_order(guard: bool, n: int = 300) -> dict:
    folder = fresh()
    fill(20_000)
    if not guard:
        remove_guard()
    spent = dict.fromkeys(("search_ms", "write_ms", "commit_ms"), 0.0)
    con = db.connect("clinical")
    for order_id in many_orders(n):
        con.execute("BEGIN IMMEDIATE")
        a = time.perf_counter()
        order = con.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        units = orders.plan(con, order, order["wanted"])
        b = time.perf_counter()
        for unit in units:
            common.move(con, unit, "AVAILABLE", "RESERVED", "bench")
            con.execute("INSERT INTO allocation VALUES(?,?)", (order_id, unit))
        c = time.perf_counter()
        con.execute("COMMIT")
        for key, value in zip(spent, (b - a, c - b, time.perf_counter() - c)):
            spent[key] += value * 1e3 / n
    con.close()
    drop(folder)
    return {**spent, "orders_per_s": 1e3 / sum(spent.values())}


def orders_against_laboratory(batch: int, pause: float) -> dict:
    """240 orders wait. They are filled while the laboratory keeps writing."""
    folder = fresh()
    fill(20_000)
    many_orders(240)
    waits, stop = [], threading.Event()

    def laboratory():
        while not stop.is_set():
            start = time.perf_counter()
            with db.transaction("clinical") as con:
                con.execute("INSERT INTO donor(name, born, contact) VALUES('lab','1990-01-01','x')")
            waits.append(time.perf_counter() - start)
            time.sleep(0.005)
    lab = threading.Thread(target=laboratory)
    lab.start()
    time.sleep(0.1)
    waits.clear()
    start = time.perf_counter()
    orders.fill_waiting(batch, pause)
    took = time.perf_counter() - start
    stop.set()
    lab.join()
    drop(folder)
    return {"orders_per_s": 240 / took, "lab_median_ms": statistics.median(waits) * 1e3, "lab_worst_ms": max(waits) * 1e3}


# -- E5 ------------------------------------------------------------------------------
def e5_levels() -> dict:
    """Hospitals look at the stock all the time: 20,000 units, computed each time or kept for a second."""
    out = {}
    for cache, n in (("0", 1), ("0", 2), ("0", 4), ("1", 1), ("1", 2), ("1", 4)):
        folder = fresh()
        fill(20_000)
        os.environ["CROSSMATCH_CACHE_S"] = cache
        system, ports = System(folder), [7111 + i for i in range(n)]
        try:
            for i, port in enumerate(ports):
                system.start(f"s{i}", "clinical.stock", port)
            rates = [run_clients(ports) for _ in range(3)]
            out[f"{'cached' if cache == '1' else 'computed'} {n}"] = round(statistics.median(rates))
        finally:
            system.stop()
            drop(folder)
    return out


def run_clients(ports) -> float:
    """Load generators as separate processes, otherwise the generator is the bottleneck."""
    procs = [subprocess.Popen([sys.executable, __file__, "--load", json.dumps(ports)], stdout=subprocess.PIPE, text=True)
             for _ in range(3)]
    return sum(float(p.communicate()[0]) for p in procs)


def load(ports, seconds=3.0, clients=8) -> float:
    done, stop = [0] * clients, time.perf_counter() + seconds

    def client(i):
        con = http.client.HTTPConnection("127.0.0.1", ports[i % len(ports)], timeout=30)
        while time.perf_counter() < stop:
            con.request("GET", "/levels")
            answer = con.getresponse()
            answer.read()
            assert answer.status == 200
            done[i] += 1
        con.close()
    threads = [threading.Thread(target=client, args=(i,)) for i in range(clients)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    return sum(done) / seconds


def main() -> None:
    path = Path(__file__).with_name("bench.json")
    results = json.loads(path.read_text()) if path.exists() else {}
    results["machine"] = {"os": platform.platform(), "python": platform.python_version(), "threads": os.cpu_count()}
    experiments = {"e1": e1_race, "e2": e2_guard, "e3": e3_faults, "e4": e4_commit, "e5": e5_levels}
    for name in sys.argv[1:] or experiments:
        results[name] = experiments[name]()
        print(name, json.dumps(results[name], indent=1), flush=True)
        path.write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--load"]:
        print(load(json.loads(sys.argv[2])))
    else:
        main()
