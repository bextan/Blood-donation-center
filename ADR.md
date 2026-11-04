# Crossmatch: architecture decisions

Eight decisions. E1 to E5 are the experiments in `bench.py`, F1 to F11 the automatic checks in
`tests/test_architecture.py`. Chapter numbers refer to Richards and Ford, *Fundamentals of Software Architecture* (2020).

| No. | Decision | Status |
|---|---|---|
| 1 | Use the service-based style | Accepted |
| 2 | Five services, every table has one writer | Accepted |
| 3 | Two databases, no calls between services, the page connects | Accepted |
| 4 | The safety rules live in the database | Accepted |
| 5 | Search and reserve in one transaction, waiting orders share a commit | Accepted, replaces a rejected draft |
| 6 | Stock views are kept for one second | Accepted, added after measuring |
| 7 | Pool connections, keep transactions short | Accepted |
| 8 | Hospitals never see donors, reception never sees a diagnosis | Accepted |

## ADR-1. Use the service-based style

**Status:** Accepted

**Context:** Four forces shape this system. A positive test must change several things at once: the donor, units in the
store, units in orders, units already issued. The safety rule must hold for every part of the system, also for parts
written later. The parts have different users and fail independently. And a small team runs it.

**Decision:** We will use a service-based architecture: coarse-grained, separately deployed services on a shared clinical
database. Chapter 13 describes exactly this: distributed deployment that keeps ACID transactions.

**Alternatives:**
- *Layered monolith.* Transactions and the rule in one place, and cheaper. But a faulty stock page would take the
  laboratory down with it, and the public booking page would run in the same process as medical data.
- *Microkernel.* Same limits; and there is no variety of plug-ins here.
- *Event-driven.* "Donor deferred", "unit discarded" and "unit recalled" would be events, processed at different times.
  Between them, a unit could leave the house.
- *Microservices.* One database per service: no common transaction, and no common place for the safety rule.
- *Space-based.* Keeps data in memory and writes it later. Not for blood.

**Consequences:**
- \+ One transaction for everything that must happen together.
- \+ One place that can enforce a rule for all services (ADR-4).
- \- Nine processes instead of one.
- \- All clinical services write to one database (ADR-5).

**Check:** F9.

## ADR-2. Five services, every table has one writer

**Status:** Accepted

**Context:** The style is meant for 4 to 12 services. A shared database tempts everybody to write everything, until no
table can be changed any more.

**Decision:** We will have five services, and each table is written by exactly one of them. Only the unit and its log are
shared; they are written by one common module.

| Service | Writes | Changes when |
|---|---|---|
| Appointments | slot, booking | the booking page changes |
| Donation | donor, donation | the rules for donors change |
| Laboratory | result, deferral, recall | a test is added |
| Stock | discard | storage is reorganised |
| Orders | orders, allocation | allocation rules change |
| (common) | unit, unit_log | hardly ever |

Two rules make the small common part possible. First: what can be read is not stored twice. A deferred donor is a row of
the laboratory, which Donation reads. Second: what can be counted is not stored at all. An order does not store how many
units it has; it counts the ones that are still reserved. A discarded unit disappears from every order by itself.

**Alternatives:**
- *One library for all tables:* the textbook calls this the least effective way.
- *A column `deferred` in the donor table:* then Laboratory and Donation would both write it.

**Consequences:**
- \+ 2 of 10 clinical tables are shared.
- \- Counting costs a join for each question.
- \- Reading is still coupling: Donation depends on the laboratory's table `deferral`.

**Check:** F3 and F4.

## ADR-3. Two databases, no calls between services, the page connects

**Status:** Accepted

**Context:** The booking page is open to the internet and must not share a database with medical data. But reception needs
both: the booking and the donor.

**Decision:** Appointments has its own database; the four clinical services share another. Services never call each other.
Where two of them are needed, the page at reception calls one after the other: mark the booking as arrived, then register
the donor. This is safe because the two steps need no common transaction: if the second fails, a booking is marked as
arrived and nothing medical has happened.

**Alternatives:**
- *One database:* a break-in on the booking page would be one mistake away from test results.
- *Appointments calls Donation:* would open a way from the public side to the clinical side.
- *A process that copies between the databases:* works, but nothing has to be copied here.

**Consequences:**
- \+ Booking works when the whole clinical side is down, and the other way round.
- \+ Nothing has to be synchronised.
- \- The name is entered into two databases.
- \- This only works because no rule spans both sides. If one appeared, for example "no booking within 56 days", the
  decision would have to be made again.

**Check:** F1 and F2.

## ADR-4. The safety rules live in the database

**Status:** Accepted

**Context:** "No untested blood leaves quarantine" is checked in the laboratory service. But four services write to this
database, next year perhaps six, and sometimes somebody opens it by hand. A rule in one service protects against the
mistakes of this one service.

