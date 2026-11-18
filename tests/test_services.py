"""Behaviour of the services, called directly. The FR numbers refer to SRS.md."""
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from crossmatch import db
from crossmatch.clinical import common, donation, laboratory, orders, stock
from crossmatch.gateway import IDENTITY, RateLimit, Route, make_server
from crossmatch.client import call as http
from crossmatch.launcher import prepare
from crossmatch.public import appointments
from crossmatch.vocabulary import GROUPS, PRODUCTS, TESTS, compatible
from crossmatch.web import Problem

TODAY = date.today()
CLEAN = {t: "NEGATIVE" for t in TESTS}


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="crossmatch-test-"))
        prepare(self.dir)
        stock.levels.until = 0.0

    def tearDown(self):
        db.close_pool()
        shutil.rmtree(self.dir, ignore_errors=True)

    def call(self, service, method, path, body=None, staff="L. Moreau", hospital="City", token=None):
        return service.handle(method, path, body or {}, {"X-Staff": staff, "X-Hospital": hospital, "X-Token": token})[1]

    def refused(self, status, *args, **kw):
        with self.assertRaises(Problem) as caught:
            self.call(*args, **kw)
        self.assertEqual(caught.exception.status, status)
        return str(caught.exception)

    def sql(self, text, *args):
        with db.transaction("clinical") as con:
            return con.execute(text, args).fetchall()

    def blocked(self, text, *args):
        with self.assertRaisesRegex(sqlite3.IntegrityError, "guard"):
            self.sql(text, *args)

    def donor(self, born="1990-05-01"):
        return self.call(donation.service, "POST", "/donors", {"name": "X", "born": born, "contact": "x"})["donor"]

    def donate(self, donor=None, collected=0):
        """A donation; `collected` moves it into the past so that the donor may come again."""
        answer = self.call(donation.service, "POST", "/donations", {"donor": donor or self.donor()})
        if collected:
            self.sql("UPDATE donation SET collected_on=? WHERE id=?", day(collected), answer["donation"])
        return answer["donation"]

    def enter(self, number, group="O-", staff="T. Okafor", **outcome):
        return self.call(laboratory.service, "POST", f"/donations/{number}/results",
                         {**CLEAN, **outcome, "blood_group": group}, staff=staff)

    def confirm(self, number, group="O-", staff="S. Lind"):
        return self.call(laboratory.service, "POST", f"/donations/{number}/confirm", {"blood_group": group}, staff=staff)

    def released(self, group="O-", donor=None, collected=0):
        number = self.donate(donor, collected)
        self.enter(number, group)
        self.confirm(number, group)
        return number

    def units(self, number):
        return {u["product"]: u for u in db.query("clinical", "SELECT * FROM unit WHERE donation_id=?", (number,))}

    def statuses(self, number):
        return {u["status"] for u in self.units(number).values()}

    def order(self, group="O-", units=1, urgency="emergency", product="red cells", hospital="City"):
        return self.call(orders.service, "POST", "/orders", {"product": product, "blood_group": group, "units": units,
                                                            "urgency": urgency}, hospital=hospital)["order"]

    def show(self, order, hospital="City"):
        return self.call(orders.service, "GET", f"/orders/{order}", hospital=hospital)

    def dispatch(self, order):
        return self.call(orders.service, "POST", f"/orders/{order}/dispatch")

    def fast_units(self, n, group="O-", product="red cells", expires=30):
        """Many tested units without walking through all services."""
        ids = []
        with db.transaction("clinical") as con:
            donor = con.execute("INSERT INTO donor(name, born, contact) VALUES('x','1990-01-01','x')").lastrowid
            for _ in range(n):
                number = con.execute("INSERT INTO donation(donor_id, collected_on, collected_by) VALUES(?,?,'x')",
                                     (donor, day(0))).lastrowid
                unit = common.add_unit(con, number, product, day(expires), "x")
                con.executemany("INSERT INTO result(donation_id,test,outcome,blood_group,entered_by) "
                                "VALUES(?,?,'NEGATIVE',?,'a')", [(number, t, group) for t in TESTS])
                con.execute("UPDATE result SET confirmed_by='b' WHERE donation_id=?", (number,))
                common.set_group(con, number, group)
                common.move(con, unit, "QUARANTINE", "AVAILABLE", "x")
                ids.append(unit)
        return ids


