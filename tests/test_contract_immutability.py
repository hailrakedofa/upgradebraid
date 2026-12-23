"""Public library API must not accept a zero-evidence green after query edits."""

from dataclasses import replace
from pathlib import Path
import unittest

from upgradebraid.graph import build_plan
from upgradebraid.manifest import ConfigError, Contract, Edge, Fixture, Manifest, Script, load_manifest
from upgradebraid.runner import check, describe_plan


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "pick-ticket" / "fixed.toml"
QUERY = "SELECT value FROM inventory"


def fixture():
    schema = Script("schema.sql", "CREATE TABLE inventory(value INTEGER);")
    noop = Script("noop.sql", "SELECT 1;")
    fixture = Fixture("empty", 1, schema, noop)
    mutations = (Edge(1, 2, noop), Edge(2, 3, noop), Edge(1, 3, noop))
    preserve = Contract("keep", "preserve", (), 0, (1,), {1: QUERY, 3: QUERY})
    converge = Contract("agree", "converge", (), 0, (1,), {3: QUERY})
    return Manifest("empty but verified", 3, (fixture,), mutations, (preserve, converge))


class ContractImmutabilityTests(unittest.TestCase):
    def test_loaded_mapping_cannot_be_mutated_and_remains_dict_comparable(self):
        loaded = load_manifest(EXAMPLE)
        queries = loaded.contracts[0].queries
        copy = dict(queries)
        with self.assertRaises(TypeError):
            del queries[loaded.target]
        with self.assertRaises(TypeError):
            queries[loaded.target] = "SELECT 42"
        self.assertEqual(queries, copy)
        self.assertEqual(check(loaded).status, "pass")

    def test_programmatic_mapping_is_copied_before_caller_can_mutate_it(self):
        manifest = fixture()
        queries = {1: QUERY, 3: QUERY}
        original = replace(manifest.contracts[0], queries=queries)
        queries.clear()
        self.assertEqual(dict(original.queries), {1: QUERY, 3: QUERY})
        self.assertEqual(original, manifest.contracts[0])

    def test_invalid_programmatic_minimum_does_not_turn_empty_into_a_pass(self):
        m = fixture()
        malformed = replace(m, contracts=(replace(m.contracts[0], min_rows=-1),))
        for evaluate in (build_plan, describe_plan, check):
            with self.assertRaisesRegex(ConfigError, "min_rows"):
                evaluate(malformed)

    def test_wrong_queries_refused_at_all_planning_entry_points(self):
        manifest = fixture()
        for index, queries, diagnostic in (
            (0, {1: QUERY}, "missing queries at versions 3"),
            (0, {3: QUERY}, "missing queries at versions 1"),
            (0, {}, "missing queries at versions 1, 3"),
            (1, {}, "missing queries at versions 3"),
            (1, {True: QUERY, 3: QUERY}, "invalid query version True"),
            (1, {3: " "}, "must be a nonblank string"),
            (1, {1: QUERY, 3: QUERY}, "unexpected queries at versions 1"),
        ):
            contracts = list(manifest.contracts)
            contracts[index] = replace(contracts[index], queries=queries)
            bad = replace(manifest, contracts=tuple(contracts))
            for entry in (build_plan, describe_plan, check):
                with self.subTest(index=index, diagnostic=diagnostic, entry=entry.__name__):
                    with self.assertRaisesRegex(ConfigError, diagnostic):
                        entry(bad)

    def test_empty_min_rows_zero_passes_only_with_observed_comparisons(self):
        manifest = fixture()
        plan = describe_plan(manifest)
        self.assertEqual(len(plan["fixtures"][0]["routes"]), 2)
        report = check(manifest)
        self.assertEqual(report.status, "pass")
        comparisons = [c for route in report.fixtures[0].routes for c in route.checks]
        self.assertEqual([c.status for c in comparisons], ["pass", "reference", "pass", "pass"])
        self.assertEqual([c.reference_rows for c in comparisons], [0, 0, 0, 0])
        self.assertEqual(report.coverage()["planned_comparisons"], 3)
        self.assertEqual(report.coverage()["passed"], 3)


if __name__ == "__main__":
    unittest.main()
