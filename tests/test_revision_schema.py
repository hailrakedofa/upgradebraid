from dataclasses import replace
import json
from pathlib import Path
import unittest

from upgradebraid import compare_revisions, load_manifest, load_revision_case

try:
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource
except ImportError:
    Draft202012Validator = None

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "examples" / "import-ledger"


@unittest.skipUnless(Draft202012Validator, "optional JSON Schema validator not installed")
class RevisionSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = ROOT / "docs" / "revision-report-v1.schema.json"
        schema = json.loads(path.read_text(encoding="utf-8"))
        shared = path.with_name("report-v1.schema.json")
        # Resolve relative refs through this local in-memory registry. No lookups.
        schema["$id"] = path.as_uri()
        registry = Registry().with_resource(shared.as_uri(), Resource.from_contents(
            json.loads(shared.read_text(encoding="utf-8"))))
        Draft202012Validator.check_schema(schema)
        cls.validate = Draft202012Validator(schema, registry=registry).validate

    def test_equal_different_and_incomplete_are_valid(self):
        case = load_revision_case(PROJECT / "case.toml")
        base = load_manifest(PROJECT / "baseline.toml")
        for name in ("candidate", "corrected"):
            r = compare_revisions(base, load_manifest(PROJECT / (name+".toml")), case)
            self.validate(r.to_dict())
        missing = replace(base, fixtures=base.fixtures[:1])
        self.validate(compare_revisions(base, missing, case).to_dict())
        self.validate(compare_revisions(base, base, replace(case, target=3)).to_dict())

    def test_existing_configuration_error_is_valid(self):
        self.validate({"kind": "error", "report_version": 1, "status": "incomplete",
                       "phase": "configuration", "message": "unknown case key"})

    def test_cannot_call_absence_of_evidence_an_equal_observation(self):
        from jsonschema import ValidationError
        case = load_revision_case(PROJECT / "case.toml")
        base = load_manifest(PROJECT / "baseline.toml")
        d = compare_revisions(base, base, case).to_dict()
        del d["fixtures"][0]["routes"][0]["observations"][0]["difference"]
        with self.assertRaises(ValidationError):
            self.validate(d)
