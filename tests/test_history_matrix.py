"""CLI regression tests for historical warehouse lot upgrades on synthetic data."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree


SOURCE = Path(__file__).resolve().parents[1] / "src"
PROJECT = "Lot ledger & offline inventory"
PRESERVE = "On-hand lots"
CONVERGE = "Route parity"
PROJECTION = "SELECT sku, lot, balance FROM lots"
PATHS = ((1, 2, 3, 5), (1, 4, 5), (1, 5), (3, 5))
SCRIPTS = {
    "schema.sql": (
        "CREATE TABLE lots(sku TEXT, lot INTEGER, balance, retained INTEGER, "
        "PRIMARY KEY(sku, lot)) WITHOUT ROWID;"
    ),
    "seed-v1.sql": (
        "INSERT INTO lots VALUES ('bolts', 1, 20, 20), ('bolts', 2, 0, 0), "
        "('gaskets', 1, 4, 4);"
    ),
    "seed-v3.sql": "INSERT INTO lots VALUES ('v3-only', 1, 7, 7);",
    "1-2.sql": "UPDATE lots SET balance = retained;",
    "2-3.sql": "UPDATE lots SET balance = retained;",
    "3-5.sql": "CREATE INDEX lots_by_balance ON lots(balance);",
    "1-4.sql": "CREATE INDEX lots_by_sku ON lots(sku);",
    "4-5.sql": "CREATE INDEX lots_by_balance ON lots(balance);",
    "1-5.sql": "CREATE INDEX lots_by_balance ON lots(balance);",
}


class HistoryMatrixTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / "lot project"
        self.project.mkdir()
        for name, sql in SCRIPTS.items():
            self.write(name, sql)
        self.manifest = self.project / "matrix.toml"
        self.configure()

    def write(self, name, data):
        (self.project / name).write_text(data, encoding="utf-8")

    def configure(self, *, preserve=True, converge=True, min_rows=1, origin=PROJECTION,
                  checkpoint=PROJECTION, target=PROJECTION):
        lines = ["format=1", "[project]", f"name={json.dumps(PROJECT)}", "target=5"]
        # Declaration order is intentionally not route order.
        for a, b in ((1, 5), (4, 5), (3, 5), (2, 3), (1, 4), (1, 2)):
            lines.extend(["[[migration]]", f"from={a}", f"to={b}", f'file="{a}-{b}.sql"'])
        for version in (1, 3):
            lines.extend(["[[fixture]]", f'name="released-v{version}"', f"version={version}",
                          'schema="schema.sql"', f'seed="seed-v{version}.sql"'])
        if preserve:
            lines.extend(["[[contract]]", f"name={json.dumps(PRESERVE)}", 'mode="preserve"',
                          'key=["sku","lot"]', f"min_rows={min_rows}", "[contract.queries]",
                          f'"1"={json.dumps(origin)}', f'"2"={json.dumps(checkpoint)}',
                          f'"3"={json.dumps(PROJECTION)}', f'"5"={json.dumps(target)}'])
        if converge:
            # v3 has only one path, so it cannot establish path parity. Keep a
            # preserve contract on it even in the convergence-only-at-v1 case.
            if not preserve:
                lines.extend([
                    "[[contract]]", 'name="v3 lot count"', 'mode="preserve"', "origins=[3]",
                    "[contract.queries]", '"3"="SELECT count(*) AS lots_count FROM lots"',
                    '"5"="SELECT count(*) AS lots_count FROM lots"',
                ])
            lines.extend(["[[contract]]", f"name={json.dumps(CONVERGE)}", 'mode="converge"',
                          'key=["sku","lot"]', "origins=[1]", "[contract.queries]",
                          f'"5"={json.dumps(target)}'])
        self.manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def cli(self, expected, command="check", output="json", *flags, hash_seed="101"):
        # Run from outside the project; every referenced SQL path must resolve
        # against the manifest, not the process's working directory.
        proc = subprocess.run(
            [sys.executable, "-m", "upgradebraid", command,
             str(self.manifest), "--format", output, *flags],
            cwd=self.root, capture_output=True, timeout=15,
            env={**os.environ, "PYTHONPATH": str(SOURCE), "PYTHONDONTWRITEBYTECODE": "1",
                 "PYTHONHASHSEED": hash_seed, "PYTHONIOENCODING": "utf-8"},
        )
        self.assertEqual(proc.returncode, expected, (proc.stdout, proc.stderr))
        self.assertEqual(proc.stderr, b"")
        return proc.stdout

    def test_multiple_origins_paths_and_route_local_checkpoints(self):
        plan = json.loads(self.cli(0, "plan"))
        plans = [r for fixture in plan["fixtures"] for r in fixture["routes"]]
        self.assertEqual(tuple(tuple(r["path"]) for r in plans), PATHS)
        self.assertEqual(
            [a["at"] for a in plans[0]["checks"] if a["contract"] == PRESERVE], [2, 3, 5],
        )
        self.assertEqual(
            [a["at"] for a in plans[1]["checks"] if a["contract"] == PRESERVE], [5],
        )
        self.assertEqual(
            [a["contract"] for a in plans[-1]["checks"]], [PRESERVE],
        )
        report = json.loads(self.cli(0))
        self.assertEqual(
            [c["reference_rows"] for f in report["fixtures"] for r in f["routes"]
             for c in r["checks"] if c["contract"] == PRESERVE],
            [3, 3, 3, 3, 3, 1],
        )
        self.assertEqual(report["coverage"]["passed"], 8)
        self.assertEqual(report["coverage"]["reached_target"], 4)
        selected = json.loads(self.cli(0, "check", "json", "--fixture", "released-v3"))
        self.assertEqual([f["name"] for f in selected["fixtures"]], ["released-v3"])
        self.assertEqual(selected["coverage"]["declared_fixtures"], 2)

    def test_first_checkpoint_mismatch_is_not_erased_by_later_recovery(self):
        self.write("1-2.sql", "UPDATE lots SET balance = NULL WHERE sku='bolts' AND lot=2;")
        report = json.loads(self.cli(1))
        route = report["fixtures"][0]["routes"][0]
        self.assertEqual([c["status"] for c in route["checks"]], ["fail", "pass", "pass", "reference"])
        first = route["checks"][0]
        self.assertEqual(first["version"], 2)
        self.assertEqual(first["window"], [1, 2])
        self.assertTrue(first["first_difference"])
        witness, = first["difference"]["samples"]
        self.assertEqual(witness["key"], {
            "sku": {"type": "text", "value": "bolts"}, "lot": {"type": "integer", "value": "2"},
        })
        self.assertEqual(witness["fields"]["balance"], {
            "before": {"type": "integer", "value": "0"}, "after": {"type": "null", "value": None},
        })
        self.assertEqual(route["completed_steps"], 3)
        self.assertEqual(report["coverage"]["reached_target"], 4)
        self.assertEqual(report["coverage"]["failed"], 1)
        self.assertIn(b"First observed change: 1 -> 2", self.cli(1, "check", "text"))

    def test_unequal_endpoint_uses_typed_evidence_from_both_contracts(self):
        self.write("1-5.sql", "UPDATE lots SET balance = CAST(balance AS TEXT) WHERE balance = 0;")
        report = json.loads(self.cli(1))
        default, alternate, shortcut = report["fixtures"][0]["routes"]
        self.assertEqual([x["status"] for x in (default, alternate, shortcut)], ["pass", "pass", "fail"])
        preserve, peer = shortcut["checks"]
        self.assertEqual(preserve["reference_path"], [1])
        self.assertEqual(peer["reference_path"], [1, 2, 3, 5])
        for item in (preserve, peer):
            witness, = item["difference"]["samples"]
            self.assertEqual(witness["fields"]["balance"], {
                "before": {"type": "integer", "value": "0"}, "after": {"type": "text", "value": "0"},
            })
        self.assertEqual(preserve["window"], [1, 5])

    def test_convergence_does_not_claim_preservation_if_every_route_is_wrong(self):
        for migration in ("3-5.sql", "4-5.sql", "1-5.sql"):
            self.write(migration, "UPDATE lots SET balance = -1;")
        report = json.loads(self.cli(1))
        v1 = report["fixtures"][0]
        for route in v1["routes"]:
            preserve, converge = route["checks"][-2:]
            self.assertEqual(preserve["status"], "fail")
            self.assertEqual(preserve["difference"]["changed"], 3)
            self.assertIn(converge["status"], ("reference", "pass"))
        self.configure(preserve=False)
        converge_only = json.loads(self.cli(0))
        self.assertEqual(converge_only["fixtures"][0]["status"], "pass")
        self.assertEqual(converge_only["coverage"]["failed"], 0)

    def test_runtime_sql_error_keeps_broken_and_unrun_evidence(self):
        self.write("2-3.sql", "SELECT * FROM missing_migration_table;")
        report = json.loads(self.cli(1))
        broken, alternate, shortcut = report["fixtures"][0]["routes"]
        issue, = broken["issues"]
        self.assertEqual(issue["phase"], "migration")
        self.assertIn("v2 -> v3", issue["message"])
        self.assertIn("missing_migration_table", issue["message"])
        self.assertEqual(broken["completed_steps"], 1)
        self.assertEqual([c["status"] for c in broken["checks"]], ["pass", "not_run", "not_run", "not_run"])
        for surviving in (alternate, shortcut):
            preserve, peer = surviving["checks"]
            self.assertEqual(preserve["status"], "pass")
            self.assertEqual(peer["status"], "not_run")
            self.assertIn("reference route observation unavailable", peer["reason"])
        self.assertEqual(report["coverage"]["reached_target"], 3)
        self.assertEqual(report["status"], "fail")

    def test_origin_query_error_and_unintentionally_empty_reference_cannot_pass(self):
        for origin, diagnostic in (
            ("SELECT x FROM missing_origin_table", "missing_origin_table"),
            (PROJECTION + " WHERE 0", "min_rows requires 1"),
        ):
            with self.subTest(origin=origin):
                self.configure(origin=origin)
                report = json.loads(self.cli(2))
                v1 = report["fixtures"][0]
                self.assertEqual(v1["status"], "incomplete")
                origin_error, = v1["issues"]
                self.assertEqual(origin_error["phase"], "origin")
                self.assertIn(diagnostic, origin_error["message"])
                for route in v1["routes"]:
                    self.assertTrue(all(
                        c["status"] == "not_run" for c in route["checks"] if c["mode"] == "preserve"
                    ))
                self.assertEqual(report["coverage"]["reached_target"], 4)

    def test_empty_reference_can_be_deliberate(self):
        self.configure(converge=False, min_rows=0)
        self.write("seed-v1.sql", "SELECT 1;")
        report = json.loads(self.cli(0))
        checks = [c for r in report["fixtures"][0]["routes"] for c in r["checks"]]
        self.assertTrue(checks)
        self.assertTrue(all(c["reference_rows"] == 0 for c in checks))

    def test_reports_repeat_byte_for_byte_and_agree_on_failure(self):
        self.write("1-2.sql", "UPDATE lots SET balance = NULL WHERE balance = 0;")
        first_json = self.cli(1)
        self.assertEqual(first_json, self.cli(1, hash_seed="919"))
        first_junit = self.cli(1, "check", "junit")
        self.assertEqual(first_junit, self.cli(1, "check", "junit", hash_seed="919"))
        report = json.loads(first_json)
        suite = ElementTree.fromstring(first_junit)
        self.assertEqual(suite.get("name"), PROJECT)
        self.assertEqual(int(suite.get("tests")), report["coverage"]["planned_comparisons"])
        self.assertEqual(int(suite.get("failures")), report["coverage"]["failed"])
        self.assertEqual(suite.get("errors"), "0")
        self.assertEqual(suite.get("skipped"), "0")
        failed_case, = [case for case in suite if case.find("failure") is not None]
        self.assertEqual(failed_case.get("classname"), "released-v1")
        witness = json.loads(failed_case.findtext("failure"))
        self.assertEqual(witness["window"], [1, 2])
        self.assertTrue(witness["first_difference"])

    def test_unavailable_converge_reference_reports_incomplete(self):
        self.configure(target=PROJECTION + " WHERE 0")
        report = json.loads(self.cli(1))
        # Preserve has negative evidence; convergence explicitly lacks a reference.
        reference = report["fixtures"][0]["routes"][0]["checks"][-1]
        self.assertEqual(reference["status"], "incomplete")
        self.assertIn("min_rows requires 1", reference["reason"])
        suite = ElementTree.fromstring(self.cli(1, "check", "junit"))
        self.assertEqual(suite.get("errors"), "1")
        self.assertEqual(suite.get("skipped"), "2")


if __name__ == "__main__":
    unittest.main()
