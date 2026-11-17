"""Starts the whole system and plays one story.

    python demo.py            play the story, then keep running (donors :7080, staff :7090, hospitals :7095)
    python demo.py --once     play the story and stop
"""
import sqlite3
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

from crossmatch.client import call, wait_for
from crossmatch.launcher import DONORS, HOSPITALS, STAFF, System
from crossmatch.vocabulary import TESTS

CLEAN = {t: "NEGATIVE" for t in TESTS}


def staff(method, path, body=None, name="L. Moreau"):
    status, answer = call(STAFF, method, path, body, X_Staff=name)
    return answer if status == 200 else {"error": answer.get("error"), "status": status}


def hospital(method, path, body=None, name="City Hospital"):
    return call(HOSPITALS, method, path, body, X_Hospital=name)[1]


def donate(name):
    donor = staff("POST", "/donors", {"name": name, "born": "1990-05-01", "contact": "demo"})["donor"]
    return donor, staff("POST", "/collections", {"donor": donor})["donation"]


def test(donation, group, **positive):
    staff("POST", f"/donations/{donation}/results", {**CLEAN, **positive, "blood_group": group}, "T. Okafor")
    return staff("POST", f"/donations/{donation}/confirm", {"blood_group": group}, "S. Lind")


def story(data: Path) -> None:
    print("\n1. Maria books a time, comes in and gives blood.")
    staff("POST", "/slots", {"day": (date.today() + timedelta(days=1)).isoformat(), "time": "09:00", "capacity": 2})
    slot = call(DONORS, "GET", "/slots")[1]["slots"][0]["id"]
    booking = call(DONORS, "POST", "/bookings", {"slot": slot, "name": "Maria", "contact": "m@example.org"})[1]
    arrived = staff("POST", "/arrivals", {"code": booking["code"]})
    maria, donation = donate(arrived["name"])
    print(f"   Booking {booking['code']}, donation {donation}: three units, all in quarantine.")

    print("2. A hospital has an emergency and needs O- red cells.")
    order = hospital("POST", "/orders", {"product": "red cells", "blood_group": "O-", "units": 1, "urgency": "emergency"})
    print(f"   Reserved {order['reserved']} of 1. The only O- unit exists, but it is not tested yet.")

    print("3. Somebody tries to release it by hand, directly in the database.")
    con = sqlite3.connect(data / "clinical.db")
    try:
        con.execute("UPDATE unit SET status='AVAILABLE', blood_group='O-' WHERE product='red cells'")
    except sqlite3.IntegrityError as exc:
        print("   database:", exc)
    con.close()

    print("4. The laboratory enters the results. One person cannot do it alone.")
    staff("POST", f"/donations/{donation}/results", {**CLEAN, "blood_group": "O-"}, "T. Okafor")
    print("   same person: ", staff("POST", f"/donations/{donation}/confirm", {"blood_group": "O-"}, "T. Okafor")["error"])
    print("   other group: ", staff("POST", f"/donations/{donation}/confirm", {"blood_group": "O+"}, "S. Lind")["error"])
    print("   second person:", staff("POST", f"/donations/{donation}/confirm", {"blood_group": "O-"}, "S. Lind"))

    print("5. The waiting emergency gets the unit by itself, and it is dispatched.")
    wait_for(lambda: hospital("GET", f"/orders/{order['order']}")["reserved"] == 1)
    print("  ", staff("POST", f"/orders/{order['order']}/dispatch", {}))

    print("6. Maria may not give blood again for 56 days.")
    print("  ", staff("POST", "/collections", {"donor": maria})["error"])

    print("7. Paul gives blood. One of his tests is positive.")
    paul, second = donate("Paul")
    print("  ", test(second, "A+", HBV="POSITIVE"))
    print("   Paul sees only:", staff("GET", f"/donors/{paul}")["reason"])

    print("8. Vein to vein, the history of Maria's red cells:")
    unit = hospital("GET", f"/orders/{order['order']}")["units"][0]["id"]
    for step in staff("GET", f"/units/{unit}/history")["history"]:
        print(f"   {step['at']}  {step['status']:10} {step['person']}")


def main() -> None:
    data = Path(tempfile.mkdtemp(prefix="crossmatch-"))
    print("starting 5 services (Stock twice) and 3 gateways ...")
    system = System(data).start_all()
    try:
        story(data)
        if "--once" not in sys.argv:
            input(f"\nDonors http://127.0.0.1:{DONORS}/  staff http://127.0.0.1:{STAFF}/  "
                  f"hospitals http://127.0.0.1:{HOSPITALS}/   Enter stops.")
    finally:
        system.stop()


if __name__ == "__main__":
    main()
