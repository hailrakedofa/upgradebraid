"""Applied SQL and the resulting data are distinct pieces of evidence."""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from upgradebraid import check, describe_plan, load_manifest

SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "pick-ticket"
MIGRATIONS = Path("src/commonMain/sqldelight/migrations")


class SourceEvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "app"
        shutil.copytree(SAMPLE, self.root)

    def test_each_step_traces_back_to_exact_loaded_bytes_not_outcome_guess(self):
        path = self.root / "broken.toml"
        manifest = load_manifest(path)
        plan = describe_plan(manifest)
        report = check(manifest).to_dict()
        self.assertEqual(plan["input_layout"], report["input_layout"])
        for pf, rf in zip(plan["fixtures"], report["fixtures"], strict=True):
            for pr, rr in zip(pf["routes"], rf["routes"], strict=True):
                for intended, actual in zip(pr["steps"], rr["steps"], strict=True):
                    self.assertEqual({k: v for k, v in actual.items() if k != "outcome"}, intended)
                    self.assertEqual(actual["outcome"], "applied")  # Even the semantically bad shortcut.
                    file = self.root / intended["file"]
                    self.assertEqual(intended["sha256"], hashlib.sha256(file.read_bytes()).hexdigest())
                    self.assertEqual(intended["provider"], "sqldelight" if file.suffix == ".sqm" else "explicit")
        self.assertEqual(report["status"], "fail")
        self.assertNotIn(str(self.root), json.dumps(report))

    def test_plan_freezes_file_content_and_fingerprint_together(self):
        p = self.root / MIGRATIONS / "1.sqm"
        before = load_manifest(self.root / "fixed.toml")
        old = describe_plan(before)["fixtures"][0]["routes"][0]["steps"][0]
        p.write_bytes(b"\xef\xbb\xbf-- source revision\r\n" + p.read_bytes())
        after = load_manifest(self.root / "fixed.toml")
        new = describe_plan(after)["fixtures"][0]["routes"][0]["steps"][0]
        self.assertNotEqual(old["sha256"], new["sha256"])
        self.assertEqual(new["sha256"], hashlib.sha256(p.read_bytes()).hexdigest())
        self.assertEqual(check(before).to_dict()["fixtures"][0]["routes"][0]["steps"][0]["sha256"],
                         old["sha256"])
        self.assertEqual(check(after).exit_code, 0)

    def test_execution_stops_are_not_reported_as_applied(self):
        p = self.root / MIGRATIONS / "1.sqm"
        for body, status in (("SELECT * FROM absent_table;", "failed"),
                             ("BEGIN; SELECT 1; COMMIT;", "incomplete")):
            with self.subTest(status=status):
                p.write_text(body, encoding="utf-8")
                data = check(load_manifest(self.root / "fixed.toml")).to_dict()
                route = data["fixtures"][0]["routes"][0]
                self.assertEqual([s["outcome"] for s in route["steps"]], [status, "not_run"])
                self.assertEqual(route["completed_steps"], 0)
        (self.root / "db-tests" / "double-pick.sql").write_text("SELECT * FROM nope;", encoding="utf-8")
        blocked = check(load_manifest(self.root / "fixed.toml")).to_dict()["fixtures"][0]["routes"]
        self.assertTrue(all(s["outcome"] == "not_run" for r in blocked for s in r["steps"]))


if __name__ == "__main__":
    unittest.main()