class Appointments(Case):
    def slot(self, capacity=2):
        return self.call(appointments.service, "POST", "/slots", {"day": day(1), "time": "09:00", "capacity": capacity})["slot"]

    def book(self, slot):
        return self.call(appointments.service, "POST", "/bookings", {"slot": slot, "name": "M", "contact": "c"})

    def test_free_places_go_down_and_full_times_disappear(self):           # FR-1
        slot = self.slot()
        self.book(slot)
        self.assertEqual(self.call(appointments.service, "GET", "/slots")["slots"][0]["free"], 1)
        self.book(slot)
        self.assertEqual(self.call(appointments.service, "GET", "/slots")["slots"], [])
        self.refused(409, appointments.service, "POST", "/bookings", {"slot": slot, "name": "M", "contact": "c"})

    def test_thirty_people_want_three_places(self):                        # FR-1
        slot, won, gate = self.slot(3), [], threading.Barrier(30)

        def person():
            gate.wait()
            try:
                won.append(self.book(slot))
            except Problem:
                pass
        threads = [threading.Thread(target=person) for _ in range(30)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(won), 3)

    def test_database_refuses_overbooking_by_anyone(self):                 # FR-1
        slot = self.slot(1)
        with self.assertRaises(sqlite3.IntegrityError), db.transaction("public") as con:
            con.execute("UPDATE slot SET booked=2 WHERE id=?", (slot,))

    def test_invalid_booking_does_not_use_up_a_place(self):                # FR-1
        slot = self.slot(1)
        self.refused(400, appointments.service, "POST", "/bookings", {"slot": slot, "name": "", "contact": "c"})
        self.book(slot)

    def test_cancelling_needs_the_token_and_frees_the_place(self):         # FR-2
        slot = self.slot(1)
        b = self.book(slot)
        self.refused(404, appointments.service, "POST", f"/bookings/{b['code']}/cancel", token="wrong")
        self.call(appointments.service, "POST", f"/bookings/{b['code']}/cancel", token=b["token"])
        self.refused(409, appointments.service, "POST", f"/bookings/{b['code']}/cancel", token=b["token"])
        self.book(slot)
        self.assertNotIn(b["token"], str(db.query("public", "SELECT * FROM booking")))

    def test_arrival_is_marked_once(self):                                 # FR-3
        b = self.book(self.slot())
        self.assertEqual(self.call(appointments.service, "POST", "/arrivals", {"code": b["code"]})["name"], "M")
        self.refused(409, appointments.service, "POST", "/arrivals", {"code": b["code"]})
        self.refused(409, appointments.service, "POST", f"/bookings/{b['code']}/cancel", token=b["token"])


class Donation(Case):
    def reason(self, donor):
        return self.call(donation.service, "GET", f"/donors/{donor}")["reason"]

    def born(self, years, shift=0):
        return (TODAY.replace(year=TODAY.year - years) + timedelta(days=shift)).isoformat()

    def test_age_limits_are_inclusive(self):                               # FR-4
        self.assertIsNone(self.reason(self.donor(self.born(18))))
        self.assertIsNotNone(self.reason(self.donor(self.born(18, 1))))
        self.assertIsNone(self.reason(self.donor(self.born(70, 0))))
        self.assertIsNotNone(self.reason(self.donor(self.born(71))))

    def test_interval_between_donations(self):                             # FR-4
        donor = self.donor()
        self.donate(donor, collected=-55)
        self.refused(409, donation.service, "POST", "/donations", {"donor": donor})
        self.sql("UPDATE donation SET collected_on=? WHERE donor_id=?", day(-56), donor)
        self.donate(donor)

    def test_two_receptions_cannot_collect_twice(self):                    # FR-4
        donor, done, gate = self.donor(), [], threading.Barrier(8)

        def desk():
            gate.wait()
            try:
                done.append(self.donate(donor))
            except Problem:
                pass
        threads = [threading.Thread(target=desk) for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(done), 1)

    def test_one_donation_gives_three_units_in_quarantine(self):           # FR-5
        units = self.units(self.donate())
        self.assertEqual({p: u["expires_on"] for p, u in units.items()},
                         {"red cells": day(42), "platelets": day(5), "plasma": day(365)})
        self.assertEqual({u["status"] for u in units.values()}, {"QUARANTINE"})
        self.assertEqual({u["blood_group"] for u in units.values()}, {None})

    def test_deferral_is_shown_without_a_diagnosis(self):                  # FR-6
        donor = self.donor()
        number = self.donate(donor, collected=-100)
        self.enter(number, HIV="POSITIVE")
        self.confirm(number)
        self.assertEqual(self.reason(donor), "please talk to our doctor")


