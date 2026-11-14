"""Starts every part of the system as its own process, as in a real installation."""
import os
import subprocess
import sys
from pathlib import Path

from . import db
from .clinical import common, donation, laboratory, orders, stock
from .public import appointments

ROOT = Path(__file__).resolve().parents[1]
PORTS = {"appointments": 7101, "donation": 7201, "laboratory": 7202, "orders": 7203, "stock-1": 7204, "stock-2": 7205}
DONORS, STAFF, HOSPITALS = 7080, 7090, 7095


def prepare(data: Path) -> None:
    data.mkdir(parents=True, exist_ok=True)
    os.environ["CROSSMATCH_DATA"] = str(data)
    db.create("public", appointments.SCHEMA)
    db.create("clinical", donation.SCHEMA, common.SCHEMA, laboratory.SCHEMA, stock.SCHEMA, orders.SCHEMA, common.GUARD)


class System:
    def __init__(self, data: Path):
        prepare(data)
        self.processes: dict[str, subprocess.Popen] = {}

    def start(self, name: str, module: str, *args) -> None:
        process = subprocess.Popen([sys.executable, "-m", f"crossmatch.{module}", *map(str, args)], cwd=ROOT,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        if not process.stdout.readline():
            raise RuntimeError(f"{name} did not start, is its port in use?")
        self.processes[name] = process

    def start_service(self, name: str) -> None:
        module = name.split("-")[0]
        self.start(name, ("public." if module == "appointments" else "clinical.") + module, PORTS[name])

    def start_all(self) -> "System":
        for name in PORTS:
            self.start_service(name)
        p, both = PORTS, f"{PORTS['stock-1']},{PORTS['stock-2']}"
        self.start("donor gateway", "gateway", "donors", DONORS, f"slots={p['appointments']}",
                   f"bookings={p['appointments']}")
        self.start("staff gateway", "gateway", "staff", STAFF, f"slots={p['appointments']}",
                   f"arrivals={p['appointments']}", f"donors={p['donation']}", f"collections={p['donation']}/donations",
                   f"donations={p['laboratory']}", f"levels={both}", f"expiry={both}", f"units={both}",
                   f"orders={p['orders']}")
        self.start("hospital gateway", "gateway", "hospitals", HOSPITALS, f"levels={both}", f"orders={p['orders']}")
        return self

    def kill(self, name: str) -> None:
        process = self.processes.pop(name)
        process.kill()
        process.wait()
        process.stdin.close()
        process.stdout.close()

    def stop(self) -> None:
        for name in list(self.processes):
            self.kill(name)
