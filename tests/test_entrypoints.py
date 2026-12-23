"""Exercise failure modes through the CLI and through a self-contained archive."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "listen-later"


class EntryPointTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.project = self.work / "nested project"
        shutil.copytree(EXAMPLE, self.project)
        self.env = {**os.environ, "PYTHONPATH": str(ROOT / "src"),
                    "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}

    def module(self, *args):
        return subprocess.run([sys.executable, "-m", "upgradebraid", *map(str, args)],
                              cwd=self.work, env=self.env, capture_output=True, text=True,
                              timeout=30, check=False)

    def test_help_version_and_usage(self):
        self.assertIn("compare", self.module("--help").stdout.lower())
        self.assertRegex(self.module("--version").stdout, r"upgradebraid \d+\.\d+\.\d+")
        bad = self.module("check", self.project / "fixed.toml", "--max-rows", "not-an-int")
        self.assertEqual(bad.returncode, 2)
        self.assertNotIn("Traceback", bad.stderr)

    def test_plan_does_not_execute_fixture(self):
        (self.project / "seeds" / "ordinary.sql").write_text(
            "INSERT INTO missing_table VALUES (1);", encoding="utf-8")
        manifest = self.project / "fixed.toml"
        self.assertEqual(self.module("plan", manifest).returncode, 0)
        failed = self.module("check", manifest, "--format", "json")
        self.assertEqual(failed.returncode, 2, failed.stdout)
        fixture = json.loads(failed.stdout)["fixtures"][1]
        self.assertEqual(fixture["issues"][0]["phase"], "fixture")
        self.assertTrue(all(c["status"] == "not_run" for r in fixture["routes"] for c in r["checks"]))

    def test_unknown_fixture_and_full_route_cap_have_structured_errors(self):
        for args in (("--fixture", "not-a-fixture"),
                     ("--fixture", "v2-install", "--max-routes", "1")):
            with self.subTest(args=args):
                res = self.module("check", self.project / "fixed.toml", *args, "--format", "json")
                self.assertEqual(res.returncode, 2)
                self.assertEqual(json.loads(res.stdout)["kind"], "error")
                self.assertEqual(res.stderr, "")
        junit = self.module("check", self.project / "none.toml", "--format", "junit")
        self.assertEqual(junit.returncode, 2)
        self.assertEqual(ElementTree.fromstring(junit.stdout).get("errors"), "1")

    def test_samples_zero_does_not_hide_failures_or_cell_counts(self):
        res = self.module("check", self.project / "broken.toml", "--format", "json", "--samples", "0")
        self.assertEqual(res.returncode, 1)
        data = json.loads(res.stdout)
        self.assertEqual(data["coverage"]["failed"], 2)
        diff = data["fixtures"][0]["routes"][1]["checks"][0]["difference"]
        self.assertEqual((diff["changed"], diff["samples"]), (1, []))

    def test_unsupported_transaction_policy_is_incomplete_not_a_data_loss_claim(self):
        (self.project / "migrations" / "1-3-fixed.sql").write_text(
            "BEGIN; SELECT 1; COMMIT;", encoding="utf-8")
        res = self.module("check", self.project / "fixed.toml", "--format", "json")
        self.assertEqual(res.returncode, 2, res.stdout)
        data = json.loads(res.stdout)
        self.assertEqual(data["coverage"]["reached_target"], 3)
        issue = data["fixtures"][0]["routes"][1]["issues"][0]
        self.assertEqual((issue["phase"], issue["status"]), ("migration", "incomplete"))
        self.assertIn("transactions", issue["message"])

    def test_blocked_reference_is_not_counted_as_observed(self):
        (self.project / "migrations" / "1-2.sql").write_text("SELECT * FROM nope;", encoding="utf-8")
        res = self.module("check", self.project / "fixed.toml", "--format", "json")
        self.assertEqual(res.returncode, 1)
        coverage = json.loads(res.stdout)["coverage"]
        self.assertEqual((coverage["planned_references"], coverage["reference_observations"]), (2, 0))
        self.assertGreater(coverage["not_run"], 0)

    def test_ignored_legacy_text_returning_does_not_break_known_byte_contract(self):
        app = self.work / "legacy"
        app.mkdir()
        (app / "schema.sql").write_text("CREATE TABLE records(id INTEGER PRIMARY KEY, payload TEXT);",
                                        encoding="utf-8")
        (app / "seed.sql").write_text(
            "INSERT INTO records VALUES (1, CAST(X'80' AS TEXT)), (2, 'café');", encoding="utf-8")
        (app / "step.sql").write_text(
            "UPDATE records SET payload=payload RETURNING payload;", encoding="utf-8")
        m = app / "case.toml"
        text = """format=1
