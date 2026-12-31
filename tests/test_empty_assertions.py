"""End-to-end assertions: a violation query is an oracle, not a reference route."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from contextlib import closing
from dataclasses import replace
import json
import os
from pathlib import Path
import random
from shutil import copytree
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET

from upgradebraid import ConfigError, Limits, check, describe_plan, load_manifest
from upgradebraid.manifest import Contract, Edge, Fixture, Manifest, Script

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "delivery-queue"
NOOP = Script("noop.sql", "SELECT 1;")
CREATE = Script("schema.sql", "CREATE TABLE work (v);")
SEED = Script("seed.sql", "INSERT INTO work VALUES (0);")


def matrix(queries, *, routes=((1, 2),), seed=SEED, fixtures=None):
    target = max(b for a, b in routes)
    return Manifest("Test queue", target,
                    fixtures if fixtures is not None else (Fixture("queue", 1, CREATE, seed),),
                    tuple(Edge(a, b, NOOP) for a, b in routes),
                    (Contract("bad rows", "assert-empty", (), 0, (1,), queries),))


def observations(report):
    return [item for fixture in report.fixtures for route in fixture.routes for item in route.checks]


def cli(path, *, args=(), command="check", output="json"):
    with TemporaryDirectory() as directory:
        proc = subprocess.run([sys.executable, "-B", "-m", "upgradebraid", command, str(path),
                               "--format", output, *args], cwd=directory,
                              env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
                              capture_output=True, timeout=20)
    if proc.stderr:
        raise AssertionError(proc.stderr)
    return proc.returncode, proc.stdout


class AssertEmptyTests(unittest.TestCase):
    def test_equal_wrong_routes_and_green_control(self):
        for file, rc, passed, planned in (("parity-only", 0, 6, 6), ("broken", 1, 8, 10),
                                          ("fixed", 0, 10, 10)):
            with self.subTest(file=file):
                code, out = cli(EXAMPLE / (file + ".toml"))
                data = json.loads(out)
                self.assertEqual(code, rc)
                self.assertEqual((data["coverage"]["passed"], data["coverage"]["planned_comparisons"]),
                                 (passed, planned))
                if file == "broken":
                    bad = [c for f in data["fixtures"] for r in f["routes"]
                           for c in r["checks"] if c["status"] == "fail"]
                    self.assertEqual(len(bad), 2)
                    for c in bad:
                        self.assertEqual((c["mode"], c["role"], c["reference_path"]),
                                         ("assert-empty", "assertion", []))
                        self.assertEqual(c["violations"]["rows"], 2)
                        self.assertNotIn("reference_rows", c)
                        self.assertNotIn("difference", c)

    def test_single_path_needs_no_reference(self):
        m = matrix({2: "SELECT v FROM work WHERE v != 0"})
        report = check(m)
        self.assertEqual(report.exit_code, 0)
        self.assertEqual(report.coverage()["planned_references"], 0)
        (c,) = observations(report)
        self.assertEqual(c.violations, {"rows": 0, "distinct_rows": 0, "samples": []})
        self.assertEqual(describe_plan(m)["fixtures"][0]["routes"][0]["checks"],
                         [{"contract": "bad rows", "at": 2, "role": "assertion"}])

    def test_checkpoint_fault_not_erased_by_later_repair(self):
        m = matrix({2: "SELECT v FROM work WHERE v != 0", 3: "SELECT v FROM work WHERE v != 0"},
                   routes=((1, 2), (2, 3), (1, 3)))
        m = replace(m, migrations=(Edge(1, 2, Script("break.sql", "UPDATE work SET v=1;")),
                                   Edge(2, 3, Script("repair.sql", "UPDATE work SET v=0;")),
                                   Edge(1, 3, NOOP)))
        report = check(m)
        self.assertEqual(report.exit_code, 1)
        self.assertEqual([[(c.version, c.status) for c in r.checks] for r in report.fixtures[0].routes],
                         [[(2, "fail"), (3, "pass")], [(3, "pass")]])

    def test_unreachable_or_origin_only_checkpoint_is_not_silently_skipped(self):
        for version in (1, 4):
            with self.subTest(version=version):
                m = matrix({version: "SELECT 1 AS x", 3: "SELECT 1 AS x WHERE 0"},
                           routes=((1, 2), (2, 3)))
                with self.assertRaisesRegex(ConfigError, "no applicable route visits"):
                    describe_plan(m)

    def test_mixed_origins_check_arrivals_not_starting_state(self):
        m = matrix({2: "SELECT v FROM work WHERE v != 0", 3: "SELECT v FROM work WHERE v != 0"},
                   routes=((1, 2), (2, 3)),
                   fixtures=(Fixture("early", 1, CREATE, SEED), Fixture("late", 2, CREATE, SEED)))
        m = replace(m, contracts=(replace(m.contracts[0], origins=(1, 2)),))
        report = check(m)
        self.assertEqual([[c.version for c in f.routes[0].checks] for f in report.fixtures], [[2, 3], [3]])
        self.assertEqual(check(m, only_fixtures=["late"]).coverage()["planned_comparisons"], 1)

    def test_failing_reference_route_does_not_disable_other_assertions(self):
        m = matrix({3: "SELECT v FROM work"}, routes=((1, 2), (2, 3), (1, 3)))
        m = replace(m, migrations=(Edge(1, 2, Script("wrong.sql", "SELECT * FROM absent;")),
                                   *m.migrations[1:]))
        report = check(m)
        self.assertEqual([c.status for c in observations(report)], ["not_run", "fail"])
        self.assertIsNone(observations(report)[0].violations)
        self.assertEqual(observations(report)[1].violations["rows"], 1)

    def test_limits_are_incomplete_not_partial_violation_counts(self):
        m = matrix({2: "SELECT 1 AS v UNION ALL SELECT 2"})
        c, = observations(check(m, Limits(max_rows=1)))
        self.assertEqual(c.status, "incomplete")
        self.assertIn("row limit", c.reason)
        self.assertNotIn("violations", c.to_dict())

    def test_budget_exhaustion_does_not_hide_another_rules_result(self):
        m = matrix({2: """WITH RECURSIVE walk(i) AS (
                             VALUES(0) UNION ALL SELECT i+1 FROM walk WHERE i<1000)
                         SELECT i FROM walk WHERE i<0"""})
        sibling = replace(m.contracts[0], name="existing invalid row", queries={2: "SELECT v FROM work"})
        report = check(replace(m, contracts=(*m.contracts, sibling)), Limits(step_budget=1500))
        exhausted, violated = observations(report)
        self.assertEqual((exhausted.status, violated.status, report.exit_code), ("incomplete", "fail", 1))
        self.assertIn("step budget", exhausted.reason)
        self.assertIsNone(exhausted.violations)
        self.assertEqual(violated.violations["rows"], 1)

    def test_target_query_cannot_be_omitted_in_programmatic_manifest(self):
        m = matrix({2: "SELECT v FROM work"}, routes=((1, 2), (2, 3)))
        with self.assertRaisesRegex(ConfigError, "missing queries at versions 3"):
            describe_plan(m)

    def test_projection_errors_cannot_be_zero_violations(self):
        for q in ("SELECT v FROM missing", "SELECT v AS x, v AS x FROM work",
                  "SELECT CAST(X'80' AS TEXT) AS v FROM work",
                  "UPDATE work SET v=4 RETURNING v"):
            with self.subTest(q=q):
                report = check(matrix({2: q}))
                self.assertEqual(report.exit_code, 2)
                c, = observations(report)
                self.assertEqual(c.status, "incomplete")
                self.assertTrue(c.reason)
                self.assertIsNone(c.violations)

    def test_empty_result_is_intentional_count_aggregate_is_a_row(self):
        m = matrix({2: "SELECT COUNT(*) AS n FROM work WHERE 0"})
        c, = observations(check(m))
        self.assertEqual((c.status, c.violations["rows"]), ("fail", 1))
        self.assertEqual(c.violations["samples"][0]["row"]["n"], {"type": "integer", "value": "0"})

    def test_duplicate_typed_witnesses_and_omitted_samples(self):
        m = matrix({2: "SELECT v FROM work"}, seed=Script("seed.sql",
                   "INSERT INTO work VALUES (NULL),(0),(0),(0.0),('0'),(X'30');"))
        for budget in (0, 2, 10):
            c, = observations(check(m, Limits(samples=budget)))
            self.assertEqual((c.status, c.violations["rows"], c.violations["distinct_rows"]),
                             ("fail", 6, 5))
            self.assertEqual(len(c.violations["samples"]), min(budget, 5))
            if budget == 10:
                rows = [(s["row"]["v"]["type"], s["row"]["v"]["value"], s["multiplicity"])
                        for s in c.violations["samples"]]
                self.assertCountEqual(rows, [("null", None, 1), ("integer", "0", 2), ("real", "0.0", 1),
                                             ("text", "0", 1), ("blob", "30", 1)])

    def test_large_witness_is_previewed_not_used_as_identity(self):
        m = matrix({2: "SELECT v FROM work"}, seed=Script("seed.sql",
                   "INSERT INTO work VALUES ('" + "a" * 120+"1'),('"+"a" * 120+"2');"))
        c, = observations(check(m))
        self.assertEqual((c.violations["rows"], c.violations["distinct_rows"]), (2, 2))
        for sample in c.violations["samples"]:
            self.assertEqual(sample["row"]["v"],
                             {"type": "text", "value": "a" * 120, "truncated": True, "length": 121})

    def test_report_wide_witness_cap_does_not_truncate_counts(self):
        m = matrix({2: "SELECT v FROM work"}, seed=Script("seed.sql",
                   "INSERT INTO work VALUES " + ",".join(f"({i})" for i in range(100)) + ";"))
        m = replace(m, contracts=tuple(replace(m.contracts[0], name=f"rule {i}") for i in range(3)))
        checks = observations(check(m, Limits(samples=100)))
        self.assertEqual([c.violations["rows"] for c in checks], [100] * 3)
        self.assertEqual([len(c.violations["samples"]) for c in checks], [100, 100, 0])

    def test_dynamic_count_of_duplicate_violations_independent_of_result_order(self):
        rand = random.Random(41602)
        for _ in range(32):
            data = [rand.randint(-3, 3) for _ in range(rand.randint(1, 25))]
            m = matrix({2: "SELECT v FROM work WHERE v < 0 ORDER BY v DESC"},
                       seed=Script("seed.sql", "INSERT INTO work VALUES " +
                                   ",".join(f"({v})" for v in data) + ";"))
            counts = Counter(v for v in data if v < 0)
            c, = observations(check(m, Limits(samples=10)))
            self.assertEqual(c.status, "fail" if counts else "pass")
            self.assertEqual(c.violations["rows"], sum(counts.values()))
            self.assertEqual({int(s["row"]["v"]["value"]): s["multiplicity"]
                              for s in c.violations["samples"]}, counts)

    def test_manifest_and_python_api_reject_reference_only_options(self):
        text = (EXAMPLE / "broken.toml").read_text()
        for extra in ("key=[]", "key=['id']", "min_rows=0", "min_rows=1"):
            with self.subTest(extra=extra), TemporaryDirectory() as t:
                d = Path(t) / "case"
                copytree(EXAMPLE, d)
                f = d / "broken.toml"
                f.write_text(text.replace('mode = "assert-empty"', 'mode = "assert-empty"\n' + extra))
                with self.assertRaisesRegex(ConfigError, "does not take key or min_rows"):
                    load_manifest(f)
        m = matrix({2: "SELECT v FROM work"})
        for c in (replace(m.contracts[0], key=("v",)), replace(m.contracts[0], key=None),
                  replace(m.contracts[0], min_rows=1)):
            with self.assertRaisesRegex(ConfigError, "empty key"):
                check(replace(m, contracts=(c,)))

    def test_json_and_junit_proofs_agree_on_errors_and_violations(self):
        code, data = cli(EXAMPLE / "broken.toml", output="junit", args=("--samples", "0"))
        self.assertEqual(code, 1)
        xml = ET.fromstring(data)
        self.assertEqual((xml.get("tests"), xml.get("failures"), xml.get("errors")), ("10", "2", "0"))
        fail = xml.findall(".//failure")
        self.assertTrue(all("2 violating row" in el.get("message") for el in fail))
        self.assertTrue(all(json.loads(el.text)["violations"]["samples"] == [] for el in fail))
        text_code, text = cli(EXAMPLE / "broken.toml", output="text")
        self.assertEqual(text_code, 1)
        self.assertIn(b'violation x1: id=integer 1', text)
        _, partial_xml = cli(EXAMPLE / "broken.toml", args=("--max-rows", "1"), output="junit")
        errors = [x for x in ET.fromstring(partial_xml).findall(".//testcase")
                  if "[assertion]" in x.get("name") and x.find("error") is not None]
        self.assertEqual(len(errors), 2)

    def test_bare_sqlite_oracle_for_both_paths_and_seeds(self):
        """Do not use any UpgradeBraid runner/planner in the reference calculation."""
        schemas = set()
        for seed in ("populated", "empty"):
            for final in ("lossy", "correct"):
                for hop in (False, True):
                    with self.subTest(seed=seed, final=final, hop=hop):
                        with closing(sqlite3.connect(":memory:")) as db:
                            steps = ("schema", seed, *(("checkpoint",) if hop else ()), final)
                            for name in steps:
                                db.executescript((EXAMPLE / (name + ".sql")).read_text(encoding="utf-8"))
                            rows = db.execute("SELECT id,state,worker FROM delivery ORDER BY id").fetchall()
                            schema = db.execute("SELECT type,name,sql FROM sqlite_schema ORDER BY name")
                            schemas.add(tuple(schema))
                        self.assertEqual(len(rows), 3 if seed == "populated" else 0)
                        unreserved = [i for i, state, worker in rows if state == "ready" and worker is None]
                        expected = [1, 2] if seed == "populated" and final == "correct" else []
                        self.assertEqual(unreserved, expected)
        self.assertEqual(len(schemas), 1, "the schema must not reveal the broken rows")

    def test_checked_json_schema_rejects_fake_reference_or_fake_pass(self):
        try:
            from jsonschema import Draft202012Validator
        except ImportError:
            self.skipTest("optional jsonschema dependency")
        validator = Draft202012Validator(json.loads((ROOT / "docs" / "report-v1.schema.json").read_text()))
        _, out = cli(EXAMPLE / "broken.toml")
        data = json.loads(out)
        validator.validate(data)
        for field, value in (("reference_path", [1]), ("reference_rows", 0), ("status", "pass"),
                             ("role", "reference"), ("difference", {})):
            changed = deepcopy(data)
            c = next(x for x in changed["fixtures"][0]["routes"][0]["checks"] if x["role"] == "assertion")
            c[field] = value
            self.assertFalse(validator.is_valid(changed), field)
        _, good = cli(EXAMPLE / "fixed.toml")
        validator.validate(json.loads(good))
        _, partial = cli(EXAMPLE / "broken.toml", args=("--max-rows", "1"))
        validator.validate(json.loads(partial))
