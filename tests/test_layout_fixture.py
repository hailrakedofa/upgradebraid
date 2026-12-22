import shutil
import tempfile
import unittest
from pathlib import Path

from tools.verify_layout import EXAMPLE, MIGRATIONS, run_cli, verify_cli, verify_oracle


class PickTicketFixtureTests(unittest.TestCase):
    def test_independent_sqlite_oracle(self):
        verify_oracle()

    def test_imported_and_explicit_graphs_match_except_provenance(self):
        verify_cli()

    def test_broken_reports_typed_identity_missing_row_and_one_missing_occurrence(self):
        report = run_cli(EXAMPLE / "broken.toml", "check", 1)
        loaded, empty = report["fixtures"]
        sequential, shortcut = loaded["routes"]
        self.assertEqual(sequential["path"], [1, 2, 3])
        self.assertEqual(shortcut["path"], [1, 3])
        self.assertEqual(report["coverage"]["failed"], 2)
        preserve, converge = shortcut["checks"]
        self.assertEqual(converge["reference_path"], [1, 2, 3])
        self.assertEqual(converge["reference_rows"], 4)
        row, = preserve["difference"]["samples"]
        self.assertEqual(row["key"], {
            "ticket": {"type": "text", "value": "M-14"},
            "slot": {"type": "integer", "value": "3"},
        })
        self.assertEqual(row["kind"], "missing")
        self.assertEqual(row["row"]["note"], {"type": "text", "value": "reserve"})
        bag, = converge["difference"]["samples"]
        self.assertEqual(bag, {"kind": "missing", "multiplicity": 1,
                               "row": {"ticket": {"type": "text", "value": "M-14"},
                                       "sku": {"type": "text", "value": "blue-tape"}}})
        self.assertEqual(empty["status"], "pass")
        self.assertTrue(all(item["reference_rows"] == 0 for route in empty["routes"] for item in route["checks"]))

    def test_edited_native_sqm_breaks_sequential_route_without_copying_at_runtime(self):
        with tempfile.TemporaryDirectory() as temp:
            fixture = Path(temp) / "ticket"
            shutil.copytree(EXAMPLE, fixture)
            manifest = fixture / "fixed.toml"
            self.assertEqual(run_cli(manifest, "check", 0)["status"], "pass")
            with (fixture / MIGRATIONS / "1.sqm").open("a", encoding="utf-8") as f:
                f.write("\nDELETE FROM draft_line WHERE ticket_id = 'M-14' AND slot_no = 3;\n")
            report = run_cli(manifest, "check", 1)
            sequential, shortcut = report["fixtures"][0]["routes"]
            self.assertEqual(sequential["checks"][0]["version"], 2)
            self.assertEqual(sequential["checks"][0]["difference"]["missing"], 1)
            self.assertEqual(shortcut["checks"][0]["status"], "pass")
            self.assertEqual(shortcut["checks"][1]["difference"]["extra"], 1)

    def test_target_bounds_future_sqm_even_if_sql_would_not_be_run(self):
        with tempfile.TemporaryDirectory() as temp:
            fixture = Path(temp) / "ticket"
            shutil.copytree(EXAMPLE, fixture)
            (fixture / MIGRATIONS / "3.sqm").write_text("SELECT 1;", encoding="utf-8")
            for command in ("plan", "check"):
                report = run_cli(fixture / "fixed.toml", command, 2)
                self.assertEqual(report["phase"], "configuration")
                self.assertIn("3.sqm", report["message"])
                self.assertIn("at or beyond target 3", report["message"])


if __name__ == "__main__":
    unittest.main()
