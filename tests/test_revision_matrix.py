from dataclasses import replace
import hashlib
import unittest
from unittest.mock import patch

from upgradebraid import (Limits, RevisionCase, RevisionProjection, compare_revisions)
from upgradebraid.manifest import Contract, Edge, Fixture, Manifest, Script
from upgradebraid.sqlitebox import seed_database


def script(name, sql):
    return Script(name, sql, hashlib.sha256(sql.encode()).hexdigest())


def edge(a, b, sql="SELECT 1;"):
    return Edge(a, b, script(f"{a}-{b}.sql", sql))


def graph(*edges, seed="INSERT INTO t VALUES ('main', 1);", target=2, name="synthetic"):
    fixture = Fixture("origin", 1, script("schema.sql", "CREATE TABLE t(k TEXT, v);"),
                      script("seed.sql", seed))
    invariant = Contract("source count", "preserve", (), 1, (1,),
                         {1:"SELECT COUNT(*) AS n FROM t", target:"SELECT COUNT(*) AS n FROM t"})
    return Manifest(name, target, (fixture,), tuple(edges) or (edge(1, target),), (invariant,))


def proj(sql="SELECT k, v FROM t", *, cols=("k", "v"), key=("k",), minimum=1, name="view"):
    return RevisionProjection(name, sql, cols, key, minimum)


def case(*projections, target=2):
    return RevisionCase("case", target, projections or (proj(),))


def observed(report):
    return report.fixtures[0]["routes"][0]["observations"][0]


