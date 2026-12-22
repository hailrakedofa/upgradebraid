"""Optional JSON Schema conformance checks; no runtime dependency."""
from __future__ import annotations

import copy
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest

from upgradebraid.compare import capture, compare

try:
    from jsonschema import Draft202012Validator
except ImportError:
    Draft202012Validator = None


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "examples" / "listen-later"
SCHEMA = json.loads((ROOT / "docs" / "report-v1.schema.json").read_text(encoding="utf-8"))


def cli(command, manifest, *args):
    result = subprocess.run(
        [sys.executable, "-B", "-m", "upgradebraid", command, str(SAMPLE / manifest),
         "--format", "json", *args],
        cwd=ROOT, capture_output=True, text=True, check=False, timeout=20,
    )
    if result.stderr:
        raise AssertionError(result.stderr)
    return result.returncode, json.loads(result.stdout)


class ReportInvariantTests(unittest.TestCase):
    def test_real_cli_envelopes(self):
        for manifest, args, exit_code, kind, status in (
            ("fixed.toml", [], 0, "check", "pass"),
            ("broken.toml", [], 1, "check", "fail"),
            ("fixed.toml", ["--max-rows", "1"], 2, "check", "incomplete"),
            ("gone.toml", [], 2, "error", "incomplete"),
        ):
            with self.subTest(manifest=manifest, args=args):
                actual_code, data = cli("check", manifest, *args)
                self.assertEqual((actual_code, data["kind"], data["status"]),
                                 (exit_code, kind, status))
                self.assertEqual(data["report_version"], 1)


@unittest.skipIf(Draft202012Validator is None, "optional dev dependency: jsonschema")
class ReportSchemaValidationTests(unittest.TestCase):
    def test_schema_is_valid_draft_2020_12(self):
        Draft202012Validator.check_schema(SCHEMA)

    def test_real_cli_reports_conform(self):
        validator = Draft202012Validator(SCHEMA)
        for manifest, args in (
            ("fixed.toml", []),
            ("broken.toml", []),
            ("fixed.toml", ["--max-rows", "1"]),
            ("gone.toml", []),
        ):
            with self.subTest(manifest=manifest, args=args):
                validator.validate(cli("check", manifest, *args)[1])

    def test_plan_and_invalid_reports_are_not_accepted(self):
        validator = Draft202012Validator(SCHEMA)
        self.assertFalse(validator.is_valid(cli("plan", "fixed.toml")[1]))
        document = cli("check", "broken.toml")[1]
        invalid = copy.deepcopy(document)
        invalid["report_version"] = 2
        self.assertFalse(validator.is_valid(invalid))
        invalid = copy.deepcopy(document)
        del invalid["fixtures"][0]["routes"][0]["completed_steps"]
        self.assertFalse(validator.is_valid(invalid))
        invalid = copy.deepcopy(document)
        invalid["future_metadata"] = {"new_field": True}
        self.assertTrue(validator.is_valid(invalid))

    def test_optional_layout_provenance_is_structured_and_typed(self):
        _, document = cli("check", "../pick-ticket/fixed.toml")
        validator = Draft202012Validator(SCHEMA)
        validator.validate(document)
        for key, wrong in (("sha256", "not-a-digest"), ("provider", "unknown"),
                           ("outcome", "guessed")):
            invalid = copy.deepcopy(document)
            invalid["fixtures"][0]["routes"][0]["steps"][0][key] = wrong
            self.assertFalse(validator.is_valid(invalid))
        invalid = copy.deepcopy(document)
        invalid["input_layout"]["code_migrations"] = "inferred"
        self.assertFalse(validator.is_valid(invalid))

    def test_comparisons_preserve_cell_types_even_when_previewed(self):
        validator = Draft202012Validator({
            "$ref": "#/$defs/comparison", "$defs": SCHEMA["$defs"],
        })
        with closing(sqlite3.connect(":memory:")) as db:
            before = capture(db.execute(
                "SELECT 1 AS id, 9223372036854775807 AS integer_value, 1.0 AS real_value, "
                "NULL AS nullable, :text AS long_text, zeroblob(130) AS binary",
                {"text": "a" * 130}), key=("id",))
            after = capture(db.execute(
                "SELECT 1 AS id, 0 AS integer_value, 1e999 AS real_value, "
                "'' AS nullable, :text AS long_text, x'12' AS binary",
                {"text": "a" * 129 + "b"}), key=("id",))
            headers = capture(db.execute("SELECT 1 AS id"), key=("id",))
            bag_before = capture(db.execute("SELECT 1 AS x UNION ALL SELECT 1"))
            bag_after = capture(db.execute("SELECT '1' AS x"))
        for difference in (compare(before, after), compare(before, headers), compare(bag_before, bag_after)):
            validator.validate(difference)
        # Negative witnesses: never convert large integer strings to JSON numbers,
        # or accept an orphan preview length without the truncation marker.
        invalid = compare(before, after)
        witness = invalid["samples"][0]["fields"]
        witness["integer_value"]["before"]["value"] = 9223372036854775807
        self.assertFalse(validator.is_valid(invalid))
        invalid = compare(before, after)
        del invalid["samples"][0]["fields"]["long_text"]["before"]["truncated"]
        self.assertFalse(validator.is_valid(invalid))


if __name__ == "__main__":
    unittest.main()
