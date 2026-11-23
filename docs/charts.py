"""The diagrams and charts of this project. Charts read bench.json, nothing is typed in."""
import json
from pathlib import Path

from figures import Svg, hbars

ROOT = Path(__file__).resolve().parents[1]
B = json.loads((ROOT / "bench.json").read_text())
K, M, L, FOG, R, RL, G = "#231a1c", "#6b5f61", "#ddd4d3", "#f7f2f1", "#9b1528", "#f6dfe1", "#c9bdbb"


def topology():
    s = Svg(1000, 520, "Topology")
    for x, n, w in ((60, "Donors", 120), (470, "Staff", 120), (800, "Hospitals", 130)):
        s.box(x, 0, w, 40, n, "#fff", M, 16, r=20)
    s.box(20, 80, 200, 46, "Donor gateway", "#fff").box(300, 80, 460, 46, "Staff gateway", "#fff").box(790, 80, 190, 46, "Hospital gateway", "#fff")
    for x in (120, 530, 865):
        s.line(x, 40, x, 80, K)
    xs = {"Appointments": 40, "Donation": 270, "Laboratory": 440, "Stock": 610, "Orders": 800}
    for n, x in xs.items():
        s.box(x, 190, 160, 58, n, K, K, 17, "#fff", 600)
    s.rect(618, 196, 160, 58, "none", K, 3, sw=1.2)
    s.line(120, 126, 120, 190, K)
    s.path("M320 126 V150 H175 V190", K)
    for x in (350, 520, 690):
        s.line(x, 126, x, 190, K)
    s.path("M740 126 V158 H850 V190", K)
    s.path("M830 126 V172 H730 V190", K).line(910, 126, 910, 190, K)
    s.db(45, 380, 150, 100, "Public DB", "#fff")
    s.line(120, 248, 120, 380, K, both=True)
    s.rect(330, 345, 590, 165, RL, R, 6, sw=3)
    s.text(345, 425, "the guard:\n11 triggers,\nvalid for\neveryone\nwho writes", 15, R, "start", 600)
    s.db(500, 385, 250, 112, "Clinical DB\ndonors, results, units, orders", "#fff")
    for x, t in ((350, 560), (520, 600), (690, 655), (880, 700)):
        s.line(x, 248, t, 384, K, both=True)
    s.line(245, 160, 245, 520, M, 1.5, False, dash="7 6")
    s.text(238, 300, "no connection", 14, M, "end")
    return s.out()


def journey():
    s = Svg(1000, 330, "The way of one unit")
    steps = [("Collected", "Donation", False), ("Results\nentered", "first person", False), ("Confirmed,\ntyped again", "second person", False),
             ("Guard checks", "database", True), ("Available", "Stock", False), ("Reserved", "Orders", False), ("Guard checks", "database", True),
             ("Dispatched", "Orders", False)]
    for i, (a, b, g) in enumerate(steps):
        x = 5 + i * 125
        s.rect(x, 60, 112, 76, R if g else "#fff", R if g else K, 4, sw=2)
        s.text(x + 56, 88, a, 14.5, "#fff" if g else K, weight=600).text(x + 56, 121, b, 13, "#f6dfe1" if g else M)
        if i < 7:
            s.line(x + 112, 98, x + 125, 98, K)
    s.text(190, 34, "quarantine", 15, R, weight=600).line(5, 46, 367, 46, R, 2, False)
    s.text(690, 34, "usable", 15, K, weight=600).line(505, 46, 992, 46, K, 2, False)
    s.path("M311 136 V190 H180", R).box(20, 165, 160, 56, "any test positive", "#f6dfe1", R, 15)
    s.line(100, 221, 100, 258, R)
    for i, t in enumerate(("donor deferred", "quarantine, store and\nreserved: discarded", "issued units:\nrecalled", "orders: need\nreplacement")):
        s.box(20 + i * 180, 258, 165, 60, t, "#fff", R, 14.5)
        if i:
            s.line(20 + i * 180 - 15, 288, 20 + i * 180, 288, R, arrow=False)
    s.text(870, 288, "all in one transaction,\ncompletely or not at all", 15, R, weight=600)
    return s.out()