class RevisionEvidence(unittest.TestCase):
    def test_seed_runs_once_and_each_route_receives_an_independent_start(self):
        m = graph(edge(1, 2, "UPDATE t SET v=hex(v);"), edge(2, 3), edge(1, 3, "UPDATE t SET v=hex(v);"),
                  target=3, seed="INSERT INTO t VALUES ('x',randomblob(32));")
        with patch("upgradebraid.revisions.seed_database", wraps=seed_database) as seed:
            r = compare_revisions(m, m, case(target=3))
        self.assertEqual(seed.call_count, 1)
        self.assertEqual((r.status, r.coverage()["equal"]), ("equal", 2))
        self.assertEqual(r.fixtures[0]["routes"][0]["path"], [1, 2, 3])

    def test_exact_routes_not_zipped_by_index_or_endpoint(self):
        a = graph(edge(1, 2), edge(2, 4), edge(1, 4), target=4)
        b = graph(edge(1, 4, "UPDATE t SET v=2;"), edge(1, 3), edge(3, 4), target=4)
        r = compare_revisions(a, b, case(target=4))
        self.assertEqual((r.status, r.exit_code), ("incomplete", 2))
        routes = {tuple(x["path"]): x for x in r.fixtures[0]["routes"]}
        self.assertIsNone(routes[(1, 2, 4)]["candidate"])
        self.assertIsNone(routes[(1, 3, 4)]["baseline"])
        self.assertEqual(routes[(1, 4)]["status"], "different")
        self.assertEqual((r.coverage()["different"], r.coverage()["incomplete"]), (1, 2))

    def test_reordered_edges_and_fixture_names_pair_by_identity(self):
        m = graph(edge(1, 2), edge(2, 3), edge(1, 3), target=3)
        f = m.fixtures[0]
        a = replace(m, fixtures=(f, replace(f, name="second")))
        b = replace(a, fixtures=a.fixtures[::-1], migrations=m.migrations[::-1], name="other")
        r = compare_revisions(a, b, case(target=3))
        self.assertEqual(r.coverage()["equal"], 4)
        self.assertEqual([f["name"] for f in r.fixtures], ["origin", "second"])
        self.assertEqual(r.to_dict()["candidate"]["project"], "other")

    def test_missing_fixture_is_never_filtered_or_renamed(self):
        a = graph()
        b = replace(a, fixtures=(replace(a.fixtures[0], name="renamed"),))
        r = compare_revisions(a, b, case())
        self.assertEqual((r.status, r.coverage()["reported_routes"], r.coverage()["incomplete"]),
                         ("incomplete", 2, 2))
        self.assertIsNone(r.fixtures[0]["candidate"])
        self.assertFalse(r.coverage()["complete"])

    def test_different_origin_version_not_implicitly_renumbered(self):
        a = graph(edge(1, 3), target=3)
        fixture = replace(a.fixtures[0], version=2)
        legacy = replace(a.contracts[0], origins=(2,), queries={2:"SELECT 1", 3:"SELECT 1"})
        b = replace(a, fixtures=(fixture,), contracts=(legacy,), migrations=(edge(2, 3),))
        r = compare_revisions(a, b, case(target=3))
        self.assertEqual(r.status, "incomplete")
        self.assertIn("origins disagree", r.fixtures[0]["issues"][0])
        self.assertEqual(r.coverage()["reported_routes"], 2)

    def test_mismatched_seed_or_schema_or_known_raw_bytes_blocks_replay(self):
        m = graph()
        f = m.fixtures[0]
        for other in (replace(f, seed=replace(f.seed, sql="INSERT INTO t VALUES ('x',9);")),
                      replace(f, schema=replace(f.schema, sql=f.schema.sql+" ")),
                      replace(f, seed=replace(f.seed, sha256="1"*64))):
            with self.subTest(other=other), patch("upgradebraid.revisions.seed_database") as run:
                r = compare_revisions(m, replace(m, fixtures=(other,)), case())
                self.assertEqual(r.status, "incomplete")
                self.assertEqual(r.coverage()["incomplete"], 1)
                run.assert_not_called()

    def test_renamed_identical_origin_scripts_and_edges_are_valid(self):
        m = graph()
        f = m.fixtures[0]
        renamed = replace(f, schema=replace(f.schema, name="other.sql"), seed=replace(f.seed, name="another.sql"))
        e = replace(m.migrations[0], script=replace(m.migrations[0].script, name="moved.sql"))
        b = replace(m, fixtures=(renamed,), migrations=(e,))
        r = compare_revisions(m, b, case())
        self.assertEqual(r.status, "equal")
        f = r.fixtures[0]
        self.assertEqual(f["baseline"]["schema"]["sql_sha256"], f["candidate"]["schema"]["sql_sha256"])
        steps = f["routes"][0]["candidate"]
        self.assertEqual((steps[0]["file"], steps[0]["sha256"], steps[0]["outcome"]),
                         ("moved.sql", e.script.sha256, "applied"))

    def test_programmatic_migrations_record_exact_sql_without_inventing_file_bytes(self):
        a = graph()
        left = replace(a, migrations=(Edge(1, 2, Script("step.sql", "SELECT 1;")),))
        right = replace(a, migrations=(Edge(1, 2, Script("step.sql", "UPDATE t SET v=9;")),))
        r = compare_revisions(left, right, case())
        route = r.fixtures[0]["routes"][0]
        self.assertEqual(r.status, "different")
        self.assertNotIn("sha256", route["baseline"][0])
        self.assertNotEqual(route["baseline"][0]["sql_sha256"], route["candidate"][0]["sql_sha256"])

    def test_target_mismatch_is_not_reinterpreted_as_a_graph_delta(self):
        r = compare_revisions(graph(), graph(target=3), case())
        self.assertEqual(r.exit_code, 2)
        self.assertTrue(r.issues)
        self.assertFalse(r.coverage()["matrix_planned"])

    def test_legacy_contract_changes_cannot_mask_a_regression(self):
        a = graph()
        b = graph(edge(1, 2, "UPDATE t SET v=9;"))
        flat = replace(b.contracts[0], queries={1:"SELECT 1 AS n", 2:"SELECT 1 AS n"})
        r = compare_revisions(a, replace(b, contracts=(flat,)), case())
        self.assertEqual(observed(r)["difference"]["changed"], 1)

    def test_all_five_storage_classes_and_evidence_not_coerced(self):
        for before, after, expected in [
            ("1", "1.0", ("integer", "real")), ("1", "'1'", ("integer", "text")),
            ("NULL", "''", ("null", "text")), ("x'31'", "'1'", ("blob", "text")),
        ]:
            initial = f"INSERT INTO t VALUES ('x',{before});"
            a = graph(seed=initial)
            b = graph(edge(1, 2, "UPDATE t SET v="+after+";"), seed=initial)
            with self.subTest(before=before, after=after):
                r = compare_revisions(a, b, case())
                pair = observed(r)["difference"]["samples"][0]["fields"]["v"]
                self.assertEqual((pair["before"]["type"], pair["after"]["type"]), expected)

    def test_same_truncated_witness_prefix_does_not_mask_a_real_mismatch(self):
        a = graph(seed="INSERT INTO t VALUES ('x', '"+ "a"*150 +"X');")
        b = replace(a, migrations=(edge(1, 2, "UPDATE t SET v=substr(v,1,150)||'Y';"),))
        d = observed(compare_revisions(a, b, case()))["difference"]
        self.assertFalse(d["equal"])
        cell = d["samples"][0]["fields"]["v"]
        self.assertTrue(cell["before"]["truncated"])
        self.assertEqual(cell["before"]["value"], cell["after"]["value"])

    def test_bag_multiplicity_and_independent_row_order(self):
        a = graph(seed="INSERT INTO t VALUES ('same',1),('same',1),('other',2);")
        b = replace(a, migrations=(edge(1, 2, "DELETE FROM t WHERE rowid=1;"),))
        p = proj(key=())
        d = observed(compare_revisions(a, b, case(p)))["difference"]
        self.assertEqual((d["missing"], d["samples"][0]["multiplicity"]), (1, 1))
        reordered = replace(a, migrations=(edge(1, 2, "CREATE TABLE cp AS SELECT * FROM t ORDER BY k;"
                                              "DELETE FROM t; INSERT INTO t SELECT * FROM cp;"),))
        self.assertEqual(compare_revisions(a, reordered, case(p)).status, "equal")

    def test_duplicate_or_null_keys_are_incomplete_not_different(self):
        for extra in ("('main', 2)", "(NULL, 1)"):
            a = graph()
            b = graph(edge(1, 2, "INSERT INTO t VALUES "+extra+";"))
            r = compare_revisions(a, b, case())
            self.assertEqual((r.status, observed(r)["issues"][0]["side"]), ("incomplete", "candidate"))

    def test_missing_values_on_candidate_are_detected_as_data_loss(self):
        a = graph()
        r = compare_revisions(a, graph(edge(1, 2, "DELETE FROM t;")), case())
        self.assertEqual((r.status, observed(r)["difference"]["missing"]), ("different", 1))

    def test_empty_reference_requires_explicit_opt_in(self):
        m = graph(seed="SELECT 1;")
        self.assertEqual(compare_revisions(m, m, case()).status, "incomplete")
        r = compare_revisions(m, m, case(proj(minimum=0)))
        self.assertEqual((r.status, observed(r)["difference"]["before_rows"]), ("equal", 0))

    def test_shared_query_declares_ordered_columns(self):
        m = graph()
        for wrong in (("v", "k"), ("k", "label")):
            p = proj("SELECT k,v FROM t", cols=wrong, key=())
            r = compare_revisions(m, m, case(p))
            self.assertEqual(r.status, "incomplete")
            self.assertEqual([i["side"] for i in observed(r)["issues"]], ["baseline", "candidate"])

    def test_failed_migration_blocks_semantic_comparison_not_other_routes(self):
        a = graph(edge(1, 2), edge(2, 3), edge(1, 3), target=3)
        b = replace(a, migrations=(edge(1, 2, "SELECT * FROM missing;"), edge(2, 3), edge(1, 3)))
        r = compare_revisions(a, b, case(target=3))
        route = r.fixtures[0]["routes"][0]
        self.assertEqual([s["outcome"] for s in route["candidate"]], ["incomplete", "not_run"])
        self.assertEqual([s["outcome"] for s in route["baseline"]], ["applied", "applied"])
        self.assertEqual((route["issues"][0]["phase"], r.coverage()["equal"]), ("migration", 1))

    def test_seed_error_retains_planned_denominator(self):
        m = graph(seed="SELECT * FROM no_table;")
        r = compare_revisions(m, m, case())
        self.assertEqual((r.status, r.coverage()["observations"]), ("incomplete", 1))
        self.assertIn("shared origin", r.fixtures[0]["issues"][0])

    def test_unsupported_edge_and_mutating_query_are_incomplete(self):
        a = graph()
        b = graph(edge(1, 2, "CREATE VIRTUAL TABLE searchable USING fts5(v);"))
        self.assertEqual(compare_revisions(a, b, case()).status, "incomplete")
        r = compare_revisions(a, a, case(proj("DELETE FROM t RETURNING k,v")))
        self.assertEqual(r.exit_code, 2)
        self.assertTrue(observed(r)["issues"])

    def test_row_and_vm_caps_are_incomplete_even_for_identical_revisions(self):
        a = graph(seed="INSERT INTO t VALUES ('a',1),('b',2);")
        for limit in (Limits(max_rows=1), Limits(step_budget=2)):
            r = compare_revisions(a, a, case(), limit)
            self.assertEqual(r.exit_code, 2)
            self.assertEqual(r.coverage()["incomplete"], 1)

    def test_graph_and_union_caps_refuse_before_sql(self):
        a = graph(edge(1, 2), edge(2, 4), edge(1, 4), target=4)
        b = graph(edge(1, 3), edge(3, 4), edge(1, 4), target=4)
        with patch("upgradebraid.revisions.seed_database") as seed:
            for cap, word in [(1, "planning"), (2, "union")]:
                r = compare_revisions(a, b, case(target=4), Limits(max_routes=cap))
                self.assertIn(word, r.issues[0])
                self.assertFalse(r.coverage()["matrix_planned"])
            seed.assert_not_called()

    def test_observation_and_step_matrix_caps_refuse_before_sql(self):
        a = graph()
        for constant in ("MAX_PLANNED_STEPS", "MAX_OBSERVATIONS"):
            with patch("upgradebraid.revisions."+constant, 1), patch("upgradebraid.revisions.seed_database") as seed:
                r = compare_revisions(a, a, case())
                self.assertEqual(r.status, "incomplete")
                seed.assert_not_called()

    def test_sample_budget_never_limits_detection(self):
        a = graph()
        b = graph(edge(1, 2, "UPDATE t SET v=9;"))
        c = case(proj(name="a"), proj(name="b"))
        for limit, remaining in ((Limits(samples=0), 0), (Limits(), 1)):
            with patch("upgradebraid.revisions.MAX_REPORT_SAMPLES", 1):
                r = compare_revisions(a, b, c, limit)
                cells = r.fixtures[0]["routes"][0]["observations"]
                self.assertEqual([o["difference"]["changed"] for o in cells], [1, 1])
                self.assertEqual(sum(len(o["difference"]["samples"]) for o in cells), remaining)