class Laboratory(Case):
    def test_second_person_is_required(self):                              # FR-7
        number = self.donate()
        self.enter(number, staff="T. Okafor")
        self.refused(409, laboratory.service, "POST", f"/donations/{number}/confirm", {"blood_group": "O-"}, staff="T. Okafor")
        self.assertEqual(self.statuses(number), {"QUARANTINE"})

    def test_group_has_to_be_typed_twice(self):                            # FR-7
        number = self.donate()
        self.enter(number, "O-")
        self.refused(409, laboratory.service, "POST", f"/donations/{number}/confirm", {"blood_group": "O+"}, staff="S. Lind")
        self.assertEqual(self.statuses(number), {"QUARANTINE"})

    def test_group_must_match_earlier_donations(self):                     # FR-8
        donor = self.donor()
        self.released("A+", donor, collected=-60)
        number = self.donate(donor)
        self.enter(number, "B+")
        message = self.refused(409, laboratory.service, "POST", f"/donations/{number}/confirm", {"blood_group": "B+"}, staff="S. Lind")
        self.assertIn("earlier", message)

    def test_all_negative_releases_all_three(self):                        # FR-9
        number = self.released("AB+")
        self.assertEqual(self.statuses(number), {"AVAILABLE"})
        self.assertEqual({u["blood_group"] for u in self.units(number).values()}, {"AB+"})

    def test_any_positive_releases_nothing(self):                          # FR-9
        for t in TESTS:
            with self.subTest(t):
                number = self.donate()
                self.enter(number, **{t: "POSITIVE"})
                self.confirm(number)
                self.assertEqual(self.statuses(number), {"DISCARDED"})

    def test_every_test_is_mandatory(self):                                # FR-9
        number = self.donate()
        body = {**CLEAN, "blood_group": "O-"}
        del body["HCV"]
        self.refused(400, laboratory.service, "POST", f"/donations/{number}/results", body)

    def test_positive_finds_everything_the_donor_ever_gave(self):          # FR-10
        donor = self.donor()
        issued = self.released("O-", donor, collected=-120)
        order = self.order("O-", product="plasma")
        self.dispatch(order)
        stored = self.released("O-", donor, collected=-60)
        waiting = self.order("O-", product="plasma")
        bad = self.donate(donor)
        self.enter(bad, "O-", HCV="POSITIVE")
        answer = self.confirm(bad)
        self.assertEqual(answer, {"donation": bad, "released": 0, "discarded": 8, "recalled": 1})
        self.assertEqual(self.units(issued)["plasma"]["status"], "RECALLED")
        self.assertEqual(self.statuses(stored), {"DISCARDED"})
        self.assertEqual(self.show(order)["recalled"], [self.units(issued)["plasma"]["id"]])
        self.assertEqual(self.show(waiting)["reserved"], 0)

    def test_other_donors_are_not_affected(self):                          # FR-10
        other, bad = self.released(), self.donate()
        self.enter(bad, HIV="POSITIVE")
        self.confirm(bad)
        self.assertEqual(self.statuses(other), {"AVAILABLE"})

    def test_look_back_happens_completely_or_not_at_all(self):             # FR-10
        donor = self.donor()
        old = self.released("O-", donor, collected=-60)
        self.dispatch(self.order("O-", product="plasma"))
        bad = self.donate(donor)
        self.enter(bad, HIV="POSITIVE")
        self.sql("DROP TABLE recall")
        with self.assertRaises(sqlite3.Error):
            self.confirm(bad)
        self.assertEqual(self.units(old)["plasma"]["status"], "ISSUED")
        self.assertEqual(self.statuses(bad), {"QUARANTINE"})
        self.assertEqual(db.query("clinical", "SELECT * FROM deferral"), [])

    def test_typing_error_can_be_corrected_before_confirmation(self):      # FR-11
        number = self.donate()
        self.enter(number, "A+")
        self.enter(number, "O-")
        self.confirm(number, "O-")

    def test_positive_cannot_be_overwritten(self):                         # FR-11
        number = self.donate()
        self.enter(number, HIV="POSITIVE")
        self.refused(409, laboratory.service, "POST", f"/donations/{number}/results", {**CLEAN, "blood_group": "O-"})


