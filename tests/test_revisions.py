"""User-level guarantees of the differential rehearsal."""
from pathlib import Path
import unittest

from upgradebraid import compare_revisions, load_manifest, load_revision_case

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "import-ledger"


class ImportLedger(unittest.TestCase):
    def test_late_history_changes_but_other_scenarios_do_not(self):
        case = load_revision_case(EXAMPLE / "case.toml")
        base = load_manifest(EXAMPLE / "baseline.toml")
        changed = compare_revisions(base, load_manifest(EXAMPLE / "candidate.toml"), case)
        self.assertEqual((changed.status, changed.exit_code), ("different", 1))
        results = {f["name"]: f for f in changed.to_dict()["fixtures"]}
        self.assertEqual({k: v["status"] for k, v in results.items()},
                         {"ordinary": "equal", "no-success": "equal", "late-history": "different"})
        witness = results["late-history"]["routes"][0]["observations"][0]["difference"]["samples"][0]
        self.assertEqual(witness["fields"]["run_id"],
                         {"before": {"type": "integer", "value": "12"},
                          "after": {"type": "integer", "value": "91"}})
        fixed = compare_revisions(base, load_manifest(EXAMPLE / "corrected.toml"), case)
        self.assertEqual((fixed.status, fixed.exit_code), ("equal", 0))
