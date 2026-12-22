import itertools
import unittest
from dataclasses import replace

from upgradebraid.graph import build_plan
from upgradebraid.manifest import ConfigError, Contract, Edge, Fixture, Manifest, Script


STUB = Script("noop.sql", "SELECT 1;")


def graph(pairs=((1, 3), (2, 3), (1, 2)), *, target=3, origins=(1,), mode="preserve"):
    query_versions = {target, *origins} if mode == "preserve" else {target}
    return Manifest(
        "example",
        target,
        tuple(Fixture(f"f{i}", version, STUB, STUB) for i, version in enumerate(origins)),
        tuple(Edge(a, b, STUB) for a, b in pairs),
        (Contract("books", mode, (), 1, tuple(dict.fromkeys(origins)),
                  {version: "SELECT 1" for version in query_versions}),),
    )


def versions(route):
    return (route[0].source, *(edge.target for edge in route))


class GraphTests(unittest.TestCase):
    def test_deterministic_lexicographic_routes_and_manifest_fixture_order(self):
        for edges in itertools.permutations(((1, 3), (2, 3), (1, 2))):
            plans = build_plan(graph(edges, origins=(2, 1, 1)))
            self.assertEqual([p.fixture.name for p in plans], ["f0", "f1", "f2"])
            self.assertEqual([versions(r) for r in plans[0].routes], [(2, 3)])
            self.assertEqual([versions(r) for r in plans[1].routes], [(1, 2, 3), (1, 3)])
            self.assertIs(plans[1].routes, plans[2].routes)

    def test_duplicate_cycle_nonpositive_or_overshoot(self):
        for pairs, match in (
            (((1, 3), (1, 3)), "duplicate migration"),
            (((1, 2), (2, 1), (2, 3)), "must increase"),
            (((1, 1), (1, 3)), "must increase"),
            (((0, 3), (1, 3)), "must increase"),
            (((1, 4), (1, 3)), "must increase"),
            (((True, 3), (1, 3)), "must increase"),
        ):
            with self.subTest(pairs=pairs), self.assertRaisesRegex(ConfigError, match):
                build_plan(graph(pairs))

    def test_dead_end_rejected_even_if_another_path_exists(self):
        with self.assertRaisesRegex(ConfigError, "migration 1 -> 2 cannot reach target 3"):
            build_plan(graph(((1, 2), (1, 3))))

    def test_every_edge_must_be_reachable_from_a_fixture(self):
        with self.assertRaisesRegex(ConfigError, "migration 2 -> 3 is not exercised"):
            build_plan(graph(((1, 3), (2, 3))))

    def test_fixture_must_have_a_path(self):
        with self.assertRaisesRegex(ConfigError, "fixture 'f1' at 2 has no route"):
            build_plan(graph(((1, 3),), origins=(1, 2)))

    def test_fixture_must_have_a_contract(self):
        manifest = graph(origins=(1, 2))
        contract = replace(manifest.contracts[0], origins=(1,))
        with self.assertRaisesRegex(ConfigError, "fixture 'f1' has no applicable contract"):
            build_plan(replace(manifest, contracts=(contract,)))

    def test_unknown_contract_origin_rejected(self):
        manifest = graph()
        contract = replace(manifest.contracts[0], origins=(1, 4))
        with self.assertRaisesRegex(ConfigError, "has no fixture at 4"):
            build_plan(replace(manifest, contracts=(contract,)))

    def test_converge_requires_two_paths_for_every_origin(self):
        self.assertEqual(len(build_plan(graph(mode="converge"))[0].routes), 2)
        with self.assertRaisesRegex(ConfigError, "needs at least two routes from 2"):
            build_plan(graph(origins=(1, 2), mode="converge"))

    def test_preserve_checkpoint_can_be_on_only_one_route(self):
        manifest = graph()
        contract = replace(manifest.contracts[0], queries={i: "SELECT 1" for i in (1, 2, 3)})
        actual, = build_plan(replace(manifest, contracts=(contract,)))
        self.assertEqual([versions(r) for r in actual.routes], [(1, 2, 3), (1, 3)])

    def test_preserve_checkpoint_must_be_on_applicable_routes(self):
        manifest = graph(((1, 4), (2, 3), (3, 4)), target=4, origins=(1, 2))
        contract_one = replace(
            manifest.contracts[0], origins=(1,),
            queries={i: "SELECT 1" for i in (1, 2, 3, 4, 5)},
        )
        contract_two = replace(
            manifest.contracts[0], name="other", origins=(2,),
            queries={i: "SELECT 1" for i in (2, 3, 4)},
        )
        with self.assertRaisesRegex(ConfigError, "no applicable route visits query versions 2, 3, 5"):
            build_plan(replace(manifest, contracts=(contract_one, contract_two)))

    def test_global_route_cap_counts_duplicate_fixture_versions(self):
        manifest = graph(origins=(1, 1))
        self.assertEqual(sum(len(p.routes) for p in build_plan(manifest, 4)), 4)
        with self.assertRaisesRegex(ConfigError, "more than 3 fixture routes"):
            build_plan(manifest, 3)
        for invalid in (0, -1, 4097, True, 2.5, "64"):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ConfigError, "max_routes"):
                build_plan(manifest, invalid)

    def test_exponential_route_growth_is_refused(self):
        # 2^60 routes, 240 edges: a planner enumerating before capping will hang.
        diamond = tuple(
            pair
            for even in range(60)
            for start in (3 * even + 1,)
            for pair in (
                (start, start + 1), (start, start + 2),
                (start + 1, start + 3), (start + 2, start + 3),
            )
        )
        with self.assertRaisesRegex(ConfigError, "more than 4096 fixture routes"):
            build_plan(graph(diamond, target=181), 4096)

    def test_reference_dfs_over_every_small_dag(self):
        # Compare versions and exercise reachable/dead-end classification.
        target = 5
        candidates = tuple(itertools.combinations(range(1, target + 1), 2))
        checked = [0, 0]
        for flags in itertools.product((False, True), repeat=len(candidates)):
            edges = tuple(edge for edge, enabled in zip(candidates, flags) if enabled)

            def reference(path):
                if path[-1] == target:
                    yield path
                for a, b in edges:
                    if a == path[-1]:
                        yield from reference((*path, b))

            routes = tuple(sorted(reference((1,))))
            used = {pair for route in routes for pair in zip(route, route[1:])}
            manifest = graph(edges, target=target)
            if not routes or used != set(edges):
                with self.assertRaises(ConfigError):
                    build_plan(manifest)
                checked[0] += 1
            else:
                actual, = build_plan(manifest)
                self.assertEqual(tuple(map(versions, actual.routes)), routes)
                checked[1] += 1
        self.assertEqual(sum(checked), 1024)
        self.assertGreater(checked[1], 25)


if __name__ == "__main__":
    unittest.main()