def states():
    s = Svg(1000, 235, "States of a unit")

    def n(x, y, t, f="#fff", c=K):
        s.box(x, y, 140, 44, t, f, c, 14.5, K, 600, 22, sw=2)
    n(90, 60, "QUARANTINE", RL, R); n(370, 60, "AVAILABLE"); n(620, 60, "RESERVED"); n(850, 60, "ISSUED"); n(370, 180, "DISCARDED", G); n(850, 180, "RECALLED", G)
    s.line(10, 82, 88, 82, K).line(230, 82, 368, 82, R, 3).text(299, 62, "4 tests negative,", 13, R).text(299, 102, "2 people, group", 13, R)
    s.line(510, 73, 618, 73, K).text(564, 60, "order", 13, M).line(620, 92, 512, 92, K).text(564, 108, "cancelled", 13, M)
    s.line(760, 82, 848, 82, R, 3).text(804, 62, "not expired", 13, R)
    s.line(440, 104, 440, 178, K).path("M160 104 V202 H368", K).path("M690 104 V202 H512", K).line(920, 104, 920, 178, K)
    s.text(600, 220, "expired, damaged or recalled", 13, M).text(910, 140, "donor positive later", 13, M, "end")
    return s.out()


def partitions():
    s = Svg(1000, 300, "Who writes which table")
    s.rect(0, 0, 200, 300, FOG, L, 4, sw=2).text(100, 22, "Public DB", 16, weight=600)
    s.box(20, 45, 160, 44, "Appointments", K, K, 15, "#fff").box(20, 130, 160, 38, "slot").box(20, 178, 160, 38, "booking").line(100, 89, 100, 130, K)
    s.rect(230, 0, 770, 300, FOG, L, 4, sw=2).text(615, 22, "Clinical DB", 16, weight=600)
    cols = (("Donation", ("donor", "donation")), ("Laboratory", ("result", "deferral", "recall")), ("Stock", ("discard",)), ("Orders", ("orders", "allocation")))
    for i, (n, ts) in enumerate(cols):
        x = 250 + i * 150
        s.box(x, 45, 135, 44, n, K, K, 15, "#fff")
        for j, t in enumerate(ts):
            s.box(x, 130 + j * 48, 135, 38, t)
        s.line(x + 67, 89, x + 67, 130, K)
    s.rect(858, 45, 128, 240, RL, R, 4, sw=2).text(922, 68, "common", 15, R, weight=600)
    s.box(870, 130, 104, 38, "unit", "#fff", R).box(870, 178, 104, 38, "unit_log", "#fff", R).text(922, 252, "the only two\nshared tables", 13.5, R)
    return s.out()


def chart_guard():
    e = B["e2"]
    return hbars("Unsafe units that became usable", [("Without the guard", e["without_guard"]["became_usable"], False),
                 ("With the guard", e["with_guard"]["became_usable"], True)], "of 225", 240)


def chart_race():
    e = B["e1"]
    return hbars("Units promised twice", [("Look first, then write", e["look_then_write"]["promised_twice"], False),
                 ("The same, but the guard is on", e["look_then_write_guard"]["promised_twice"], True),
                 ("Conditional update", e["conditional_update"]["promised_twice"], True)], "double promises", 270)


def chart_parts():
    e = B["e4"]["with_guard"]
    return hbars("Where the time of an order goes", [("Search for units", e["search_ms"], False), ("Reserve 10 units, with guard", e["write_ms"], False),
                 ("Commit: wait for the disk", e["commit_ms"], True)], "ms", 290)


def chart_batch():
    e = B["e4"]
    return hbars("Orders per second", [("Each order its own commit", e["batch_1"]["orders_per_s"], False), ("20 orders share a commit, with pause", e["batch_20_pause"]["orders_per_s"], True),
                 ("80 orders share a commit", e["batch_80"]["orders_per_s"], False)], "/s", 320)


def chart_levels():
    e = B["e5"]
    name = lambda n: f"{n} instance{'s' if n > 1 else ''}"
    return hbars("Stock views per second", [(f"{name(n)}, {w}", e[f"{k} {n}"], k == "cached")
                 for k, w in (("computed", "counted each time"), ("cached", "kept for a second")) for n in (1, 2, 4)], "/s", 310)


ALL = {f.__name__: f for f in (topology, journey, states, partitions, chart_guard, chart_race, chart_parts, chart_batch, chart_levels)}