[project]
name="Legacy bytes"
target=2
[[fixture]]
name="mixed"
version=1
schema="schema.sql"
seed="seed.sql"
[[migration]]
from=1
to=2
file="step.sql"
[[contract]]
name="retained"
mode="preserve"
key=["id"]
[contract.queries]
"1"="SELECT id, hex(payload) AS value FROM records"
"2"="SELECT id, hex(payload) AS value FROM records"
"""
        m.write_text(text, encoding="utf-8")
        good = self.module("check", m, "--format", "json")
        self.assertEqual((good.returncode, good.stderr), (0, ""))
        outcome = json.loads(good.stdout)
        self.assertEqual(outcome["coverage"]["passed"], 1)
        self.assertEqual(outcome["fixtures"][0]["routes"][0]["checks"][0]["reference_rows"], 2)
        # Observing invalid data as TEXT must not be silently coerced to bytes.
        m.write_text(text.replace("hex(payload)", "payload"), encoding="utf-8")
        invalid = self.module("check", m, "--format", "json")
        self.assertEqual((invalid.returncode, invalid.stderr), (2, ""))
        outcome = json.loads(invalid.stdout)
        self.assertEqual(outcome["status"], "incomplete")
        self.assertEqual(outcome["coverage"]["passed"], 0)
        self.assertEqual(outcome["fixtures"][0]["issues"][0]["phase"], "origin")

    def test_portable_archive_reproduces_module_without_site_packages(self):
        artifact = self.work / "upgradebraid.pyz"
        # Some documented standalone Python launchers need PYTHONHOME to
        # locate their standard library. Both modes must still prove the
        # project cannot be imported before opening the archive.
        clean = self.env.copy()
        clean.pop("PYTHONPATH", None)
        probe_code = ("import importlib.util, sys; "
                      "assert sys.flags.no_site and sys.flags.safe_path; "
                      "assert importlib.util.find_spec('upgradebraid') is None")
        flags = ["-I", "-S"]
        probe = subprocess.run([sys.executable, *flags, "-c", probe_code], cwd=self.work,
                               env=clean, capture_output=True, timeout=15)
        if probe.returncode and clean.get("PYTHONHOME"):
            flags = ["-s", "-S", "-P"]  # Preserve only the runtime's own stdlib location.
            probe = subprocess.run([sys.executable, *flags, "-c", probe_code], cwd=self.work,
                                   env=clean, capture_output=True, timeout=15)
        self.assertEqual(probe.returncode, 0, probe.stderr)
        build = [sys.executable, *flags, str(ROOT / "tools" / "build_portable.py"),
                 "--output", str(artifact)]
        subprocess.run(build, cwd=self.work, env=clean, check=True, capture_output=True, timeout=20)
        first = artifact.read_bytes()
        subprocess.run(build, cwd=self.work, env=clean, check=True, capture_output=True, timeout=20)
        self.assertEqual(artifact.read_bytes(), first)
        for name, code in (("fixed", 0), ("broken", 1)):
            command = ["check", str(self.project / (name + ".toml")), "--format", "json"]
            res = subprocess.run([sys.executable, *flags, str(artifact), *command], cwd=self.work, env=clean,
                                 text=True, capture_output=True, check=False, timeout=20)
            self.assertEqual(res.returncode, code, res.stderr)
            self.assertEqual(res.stdout, self.module(*command).stdout)


if __name__ == "__main__":
    unittest.main()