class Guard(Case):
    """The rules hold even for a service that ignores all of our code."""

    def setUp(self):
        super().setUp()
        self.number = self.donate()
        self.unit = self.units(self.number)["red cells"]["id"]

    def test_untested_unit_cannot_leave_quarantine(self):                  # FR-12
        self.blocked("UPDATE unit SET status='AVAILABLE', blood_group='O-' WHERE id=?", self.unit)
        self.enter(self.number)
        self.blocked("UPDATE unit SET status='AVAILABLE', blood_group='O-' WHERE id=?", self.unit)

    def test_untyped_unit_cannot_leave_quarantine(self):                   # FR-12
        self.enter(self.number)
        self.sql("UPDATE result SET confirmed_by='other' WHERE donation_id=?", self.number)
        self.blocked("UPDATE unit SET status='AVAILABLE' WHERE id=?", self.unit)

    def test_three_of_four_tests_are_not_enough(self):                     # FR-12
        for t in TESTS[:3]:
            self.sql("INSERT INTO result(donation_id,test,outcome,blood_group,entered_by) VALUES(?,?,'NEGATIVE','O-','a')",
                     self.number, t)
        self.sql("UPDATE result SET confirmed_by='b'")
        self.blocked("UPDATE unit SET status='AVAILABLE', blood_group='O-' WHERE id=?", self.unit)

    def test_a_fifth_positive_result_blocks(self):                         # FR-12
        self.enter(self.number)
        self.sql("INSERT INTO result(donation_id,test,outcome,blood_group,entered_by) VALUES(?,'NEW','POSITIVE','O-','a')",
                 self.number)
        self.sql("UPDATE result SET confirmed_by='b'")
        self.blocked("UPDATE unit SET status='AVAILABLE', blood_group='O-' WHERE id=?", self.unit)

    def test_expired_unit_cannot_be_reserved_or_issued(self):              # FR-12
        expired, = self.fast_units(1, expires=-2)
        self.blocked("UPDATE unit SET status='RESERVED' WHERE id=?", expired)

    def test_tricks_that_avoid_update(self):                               # FR-12
        self.blocked("INSERT INTO unit(donation_id,product,expires_on,status) VALUES(99,'plasma',?,'AVAILABLE')", day(9))
        self.blocked("INSERT INTO unit(donation_id,product,expires_on,blood_group) VALUES(99,'plasma',?,'O-')", day(9))
        self.blocked("INSERT OR REPLACE INTO unit(id,donation_id,product,expires_on) VALUES(?,99,'x',?)", self.unit, day(9))
        self.blocked("UPDATE unit SET donation_id=1 WHERE id=?", self.unit)
        self.blocked("UPDATE unit SET expires_on=? WHERE id=?", day(99), self.unit)
        self.blocked("DELETE FROM unit WHERE id=?", self.unit)

    def test_results_cannot_be_forged_afterwards(self):                    # FR-12
        self.enter(self.number, HIV="POSITIVE")
        self.blocked("UPDATE result SET outcome='NEGATIVE' WHERE donation_id=?", self.number)
        self.blocked("DELETE FROM result WHERE test='HIV'")
        self.blocked("INSERT OR REPLACE INTO result VALUES(?,'HIV','NEGATIVE','O-','a',NULL)", self.number)
        self.blocked("INSERT INTO result VALUES(?,'X','NEGATIVE','O-','a','b')", self.number)
        self.blocked("UPDATE result SET confirmed_by=entered_by WHERE donation_id=?", self.number)
        self.confirm(self.number)
        self.blocked("UPDATE result SET confirmed_by='c' WHERE donation_id=?", self.number)
        self.blocked("DELETE FROM result WHERE test='HBV'")

    def test_group_never_changes(self):                                    # FR-12
        unit = self.units(self.released("A+"))["plasma"]["id"]
        self.blocked("UPDATE unit SET blood_group='O-' WHERE id=?", unit)
        self.blocked("UPDATE unit SET blood_group=NULL WHERE id=?", unit)

    def test_only_listed_status_changes_exist(self):                       # FR-13
        good, = self.fast_units(1)
        self.blocked("UPDATE unit SET status='ISSUED' WHERE id=?", good)
        self.blocked("UPDATE unit SET status='QUARANTINE' WHERE id=?", good)
        self.sql("UPDATE unit SET status='DISCARDED' WHERE id=?", good)
        for status in ("AVAILABLE", "RESERVED", "ISSUED", "QUARANTINE"):
            self.blocked("UPDATE unit SET status=? WHERE id=?", status, good)

    def test_move_is_conditional(self):                                    # FR-13
        good, = self.fast_units(1)
        with db.transaction("clinical") as con:
            self.assertTrue(common.move(con, good, "AVAILABLE", "RESERVED", "a"))
            self.assertFalse(common.move(con, good, "AVAILABLE", "RESERVED", "b"))
            with self.assertRaises(Problem):
                common.move(con, good, "ISSUED", "AVAILABLE", "c")

    def test_guard_message_reaches_the_caller(self):                       # FR-13
        server = make_test_service(self.unit)
        try:
            status, answer = http(server.server_address[1], "POST", "/careless", {})
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual((status, answer["error"]), (409, "guard: not all tests are confirmed negative"))


