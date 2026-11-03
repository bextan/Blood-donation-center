# Crossmatch: software requirements

Blood donation centre. Version 1.0, 1 December 2026, Bexultan Yerzhanov.

## 1. What it is

People give blood, a laboratory tests it, hospitals need it. Crossmatch connects the three: it books donors, records
donations, releases blood after all tests, finds compatible units for hospitals, and knows the way of every unit from
vein to vein.

Three things make this harder than a list of bags:

- **A mistake cannot be undone.** Blood that was released too early may already be in a patient.
- **Blood expires.** Platelets last days, red cells weeks. What expires first has to leave first.
- **Not every blood fits everybody.** And the group that fits everybody, O negative, is always short.

## 2. Who uses it

| User | Wants to | Uses |
|---|---|---|
| Donor | book or cancel a time | public web page |
| Reception | check whether somebody may donate, record the donation | staff page |
| Laboratory, two people | enter and confirm results | staff page |
| Store | see the stock, discard, dispatch | staff page |
| Hospital | see the stock, order blood | hospital portal |
| IT operator | start, stop, update and back up the parts | server |

## 3. Scope

**Included:** appointments, donors, donations, test results, release, recall, stock, orders, dispatch.

**Not included:** laboratory machines, medical questionnaires, transport, billing, transfusion at the bedside.

```mermaid
flowchart LR
    D((Donor)) --> DG[Donor gateway] --> A[Appointments] --> P[(Public DB)]
    S((Staff)) --> SG[Staff gateway]
    H((Hospital)) --> HG[Hospital gateway]
    SG --> A & N[Donation] & L[Laboratory] & K[Stock] & O[Orders]
    HG --> K & O
    N & L & K & O --> C[(Clinical DB + guard)]
```

## 4. What it must do

Requirements marked (planned) are specified but not part of the demo. All others are built, and each has at least one
automated test that names it.

### Appointments

- **FR-1** A time can be booked until it is full, and never beyond, no matter how many people try at once.
- **FR-2** The donor receives a code and a secret token. Cancelling needs both and frees the place. The token is stored
  only as a hash.
- **FR-3** Reception marks a booking as arrived, once.

### Donation

- **FR-4** A person may donate from 18 to 70 years, at least 56 days after the last donation, and if not deferred.
- **FR-5** A donation gives three units (red cells, platelets, plasma) with their expiry dates. All start in quarantine
  without a blood group.
- **FR-6** A deferred person is asked to talk to the doctor. No screen at reception shows a diagnosis.

### Laboratory

- **FR-7** One person enters the results, a second one confirms them and types the blood group again, independently.
- **FR-8** The blood group must agree with earlier donations of the same person.
- **FR-9** Units are released only if HIV, HBV, HCV and syphilis are all negative.
- **FR-10** A positive result defers the donor, discards every unit of this person that is still in the house, and
  recalls every unit already issued. All of this happens together or not at all.
- **FR-11** A typing error can be corrected before confirmation. A positive result cannot be overwritten.
- **FR-29** (planned) A doctor resolves a doubtful positive result.

### The guard

- **FR-12** No unit can be made available, reserved or issued unless all four tests are confirmed negative by a second
  person and its group is known; no expired unit can be reserved or issued. This holds for every program that writes
  to the database, also a faulty one.
- **FR-13** A unit changes its status only in the listed ways (section 6). A refusal reaches the user as a clear message.

### Orders

- **FR-14** Only compatible, usable units are given: the identical group first, then compatible ones, O negative last.
  Within a group, what expires first leaves first.
- **FR-15** An emergency is served immediately. Other orders are served by urgency, then by age. An order that cannot be
  filled completely keeps waiting. Senseless orders are refused.
