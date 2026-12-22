"""Distinct setup failures should survive JUnit consumers' case de-duplication."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import tempfile
import unittest
from xml.etree import ElementTree

from upgradebraid import check, load_manifest
from upgradebraid.render import junit


class JUnitIdentityTests(unittest.TestCase):
    def test_multiple_origin_errors_name_the_fixture_contract_and_version(self):
        source = Path(__file__).resolve().parents[1] / "examples" / "pick-ticket"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "app"
            shutil.copytree(source, root)
            file = root / "fixed.toml"
            base = file.read_text(encoding="utf-8")
            base += """
[[contract]]
name = "Packaging résumé"
mode = "preserve"
min_rows = 0
[contract.queries]
"1" = "SELECT absent_a FROM pick"
"3" = "SELECT sku AS value FROM pick_line"
[[contract]]
name = "Печать"
mode = "preserve"
min_rows = 0
[contract.queries]
"1" = "SELECT absent_b FROM pick"
"3" = "SELECT sku AS value FROM pick_line"
"""
            file.write_text(base, encoding="utf-8")
            report = check(load_manifest(file))
        self.assertEqual((report.exit_code, report.status), (2, "incomplete"))
        issues = [(f["name"], issue) for f in json.loads(json.dumps(report.to_dict()))["fixtures"]
                  for issue in f["issues"]]
        self.assertEqual(len(issues), 4)
        self.assertEqual({i["version"] for _, i in issues}, {1})
        self.assertEqual({i["contract"] for _, i in issues}, {"Packaging résumé", "Печать"})
        suite = ElementTree.fromstring(junit(report))
        errors = [tc for tc in suite.findall("testcase") if tc.find("error") is not None]
        self.assertEqual(suite.get("errors"), "4")
        self.assertEqual(len({tc.get("name") for tc in errors}), 4)
        self.assertEqual({(tc.get("classname"), tc.get("name")) for tc in errors}, {
            (name, f"{name} / origin: {issue['contract']} @ v1") for name, issue in issues})
        self.assertTrue(all(tc.find("error").get("message") for tc in errors))


if __name__ == "__main__":
    unittest.main()
