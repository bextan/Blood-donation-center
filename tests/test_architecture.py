"""Fitness functions: the decisions in ADR.md, checked automatically."""
import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "crossmatch"
CLINICAL = {p.stem: p for p in (CODE / "clinical").glob("*.py") if p.stem not in ("common", "__init__")}
PUBLIC = {p.stem: p for p in (CODE / "public").glob("*.py") if p.stem != "__init__"}
SERVICES = {**CLINICAL, **PUBLIC}
OWNER = {"unit": "common", "unit_log": "common", "donor": "donation", "donation": "donation", "result": "laboratory",
         "deferral": "laboratory", "recall": "laboratory", "discard": "stock", "orders": "orders",
         "allocation": "orders", "slot": "appointments", "booking": "appointments"}


def text(path: Path) -> str:
    return path.read_text("utf-8")


def imports(path: Path) -> set[str]:
    package = path.relative_to(ROOT).with_suffix("").parts[:-1]
    found = set()
    for node in ast.walk(ast.parse(text(path))):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = ".".join(package[:len(package) - node.level + 1]) if node.level else ""
            module = ".".join(x for x in (base, node.module) if x)
            found |= {module} | {f"{module}.{a.name}" for a in node.names}
    return found


class Structure(unittest.TestCase):
    def test_f1_services_do_not_call_or_import_each_other(self):           # ADR-3
        for name, path in SERVICES.items():
            found = imports(path)
            self.assertFalse([i for i in found if re.match(r"http|urllib|socket|crossmatch\.(client|gateway)", i)], name)
            others = {f"crossmatch.{side}.{o}" for side in ("clinical", "public") for o in SERVICES if o != name}
            self.assertFalse(found & others, name)

    def test_f2_public_service_cannot_reach_medical_data(self):            # ADR-3
        for path in PUBLIC.values():
            self.assertNotIn("clinical", text(path))
            self.assertFalse([i for i in imports(path) if "clinical" in i])
        for path in [*CLINICAL.values(), CODE / "clinical" / "common.py"]:
            self.assertNotIn('"public"', text(path))

    def test_f3_every_table_has_one_writer(self):                          # ADR-2
        write = re.compile(r"(?:INSERT (?:OR \w+ )?INTO|UPDATE|DELETE FROM) (\w+)[ (]")
        for path in [*SERVICES.values(), CODE / "clinical" / "common.py"]:
            for table in write.findall(text(path)):
                if table != "OF":                                          # "UPDATE OF" belongs to a trigger
                    self.assertEqual(OWNER.get(table), path.stem, f"{path.name} writes {table}")

    def test_f4_only_two_clinical_tables_are_shared(self):                 # ADR-2
        self.assertEqual(sorted(t for t, o in OWNER.items() if o == "common"), ["unit", "unit_log"])
        created = {t: p.stem for p in [*SERVICES.values(), CODE / "clinical" / "common.py"]
                   for t in re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", text(p))}
        self.assertEqual(created, OWNER)

    def test_f5_unit_status_changes_in_one_place(self):                    # ADR-4
        self.assertEqual([p.stem for p in CODE.rglob("*.py") if "UPDATE unit SET status" in text(p)], ["common"])

    def test_f6_guard_is_installed_and_complete(self):                     # ADR-4
        from crossmatch.clinical import common
        self.assertEqual(len(re.findall(r"CREATE TRIGGER IF NOT EXISTS guard_\w+", common.GUARD)), 11)
        self.assertIn("common.GUARD", text(CODE / "launcher.py"))
        for path in SERVICES.values():
            self.assertNotRegex(text(path), r"DROP TRIGGER|PRAGMA")

    def test_f7_hospital_side_knows_nothing_about_donors(self):            # ADR-8
        for word in ("donor", "born", "contact"):
            self.assertNotIn(word, text(CODE / "clinical" / "orders.py"))
            self.assertNotIn(word, text(CODE / "pages" / "hospitals.html"))

    def test_f8_allocation_never_uses_the_cache(self):                     # ADR-6
        self.assertNotIn("levels", text(CODE / "clinical" / "orders.py"))

    def test_f9_number_of_services_fits_the_style(self):                   # ADR-1
        self.assertEqual(len(SERVICES), 5)


class Documents(unittest.TestCase):
    def test_f10_every_adr_is_complete(self):
        records = re.split(r"^## ADR-", text(ROOT / "ADR.md"), flags=re.M)[1:]
        self.assertEqual([int(r.split(".")[0]) for r in records], list(range(1, len(records) + 1)))
        for record in records:
            for part in ("Status", "Context", "Decision", "Alternatives", "Consequences", "Check"):
                self.assertIn(f"**{part}", record, record[:40])

    def test_f11_every_built_requirement_has_a_test(self):
        srs = text(ROOT / "SRS.md")
        declared = set(re.findall(r"\*\*(FR-\d+)\*\*", srs))
        planned = set(re.findall(r"\*\*(FR-\d+)\*\* \(planned\)", srs))
        tested = set(re.findall(r"# (FR-\d+)", text(ROOT / "tests" / "test_services.py")))
        self.assertEqual(declared - planned, tested)


if __name__ == "__main__":
    unittest.main()