**Decision:** We will put the rules into the shared database as triggers: which changes of status exist, that four
confirmed negative tests and a blood group are required, that expired units cannot be reserved, that a group, an origin
or a result is never changed afterwards. Eleven triggers, about 50 lines, in one file.

**Alternatives:**
- *In each service:* four copies, and the fifth service forgets it.
- *In a shared library:* protects everybody who uses it.
- *In a service of its own that everybody must ask:* every change would depend on a call, and nobody is forced to make it.

**Consequences:**
- \+ In E2, a careless service sent 20,000 random statements. Without the guard, all 225 unsafe units became usable; with
  it, none.
- \+ The guard also stops the usual race: in E1 it refused every unit that was about to be promised twice.
- \- Rules in a database are easy to overlook. They are therefore in one file, tested like code, and F6 counts them.
- \- They depend on the product: moving to another database means translating 50 lines.
- \- They cost 18 % of the order throughput (351 instead of 428 per second, E4).
- \- They have limits. Two invented names can still confirm an invented result, and whoever may delete triggers can delete
  these. With a database server, services get accounts without that right.

**Check:** F5 and F6, and every test in the class `Guard`.

## ADR-5. Search and reserve in one transaction, waiting orders share a commit

**Status:** Accepted, replaces a rejected draft

**Context:** SQLite allows one writer at a time. The first draft therefore searched for units without a lock and checked
them again while reserving. It needed retries and a second check of the O negative reserve.

Then it was measured: 220 orders per second, against 224 for the obvious way. The reason: of 2.85 ms per order, the
search takes 0.14 ms, writing 0.72 ms, and **1.99 ms is the commit**, the moment the disk confirms.

**Decision:** We will search and reserve in one transaction, the obvious way. And we will attack the part that is actually
expensive: waiting orders are served in groups of 20 that share one commit. Emergencies do not wait for a group.

**Alternatives:**
- *The clever draft:* about 40 lines more, no gain. Removed.
- *Groups of 80:* 856 orders per second, but the laboratory then waits up to 157 ms.
- *Commit without waiting for the disk:* fast, and a power cut forgets a promise.

**Consequences:**
- \+ 538 instead of 287 orders per second, and the laboratory's longest wait falls from 114 to 80 ms.
- \+ The code got shorter.
- \- A failure in a group repeats up to 20 orders. They are counted anew, so nothing is promised twice.

**Check:** tests for overfilling, for the reserve within a group, and for more than one group.

## ADR-6. Stock views are kept for one second

**Status:** Accepted, added after measuring

**Context:** Hospitals leave the stock page open. It refreshes every 3 seconds, so 60 hospitals with three pages each cause
60 requests per second. Counting 20,000 units takes so long that one instance manages 48, two 73, and four 115 (E5).

**Decision:** Each instance of Stock keeps the answer for one second. One request computes, the others use the result. Only
looking uses this; the allocation of units always reads the database.

**Alternatives:**
- *More instances:* works, but four of them for a page that changes slowly?
- *A table of counts kept by triggers:* exact, but every service would write it, against ADR-2.
- *A copy of the database for reading:* the next step if one second were too long.

**Consequences:**
- \+ 4,623 per second with one instance.
- \- The page may be one second old, and two instances may differ for a moment.

**Check:** F8 makes sure that Orders never uses it.

## ADR-7. Pool connections, keep transactions short

**Status:** Accepted

**Context:** Opening a database connection for each request is slow, and a long transaction makes all other services wait.

**Decision:** Every process keeps a pool of connections. Expiry discards units in groups of 50 with a pause. The look-back
is the one exception: it must be complete, so it is one transaction.

**Alternatives:**
- *Look-back in steps:* short, but then half a look-back can exist.

**Consequences:**
- \+ Nobody waits long for the expiry of many units.
- \- A look-back over 400 donations (1,200 units) takes 75 ms, during which nobody else writes. No real donor comes near
  this number.

**Check:** `test_expired_units_are_discarded`, `test_look_back_happens_completely_or_not_at_all`.

## ADR-8. Hospitals never see donors, reception never sees a diagnosis

**Status:** Accepted

**Context:** Who donated, and who was tested positive for what, is among the most private data there is.

**Decision:** A hospital gets unit numbers. Orders contains no field of a donor, not even in its code. A deferred person is
sent to the doctor, with the same sentence for every reason. Each gateway passes on only the identity header of its own
users, so a request from outside can never carry the name of a member of staff.

**Alternatives:**
- *Hide the fields in the page:* they would still be in the answer.

**Consequences:**
- \+ A break-in at the hospital portal reveals orders, not people.
- \- A recall reaches a hospital as a unit number; tracing it to the patient is the hospital's task.

**Check:** F7, `test_gateway_passes_on_only_its_own_identity`, `test_deferral_is_shown_without_a_diagnosis`.
