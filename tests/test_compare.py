"""Exercise typed projections through real SQLite cursors."""

import json
import random
import sqlite3
import unittest
from unittest.mock import patch

from upgradebraid.compare import ProjectionError, capture, compare


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.addCleanup(self.connection.close)
        self.connection.executescript(
            "CREATE TABLE before(branch, id, value); CREATE TABLE after(branch, id, value);"
        )

    def query(self, sql, *params, **options):
        with self.connection:
            return capture(self.connection.execute(sql, params), **options)

    def pair(self, before, after, *, key=(), sample_limit=5):
        self.connection.executescript("DELETE FROM before; DELETE FROM after;")
        self.connection.executemany("INSERT INTO before VALUES(?, ?, ?)", before)
        self.connection.executemany("INSERT INTO after VALUES(?, ?, ?)", after)
        return compare(
            self.query("SELECT * FROM before", key=key),
            self.query("SELECT * FROM after", key=key),
            sample_limit=sample_limit,
        )

    def difference_counts(self, report):
        return (report["missing"], report["extra"], report["changed"])

    def test_composite_identity_reports_only_changed_fields(self):
        report = self.pair(
            [("a", 1, "stay"), ("b", 1, 0), ("b", 2, "gone")],
            [("a", 1, "stay"), ("b", 1, None), ("c", 1, "new")],
            key=("branch", "id"),
        )
        self.assertEqual(self.difference_counts(report), (1, 1, 1))
        self.assertEqual((report["before_rows"], report["after_rows"]), (3, 3))
        self.assertEqual(report["mode"], "keyed")
        self.assertFalse(report["equal"])
        self.assertEqual(
            report["samples"][0],
            {
                "kind": "changed",
                "key": {
                    "branch": {"type": "text", "value": "b"},
                    "id": {"type": "integer", "value": "1"},
                },
                "fields": {
                    "value": {
                        "before": {"type": "integer", "value": "0"},
                        "after": {"type": "null", "value": None},
                    }
                },
            },
        )

    def test_real_integer_and_text_blob_do_not_coalesce(self):
        report = self.pair(
            [("x", 1, 0), ("x", 2, b"a"), ("x", 3, 2**63 - 1)],
            [("x", 1, 0.0), ("x", 2, "a"), ("x", 3, float(2**63 - 1))],
            key=("id",),
        )
        self.assertEqual(self.difference_counts(report), (0, 0, 3))
        cells = [sample["fields"]["value"] for sample in report["samples"]]
        self.assertEqual(cells[0]["after"], {"type": "real", "value": "0.0"})
        self.assertEqual(cells[1]["before"], {"type": "blob", "value": "61"})
        self.assertEqual(cells[1]["after"], {"type": "text", "value": "a"})
        self.assertEqual(cells[2]["before"], {"type": "integer", "value": str(2**63 - 1)})

    def test_key_storage_type_is_part_of_identity(self):
        report = self.pair(
            [("a", 1, "same"), ("a", 1.0, "same")],
            [("a", 1.0, "same"), ("a", "1", "same")],
            key=("id",),
        )
        self.assertEqual(self.difference_counts(report), (1, 1, 0))

    def test_signed_zero_and_infinite_real_have_strict_json_evidence(self):
        def real(value):
            return self.query("SELECT ? AS real_value", value)

        signed = compare(real(-0.0), real(0.0))
        self.assertEqual(self.difference_counts(signed), (1, 1, 0))
        self.assertIn('"-0.0"', json.dumps(signed, allow_nan=False))
        infinite = compare(real(float("-inf")), real(float("inf")))
        evidence = json.dumps(infinite, allow_nan=False)
        self.assertIn('"-inf"', evidence)
        self.assertIn('"inf"', evidence)
        # SQLite converts bound NaN to NULL rather than exposing a NaN result.
        self.assertTrue(compare(real(float("nan")), real(None))["equal"])

    def test_duplicate_occurrences_in_bag_are_not_lost(self):
        row1 = ("x", 1, "same")
        row2 = ("x", 2, "same")
        report = self.pair([row1, row1, row1, row2], [row1, row2, row2, row2])
        self.assertEqual(self.difference_counts(report), (2, 2, 0))
        self.assertEqual(report["mode"], "bag")
        self.assertEqual([s["multiplicity"] for s in report["samples"]], [2, 2])

    def test_permutations_do_not_affect_equality_or_evidence(self):
        old = [("x", i, i) for i in range(12)] + [("x", 12, 12)]
        new = [("x", i, i + 1) for i in range(12)]
        for key in ((), ("id",)):
            with self.subTest(key=key):
                same = self.pair(old, list(reversed(old)), key=key)
                self.assertTrue(same["equal"])
                self.assertEqual(same["samples"], [])
                expected = self.pair(old, new, key=key)
                shuffled = self.pair(list(reversed(old)), list(reversed(new)), key=key)
                self.assertEqual(expected, shuffled)
                self.assertEqual(len(expected["samples"]), 5)
                quiet = self.pair(old, new, key=key, sample_limit=0)
                self.assertEqual(self.difference_counts(quiet), self.difference_counts(expected))
                self.assertEqual(quiet["samples"], [])

    def test_full_contents_are_compared_even_when_preview_matches(self):
        for prefix, before, after, stored_length in (
            ("λ" * 150, "a", "b", 151),
            (b"Z" * 150, b"a", b"b", 151),
        ):
            with self.subTest(prefix=type(prefix).__name__):
                report = self.pair(
                    [("x", 1, prefix + before)], [("x", 1, prefix + after)], key=("id",)
                )
                self.assertEqual(self.difference_counts(report), (0, 0, 1))
                evidence = report["samples"][0]["fields"]["value"]
                self.assertEqual(evidence["before"], evidence["after"])
                self.assertTrue(evidence["before"]["truncated"])
                self.assertEqual(evidence["before"]["length"], stored_length)
                self.assertEqual(
                    len(evidence["before"]["value"]), 240 if isinstance(prefix, bytes) else 120
                )

    def test_key_and_column_diagnostics_do_not_assume_alignment(self):
        with self.assertRaisesRegex(ProjectionError, "return query columns"):
            self.query("UPDATE before SET branch = 'y'")
        with self.assertRaisesRegex(ProjectionError, "names must be unique"):
            self.query("SELECT 1 AS a, 2 AS a")
        with self.assertRaisesRegex(ProjectionError, "must not be blank"):
            self.query('SELECT 1 AS " "')
        with self.assertRaisesRegex(ProjectionError, "Missing key column"):
            self.query("SELECT 1 AS a", key=("A",))
        with self.assertRaisesRegex(ProjectionError, "key columns must be unique"):
            self.query("SELECT 1 AS a", key=("a", "a"))
        with self.assertRaisesRegex(ProjectionError, "key contains NULL at result row 2"):
            self.query("SELECT 1 AS a, 1 AS b UNION ALL SELECT 2, NULL", key=("a", "b"))
        with self.assertRaisesRegex(ProjectionError, "Duplicate projection key at result row 2"):
            self.query("SELECT 1 AS a, 1 AS v UNION ALL SELECT 1, 2", key=("a",))
        before = self.query("SELECT 1 AS a, 2 AS b")
        after = self.query("SELECT 2 AS b, 1 AS a")
        report = compare(before, after)
        self.assertEqual(report["reason"], "columns_mismatch")
        self.assertEqual(report["columns_before"], ["a", "b"])
        self.assertEqual(report["columns_after"], ["b", "a"])
        self.assertEqual(self.difference_counts(report), (0, 0, 0))
        self.assertFalse(report["equal"])
        with self.assertRaisesRegex(ProjectionError, "different key"):
            compare(before, self.query("SELECT 1 AS a, 2 AS b", key=("b",)))

    def test_capture_limits_are_inclusive_and_never_compare_a_partial_result(self):
        sql = "SELECT 1 AS x UNION ALL SELECT 2"
        self.assertEqual(self.query(sql, max_rows=2).count, 2)
        with self.assertRaisesRegex(ProjectionError, "1-row limit"):
            self.query(sql, max_rows=1)
        with self.assertRaisesRegex(ProjectionError, "positive integer"):
            self.query(sql, max_rows=True)
        with patch("upgradebraid.compare.MAX_COLUMNS", 1):
            with self.assertRaisesRegex(ProjectionError, "1-column limit"):
                self.query("SELECT 1 AS x, 2 AS y")
        with patch("upgradebraid.compare.MAX_SNAPSHOT_CELLS", 3):
            with self.assertRaisesRegex(ProjectionError, "3-cell limit"):
                self.query("SELECT 1 AS x, 2 AS y UNION ALL SELECT 1, 2")
        with patch("upgradebraid.compare.MAX_SNAPSHOT_PAYLOAD", 5):
            self.assertEqual(self.query("SELECT 'abc' AS a, X'0050' AS b").count, 1)
            with self.assertRaisesRegex(ProjectionError, "payload limit"):
                self.query("SELECT 'abc' AS a, X'0050' AS b UNION ALL SELECT 'd', X''")
        same = self.query(sql)
        for bad_limit in (-1, 101, True, 1.5):
            with self.subTest(bad_limit=bad_limit):
                with self.assertRaisesRegex(ProjectionError, "sample_limit"):
                    compare(same, same, sample_limit=bad_limit)

    def test_payload_size_counts_text_code_points_and_blob_bytes_for_each_row(self):
        result = self.query(
            "SELECT ? AS label, ? AS data, 42 AS number UNION ALL SELECT ?, ?, NULL",
            "λ𝄞", b"\x00\xff", "λ𝄞", b"\x00\xff",
        )
        self.assertEqual(result.count, 2)
        self.assertEqual(result.payload_size, 8)

    def test_empty_projection_is_a_valid_result_for_runner_to_check(self):
        same = self.query("SELECT * FROM before")
        result = compare(same, same)
        self.assertEqual(result["before_rows"], 0)
        self.assertTrue(result["equal"])

    def test_ten_thousand_rows_with_exactly_one_change(self):
        select = """
            WITH RECURSIVE n(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM n WHERE i<10000)
            SELECT i AS id, CASE WHEN i=9999 THEN ? ELSE 42 END AS value FROM n
        """
        old = self.query(select, 42, key=("id",))
        new = self.query(select, 0, key=("id",))
        report = compare(old, new)
        self.assertEqual((old.count, new.count), (10000, 10000))
        self.assertEqual(self.difference_counts(report), (0, 0, 1))
        self.assertEqual(report["samples"][0]["key"]["id"]["value"], "9999")

    def test_deterministic_generated_bags_against_remove_one_oracle(self):
        randomizer = random.Random(173002)
        domain = [(source, i, i % 2) for source in ("left", "right") for i in range(5)]
        for case in range(250):
            with self.subTest(case=case):
                before = randomizer.choices(domain, k=randomizer.randrange(21))
                after = randomizer.choices(domain, k=randomizer.randrange(21))
                unmatched = list(after)
                removed = 0
                for row in before:
                    if row in unmatched:
                        unmatched.remove(row)
                    else:
                        removed += 1
                report = self.pair(before, after, sample_limit=2)
                self.assertEqual(self.difference_counts(report), (removed, len(unmatched), 0))
                self.assertEqual(report["equal"], not (removed or unmatched))

    def test_deterministic_generated_keys_against_record_oracle(self):
        randomizer = random.Random(813310)
        keys = [(source, i) for source in ("left", "right") for i in range(8)]
        for case in range(250):
            with self.subTest(case=case):
                before = [
                    (*key, randomizer.randrange(3)) for key in keys if randomizer.randrange(2)
                ]
                after = [
                    (*key, randomizer.randrange(3)) for key in keys if randomizer.randrange(2)
                ]
                randomizer.shuffle(before)
                randomizer.shuffle(after)
                missing = sum(all(a[:2] != b[:2] for a in after) for b in before)
                extra = sum(all(a[:2] != b[:2] for b in before) for a in after)
                changed = sum(a[:2] == b[:2] and a[2] != b[2] for a in after for b in before)
                report = self.pair(before, after, key=("branch", "id"), sample_limit=3)
                self.assertEqual(self.difference_counts(report), (missing, extra, changed))
                self.assertEqual(report["equal"], not (missing or extra or changed))


if __name__ == "__main__":
    unittest.main()