- **FR-16** Twenty O negative red cell units are kept back for emergencies and for O negative patients.
- **FR-17** A unit is never promised to two orders, and an order never gets more than it asked for.
- **FR-18** A reserved unit that is discarded is replaced automatically.
- **FR-19** A hospital sees only its own orders, and nothing about donors.
- **FR-20** Cancelling an order returns its units to the stock.
- **FR-21** Only a complete order can be dispatched, once.
- **FR-28** (planned) A hospital is notified actively when a unit is recalled.

### Stock

- **FR-22** Everybody entitled can see how many usable units there are, by product and group.
- **FR-23** Expired units are discarded.
- **FR-24** A unit can be discarded with a reason. Every step of a unit is recorded with name and time.
- **FR-30** (planned) The temperature of the stores is recorded.

### Access

- **FR-25** Every action of staff requires a name, every order a hospital. Each gateway passes on only the identity of
  its own users, so nobody outside can pretend to be staff.
- **FR-26** If a service is not available, the user gets a clear message. Public bookings are limited per address.
- **FR-27** (planned) Staff and hospitals sign in with certificates or accounts instead of typing a name.

## 5. How well it must do it

Sorted by importance. The measured values come from `bench.py` on one laptop (Ryzen 5 3550H, 4 cores, Windows 11).

| No. | Quality | Requirement | Measured |
|---|---|---|---|
| Q-1 | Safety | no unsafe unit becomes usable, whatever a service does | 0 of 225 after 20,000 careless statements (E2) |
| Q-2 | Integrity | a recall happens completely or not at all | 40 kills, never half done (E3) |
| Q-3 | Integrity | no unit is promised twice | 0 of 100 with 30 hospitals at once (E1) |
| Q-4 | Privacy | hospitals never see donors, the public side never sees medical data | checked by F2 and F7 |
| Q-5 | Fault isolation | one failed service takes away only its own function | confirmed for every service (E3) |
| Q-6 | Simplicity | a small IT team can run it | 9 processes, 2 database files |
| Q-7 | Performance | 60 stock views per second | 4,623 with one instance (E5) |
| Q-8 | Performance | 10 orders per second | 538 (E4) |

**Where the load numbers come from.** A regional centre with 200 donations a day and 60 hospitals with 10 orders a day
each has 600 orders a day. Even if all came within one minute, that would be 10 per second. The stock page is different:
it refreshes every 3 seconds, so 60 hospitals with three open pages each cause 60 requests per second, all day long.

## 6. Rules

- Release needs two people. Nobody can release blood alone.
- The same rule is checked by the laboratory service and again by the database.
- A unit changes its status only in these ways:

```mermaid
stateDiagram-v2
    [*] --> QUARANTINE: collected
    QUARANTINE --> AVAILABLE: all tests negative
    QUARANTINE --> DISCARDED
    AVAILABLE --> RESERVED: order
    RESERVED --> AVAILABLE: order cancelled
    RESERVED --> ISSUED: dispatched
    AVAILABLE --> DISCARDED
    RESERVED --> DISCARDED
    ISSUED --> RECALLED: donor tested positive later
```

## 7. Assumptions

- The four mandatory tests follow the WHO fact sheet on blood safety (June 2026). The 56 days follow the 8 weeks of
  21 CFR 630.15.
- The shelf lives (red cells 42, platelets 5, plasma 365 days), the ages and the reserve of 20 are usual values and can
  be configured. They were not checked against a regulation.
- Platelets are matched like plasma. Real centres use more criteria.
- The load is assumed, as calculated in section 5.
- The demo uses SQLite and Python because they need no installation. **It is not for clinical use.**

## 8. Words

| Word | Meaning |
|---|---|
| Unit | one bag: red cells, platelets or plasma |
| Quarantine | stored, but not tested yet |
| Guard | the rules inside the database that no program can go around |
| Deferral | a person may not donate |
| Look-back | after a positive result, finding everything this person ever gave |
| Recall | calling back a unit that has already left the house |
| Vein to vein | the complete way of a unit from donor to patient |