def make_test_service(unit):
    """A service somebody adds next year, without reading our code."""
    from crossmatch.web import Service
    careless = Service("careless")

    @careless.route("POST", "/careless")
    def release(req):
        with db.transaction("clinical") as con:
            con.execute("UPDATE unit SET status='AVAILABLE', blood_group='O-' WHERE id=?", (unit,))
    return careless.serve(0)


class Compatibility(unittest.TestCase):
    RED = {"O-": "O-", "O+": "O- O+", "A-": "O- A-", "A+": "O- O+ A- A+", "B-": "O- B-", "B+": "O- O+ B- B+",
           "AB-": "O- A- B- AB-", "AB+": "O- O+ A- A+ B- B+ AB- AB+"}

    def test_red_cells_against_the_printed_table(self):                    # FR-14
        for recipient, donors in self.RED.items():
            self.assertEqual(set(compatible("red cells", recipient)), set(donors.split()), recipient)

    def test_plasma_is_the_mirror_image_by_abo(self):                      # FR-14
        abo = {g: {d.rstrip("+-") for d in compatible("plasma", g)} for g in GROUPS}
        self.assertEqual((abo["AB+"], abo["A-"], abo["O+"]), ({"AB"}, {"A", "AB"}, {"O", "A", "B", "AB"}))

    def test_identical_first_and_o_negative_last(self):                    # FR-14
        for g in GROUPS:
            chain = compatible("red cells", g)
            self.assertEqual((chain[0], chain[-1]), (g, "O-"))


