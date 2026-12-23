import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from upgradebraid import ConfigError, RevisionCase, RevisionProjection, load_revision_case

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "import-ledger"
VALID = (EXAMPLE / "case.toml").read_text(encoding="utf-8")


class CaseFormat(unittest.TestCase):
    def test_case_is_a_separate_immutable_contract(self):
        columns = ["k", "v"]
        keys = ["k"]
        p = RevisionProjection("values", "SELECT k,v FROM t", columns, keys)
        items = [p]
        c = RevisionCase("case", 3, items)
        columns.clear()
        keys.clear()
        items.clear()
        self.assertEqual((c.projections[0].columns, c.projections[0].key), (("k", "v"), ("k",)))

    def test_rejects_invalid_values_through_library_entrypoint(self):
        for cols, key in [([], []), ("id", []), (["id", "id"], []), (["id"], ["ID"]),
                          (["id"], ["id", "id"]), ([" id"], []), ([3], [])]:
            with self.subTest(cols=cols, key=key), self.assertRaises(ConfigError):
                RevisionProjection("view", "SELECT 1", cols, key)
        p = RevisionProjection("view", "SELECT 1", ("a",))
        for target, items in [(1, [p]), (True, [p]), (2, []), (2, [p, p]), (2, ["bad"])]:
            with self.subTest(target=target, items=items), self.assertRaises(ConfigError):
                RevisionCase("case", target, items)

    def test_rejects_toml_typos_duplicates_and_oversize(self):
        variants = [
            VALID.replace("format = 1", "format = 2"),
            VALID.replace("[case]", "incorrect_header = true\n[case]"),
            VALID.replace('key = ["source"]', 'keys = ["source"]'),
            VALID.replace('columns = ["source", "run_id"]', ''),
            VALID.replace('key = ["source"]', 'key=["source"]\nmin_rows = false'),
            VALID + "\n[[projection]]\nname='last successful run per source'\nsql='SELECT 1'\ncolumns=['a']",
            "nested = [1," * 100, "a" * (256 * 1024 + 1),
        ]
        with TemporaryDirectory() as td:
            here = Path(td) / "case.toml"
            for text in variants:
                here.write_text(text, encoding="utf-8")
                with self.subTest(text=text[:100]), self.assertRaises(ConfigError):
                    load_revision_case(here)
            here.write_bytes(b"\xff\xfe")
            with self.assertRaises(ConfigError):
                load_revision_case(here)


class CLI(unittest.TestCase):
    def run_cli(self, result="candidate", flags=(), format="json", case="case.toml"):
        args = [sys.executable, "-B", "-m", "upgradebraid", "compare-revisions",
                str(EXAMPLE / case), "--baseline", str(EXAMPLE / "baseline.toml"),
                "--candidate", str(EXAMPLE / (result + ".toml")), "--format", format, *flags]
        with TemporaryDirectory() as unrelated:
            return subprocess.run(args, env={**os.environ, "PYTHONPATH": str(ROOT / "src"),
                                             "PYTHONIOENCODING": "ascii"},
                                  cwd=unrelated, capture_output=True, timeout=20)

    def test_json_exit_codes_and_counts(self):
        for name, flags, status, code in [
            ("candidate", ("--samples", "0"), "different", 1),
            ("corrected", (), "equal", 0),
            ("baseline", ("--max-rows", "1"), "incomplete", 2),
            ("baseline", ("--step-budget", "1"), "incomplete", 2),
        ]:
            with self.subTest(name=name, flags=flags):
                p = self.run_cli(name, flags)
                self.assertEqual((p.returncode, p.stderr), (code, b""))
                d = json.loads(p.stdout)
                self.assertEqual((d["kind"], d["status"], d["coverage"]["observations"]),
                                 ("revision_comparison", status, 3))
                self.assertEqual(len(d["projections"][0]["sql_sha256"]), 64)

    def test_text_shows_the_actual_change_and_keeps_a_nonzero_exit(self):
        p = self.run_cli(format="text")
        self.assertEqual(p.returncode, 1)
        self.assertIn(b"integer 12 -> integer 91", p.stdout)
        self.assertIn(b"late-history: DIFFERENT", p.stdout)

    def test_parse_error_and_invalid_limits_are_structured_configuration_errors(self):
        for kw in [{"case": "missing.toml"}, {"flags": ("--samples", "101")}]:
            with self.subTest(kw=kw):
                p = self.run_cli(**kw)
                self.assertEqual((p.returncode, p.stderr), (2, b""))
                self.assertEqual(json.loads(p.stdout)["status"], "incomplete")

    def test_independent_sqlite_oracle_includes_previously_unseen_histories(self):
        p = subprocess.run([sys.executable, "-B", str(ROOT / "tools" / "verify_revisions.py")],
                           capture_output=True, timeout=20)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(b"12 -> 91 -> 12", p.stdout)