class Orders(Case):
    def groups(self, order):
        return sorted(u["blood_group"] for u in self.show(order)["units"])

    def test_first_expired_first_out(self):                                # FR-14
        self.fast_units(1, "A+", expires=20)
        soon, = self.fast_units(1, "A+", expires=3)
        self.assertEqual([u["id"] for u in self.show(self.order("A+"))["units"]], [soon])

    def test_identical_group_before_compatible(self):                      # FR-14
        self.fast_units(1, "O+", expires=2)
        self.fast_units(1, "A+", expires=30)
        self.assertEqual(self.groups(self.order("A+")), ["A+"])

    def test_incompatible_units_are_never_given(self):                     # FR-14
        self.fast_units(5, "A+")
        self.fast_units(5, "AB-", product="plasma")
        self.assertEqual(self.show(self.order("B+"))["reserved"], 0)

    def test_expired_units_are_not_offered(self):                          # FR-14
        self.fast_units(1, "A+", expires=-2)
        self.assertEqual(self.show(self.order("A+"))["reserved"], 0)

    def test_emergency_at_once_others_by_urgency(self):                    # FR-15
        routine, urgent = self.order("A+", urgency="routine"), self.order("A+", urgency="urgent")
        self.fast_units(1, "A+")
        orders.fill_waiting()
        self.assertEqual((self.show(routine)["reserved"], self.show(urgent)["reserved"]), (0, 1))
        self.fast_units(1, "A+")
        self.assertEqual(self.show(self.order("A+"))["reserved"], 1)
        self.assertEqual(self.show(routine)["reserved"], 0)

    def test_partly_filled_order_keeps_waiting(self):                      # FR-15
        self.fast_units(1, "A+")
        order = self.order("A+", units=2)
        self.assertEqual(self.show(order)["reserved"], 1)
        self.fast_units(5, "A+")
        orders.fill_waiting()
        self.assertEqual(self.show(order)["reserved"], 2)

    def test_o_negative_reserve_is_kept_for_emergencies(self):             # FR-16
        self.fast_units(orders.O_NEG_RESERVE + 2, "O-")
        routine = self.order("A+", units=10, urgency="routine")
        orders.fill_waiting()
        self.assertEqual(self.show(routine)["reserved"], 2)
        self.assertEqual(self.show(self.order("A+", units=5))["reserved"], 5)

    def test_o_negative_patients_may_use_the_reserve(self):                # FR-16
        self.fast_units(5, "O-")
        order = self.order("O-", units=3, urgency="routine")
        orders.fill_waiting()
        self.assertEqual(self.show(order)["reserved"], 3)

    def test_reserve_holds_for_orders_in_the_same_batch(self):             # FR-16
        self.fast_units(orders.O_NEG_RESERVE + 1, "O-")
        a, b = (self.order("A+", units=1, urgency="routine") for _ in range(2))
        orders.fill_waiting()
        self.assertEqual((self.show(a)["reserved"], self.show(b)["reserved"]), (1, 0))

    def test_a_unit_never_goes_to_two_orders(self):                        # FR-17
        self.fast_units(5, "A+")
        got, gate = [], threading.Barrier(12)

        def hospital():
            gate.wait()
            got.append(self.order("A+"))
        threads = [threading.Thread(target=hospital) for _ in range(12)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        units = [u["id"] for o in got for u in self.show(o)["units"]]
        self.assertEqual((len(got), len(units), len(set(units))), (12, 5, 5))

    def test_filling_twice_at_the_same_time_does_not_overfill(self):       # FR-17
        self.fast_units(10, "A+")
        order = self.order("A+", units=3, urgency="routine")
        threads = [threading.Thread(target=orders.fill_waiting) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(self.show(order)["reserved"], 3)

    def test_failed_emergency_order_leaves_no_trace(self):                 # FR-17
        self.fast_units(1, "A+")
        with mock.patch.object(common, "move", side_effect=sqlite3.IntegrityError("guard: x")):
            with self.assertRaises(sqlite3.IntegrityError):
                self.order("A+")
        self.assertEqual(db.query("clinical", "SELECT * FROM orders"), [])

    def test_every_waiting_order_is_served_also_beyond_one_batch(self):    # FR-15
        n = 2 * orders.BATCH + 1
        self.fast_units(n, "A+")
        ids = [self.order("A+", urgency="routine") for _ in range(n)]
        orders.fill_waiting()
        self.assertEqual({self.show(o)["reserved"] for o in ids}, {1})

    def test_discarded_unit_is_replaced(self):                             # FR-18
        self.fast_units(2, "A+")
        order = self.order("A+")
        unit = self.show(order)["units"][0]["id"]
        self.call(stock.service, "POST", f"/units/{unit}/discard", {"reason": "damaged"})
        self.assertEqual(self.show(order)["reserved"], 0)
        orders.fill_waiting()
        self.assertEqual(self.show(order)["reserved"], 1)
        self.assertNotEqual(self.show(order)["units"][0]["id"], unit)

    def test_hospital_sees_only_its_own_orders(self):                      # FR-19
        order = self.order("A+")
        for method, path in (("GET", f"/orders/{order}"), ("POST", f"/orders/{order}/cancel")):
            self.refused(404, orders.service, method, path, hospital="Other")

    def test_hospital_learns_nothing_about_donors(self):                   # FR-19
        number = self.released("A+")
        answer = str(self.show(self.order("A+")))
        self.assertNotIn("donor", answer)
        self.assertNotIn("donation", answer)

    def test_cancelled_order_returns_its_units(self):                      # FR-20
        self.fast_units(2, "A+")
        order = self.order("A+", units=2)
        self.call(orders.service, "POST", f"/orders/{order}/cancel")
        self.assertEqual(self.show(self.order("A+", units=2))["reserved"], 2)
        orders.fill_waiting()
        self.assertEqual(self.show(order)["reserved"], 0)

    def test_order_cancelled_while_waiting_gets_nothing(self):             # FR-20
        """The list of waiting orders was read before the order was cancelled."""
        order = self.order("A+", urgency="routine")
        self.fast_units(1, "A+")
        self.call(orders.service, "POST", f"/orders/{order}/cancel")
        with db.transaction("clinical") as con:
            self.assertEqual(orders.fill(con, order, "x"), 0)
        self.assertEqual(self.show(order)["reserved"], 0)

    def test_only_complete_orders_are_dispatched_once(self):               # FR-21
        self.fast_units(1, "A+")
        order = self.order("A+", units=2)
        self.refused(409, orders.service, "POST", f"/orders/{order}/dispatch")
        self.fast_units(1, "A+")
        orders.fill_waiting()
        self.dispatch(order)
        self.refused(409, orders.service, "POST", f"/orders/{order}/dispatch")
        self.refused(409, orders.service, "POST", f"/orders/{order}/cancel")

    def test_unit_that_expires_while_reserved_is_not_dispatched(self):     # FR-21
        self.fast_units(1, "A+", expires=1)
        order = self.order("A+")
        with mock.patch.object(common, "move", wraps=common.move):
            con = db.connect("clinical")
            con.execute("DROP TRIGGER guard_identity")
            con.execute("UPDATE unit SET expires_on=?", (day(-2),))
            con.close()
            with self.assertRaisesRegex(sqlite3.IntegrityError, "expired"):
                self.dispatch(order)
        self.assertEqual(self.show(order)["state"], "OPEN")

    def test_senseless_orders_are_refused(self):                           # FR-15
        good = {"product": "plasma", "blood_group": "A+", "units": 1, "urgency": "urgent"}
        for bad in ({"units": 0}, {"units": 51}, {"units": "2"}, {"units": True}, {"product": "tea"}, {"blood_group": "C"}):
            self.refused(400, orders.service, "POST", "/orders", {**good, **bad})


class Stock(Case):
    def levels(self):
        return self.call(stock.service, "GET", "/levels")["levels"]

    def test_levels_count_only_usable_units(self):                         # FR-22
        self.fast_units(2, "A+")
        self.fast_units(1, "A+", expires=-2)
        self.donate()
        self.assertEqual(self.levels()["red cells"]["A+"], {"units": 2, "next_expiry": day(30)})
        self.assertEqual((len(self.levels()), len(self.levels()["plasma"])), (len(PRODUCTS), len(GROUPS)))

    def test_levels_are_computed_once_per_moment(self):                    # FR-22
        calls = []

        def slow():
            calls.append(1)
            time.sleep(0.03)
            return len(calls)
        cache = stock.Cache(slow, 0.2)
        threads = [threading.Thread(target=cache.get) for _ in range(20)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(calls), 1)
        time.sleep(0.25)
        self.assertEqual(cache.get(), 2)

    def test_expired_units_are_discarded(self):                            # FR-23
        old, = self.fast_units(1, expires=-1)
        today, = self.fast_units(1, expires=0)
        self.fast_units(2 * stock.CHUNK, expires=-3)
        self.assertEqual(self.call(stock.service, "POST", "/expiry")["discarded"], 2 * stock.CHUNK + 1)
        self.assertEqual([r["status"] for r in db.query("clinical", "SELECT status FROM unit WHERE id IN (?,?) ORDER BY id",
                                                        (old, today))], ["DISCARDED", "AVAILABLE"])

    def test_discard_needs_a_reason_and_is_recorded(self):                 # FR-24
        unit, = self.fast_units(1)
        self.refused(400, stock.service, "POST", f"/units/{unit}/discard", {"reason": "bored"})
        self.call(stock.service, "POST", f"/units/{unit}/discard", {"reason": "damaged"})
        self.refused(409, stock.service, "POST", f"/units/{unit}/discard", {"reason": "damaged"})
        steps = self.call(stock.service, "GET", f"/units/{unit}/history")["history"]
        self.assertEqual([(s["status"], s["person"]) for s in steps][-1], ("DISCARDED", "L. Moreau"))
        self.assertEqual(db.query("clinical", "SELECT reason, person FROM discard"),
                         [{"reason": "damaged", "person": "L. Moreau"}])

    def test_issued_unit_cannot_be_discarded(self):                        # FR-24
        unit, = self.fast_units(1, "A+")
        self.dispatch(self.order("A+"))
        self.refused(409, stock.service, "POST", f"/units/{unit}/discard", {"reason": "damaged"})


class Access(Case):
    def test_staff_work_needs_a_name(self):                                # FR-25
        for service, method, path in (
                (donation.service, "POST", "/donors"), (donation.service, "GET", "/donors/1"),
                (donation.service, "POST", "/donations"), (laboratory.service, "POST", "/donations/1/results"),
                (laboratory.service, "POST", "/donations/1/confirm"), (laboratory.service, "GET", "/donations"),
                (stock.service, "POST", "/expiry"), (stock.service, "POST", "/units/1/discard"),
                (stock.service, "GET", "/units/1/history"), (orders.service, "GET", "/orders"),
                (orders.service, "POST", "/orders/1/dispatch"), (appointments.service, "POST", "/slots"),
                (appointments.service, "POST", "/arrivals")):
            with self.subTest(path):
                self.refused(401, service, method, path, staff=" ")
        self.refused(401, orders.service, "POST", "/orders", hospital="")

    def test_gateway_passes_on_only_its_own_identity(self):                # FR-25
        for page, own in IDENTITY.items():
            with self.subTest(page):
                seen = {}
                route = mock.Mock(rename="", forward=lambda m, p, b, h: seen.update(h) or (200, b"{}"))
                server = make_server(page, 0, {"x": route}, None)
                try:
                    http(server.server_address[1], "POST", "/x", {}, X_Token="t", X_Staff="s", X_Hospital="h")
                finally:
                    server.shutdown()
                    server.server_close()
                self.assertEqual(set(seen) & set(IDENTITY.values()), {own})

    def test_no_instance_alive_gives_a_clear_answer(self):                 # FR-26
        self.assertEqual(Route("1").forward("GET", "/levels", b"", {})[0], 503)

    def test_rate_limit_refuses_and_recovers(self):                        # FR-26
        limit = RateLimit(per_minute=3)
        self.assertEqual([limit.allow("a", 0.0) for _ in range(4)], [True, True, True, False])
        self.assertTrue(limit.allow("a", 21.0))


if __name__ == "__main__":
    unittest.main()
