import tempfile
import unittest
from pathlib import Path

from upgradebraid.manifest import MAX_MANIFEST_BYTES, MAX_SCRIPT_BYTES, ConfigError, load_manifest


MANIFEST = """format = 1
[project]
name = "Book store"
target = 3

[[migration]]
from = 1
to = 3
file = "sql/upgrade.sql"

[[fixture]]
name = "one"
version = 1
schema = "sql/schema.sql"
seed = "sql/seed.sql"

[[contract]]
name = "Books stay"
mode = "preserve"

[contract.queries]
"1" = "SELECT name FROM books"
"3" = "SELECT title AS name FROM books"
"""


class ManifestTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root / "with spaces"
        self.sql = self.project / "sql"
        self.sql.mkdir(parents=True)
        for filename in ("upgrade.sql", "seed.sql", "schema.sql"):
            (self.sql / filename).write_text("SELECT 1;", encoding="utf-8")
        self.path = self.project / "braid.toml"

    def read(self, body=MANIFEST):
        self.path.write_text(body, encoding="utf-8")
        return load_manifest(self.path)

    def test_loads_manifest_and_defaults(self):
        manifest = self.read()
        self.assertEqual(manifest.name, "Book store")
        self.assertEqual(manifest.target, 3)
        self.assertEqual(manifest.migrations[0].script.name, "sql/upgrade.sql")
        self.assertEqual(manifest.migrations[0].script.sql, "SELECT 1;")
        contract = manifest.contracts[0]
        self.assertEqual(contract.origins, (1,))
        self.assertEqual(contract.key, ())
        self.assertEqual(contract.min_rows, 1)
        self.assertIn("AS name", contract.queries[3])

    def test_two_fixtures_can_share_the_same_resolved_schema(self):
        extras = """
[[fixture]]
name = "second"
version = 1
schema = "./sql/schema.sql"
seed = "sql/seed.sql"
"""
        manifest = self.read(MANIFEST + extras)
        self.assertIs(manifest.fixtures[0].schema, manifest.fixtures[1].schema)
        self.assertEqual(manifest.contracts[0].origins, (1,))

    def test_preserve_supports_explicit_subset_and_typed_key_config(self):
        body = MANIFEST.replace(
            'mode = "preserve"',
            'mode = "preserve"\norigins = [1]\nkey = ["book_id", "edition"]\nmin_rows = 0',
        ) + """
[[fixture]]
name = "second"
version = 2
schema = "sql/schema.sql"
seed = "sql/seed.sql"
"""
        contract = self.read(body).contracts[0]
        self.assertEqual(contract.origins, (1,))
        self.assertEqual(contract.key, ("book_id", "edition"))
        self.assertEqual(contract.min_rows, 0)

    def test_preserve_loads_additional_checkpoint_queries(self):
        manifest = self.read(MANIFEST + '"2" = "SELECT name FROM new_books"\n')
        self.assertEqual(manifest.contracts[0].queries[2], "SELECT name FROM new_books")

    def test_converge_requires_final_query_only(self):
        body = MANIFEST.replace('mode = "preserve"', 'mode = "converge"')
        with self.assertRaisesRegex(ConfigError, "unexpected queries at versions 1"):
            self.read(body)
        actual = self.read(body.replace('"1" = "SELECT name FROM books"\n', ""))
        self.assertEqual(set(actual.contracts[0].queries), {3})

    def test_unknown_misspelled_or_unexpected_keys_fail(self):
        cases = (
            (MANIFEST.replace("format = 1", "format = 1\nextra = 2"), "unknown key 'extra'"),
            (MANIFEST.replace("target = 3", "targets = 3"), "unknown key 'targets'"),
            (MANIFEST.replace('file = "sql/upgrade.sql"', ""), "missing required key 'file'"),
            (MANIFEST.replace("mode =", "check ="), "unknown key 'check'"),
        )
        for body, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ConfigError, message):
                self.read(body)

    def test_type_and_boundaries(self):
        cases = (
            ("format = 1", "format = true", "format must be an integer"),
            ("target = 3", "target = 1", "project.target must be an integer"),
            ("target = 3", 'target = "3"', "project.target must be an integer"),
            ("target = 3", "target = 2147483648", "project.target must be an integer"),
            ("version = 1", "version = false", "version must be an integer"),
            ("version = 1", "version = 3", "version must be an integer"),
            ("from = 1", "from = 3", "expected from < to"),
            ('mode = "preserve"', 'mode = "guess"', "must be 'preserve' or 'converge'"),
            ('mode = "preserve"', 'mode = "preserve"\nmin_rows = -1', "min_rows must be"),
        )
        for old, new, match in cases:
            with self.subTest(new=new), self.assertRaisesRegex(ConfigError, match):
                self.read(MANIFEST.replace(old, new))

    def test_duplicate_names_edges_and_contract_fields(self):
        duplicates = (
            ("""[[fixture]]
name = "one"
version = 1
schema = "sql/schema.sql"
seed = "sql/seed.sql"
""", "duplicate name"),
            ("""[[migration]]
from = 1
to = 3
file = "sql/upgrade.sql"
""", "duplicate migration"),
            ("""[[contract]]
name = "Books stay"
mode = "converge"
queries = { "3" = "SELECT 1" }
""", "duplicate name"),
        )
        for extra, match in duplicates:
            with self.subTest(extra=extra), self.assertRaisesRegex(ConfigError, match):
                self.read(MANIFEST + "\n" + extra)
        for extra, match in (
            ('key = ["id", "id"]', "duplicate column name"),
            ('origins = [1, 1]', "duplicate version"),
            ('origins = [2]', "has no fixture at 2"),
            ('origins = []', "must be an array"),
        ):
            with self.subTest(extra=extra), self.assertRaisesRegex(ConfigError, match):
                self.read(MANIFEST.replace('mode = "preserve"', f'mode = "preserve"\n{extra}'))

    def test_ambiguous_or_missing_queries_fail(self):
        for old, new, match in (
            ('"1" =', '"01" =', "invalid version key"),
            ('"1" =', '"+1" =', "invalid version key"),
            ('"1" =', '"33333333333" =', "invalid version key"),
            ('"1" = "SELECT name FROM books"', "", "missing queries at versions 1"),
            ('"1" = "SELECT name FROM books"', '"1" = " "', "must be a nonblank string"),
            ('"3" =', '"2" =', "missing queries at versions 3"),
        ):
            with self.subTest(new=new), self.assertRaisesRegex(ConfigError, match):
                self.read(MANIFEST.replace(old, new))

    def test_paths_must_be_local_sql_files(self):
        for path in ("/data/a.sql", "../a.sql", "C:/data/a.sql", "sql/a.db", "sql/../a.sql"):
            with self.subTest(path=path), self.assertRaisesRegex(ConfigError, "project-relative"):
                self.read(MANIFEST.replace("sql/upgrade.sql", path))
        with self.assertRaisesRegex(ConfigError, "expected a regular file"):
            self.read(MANIFEST.replace("sql/upgrade.sql", "sql/missing.sql"))

    def test_symlink_must_remain_inside_project(self):
        (self.root / "outside.sql").write_text("SELECT 99;", encoding="utf-8")
        try:
            (self.sql / "outside.sql").symlink_to(self.root / "outside.sql")
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlinks unavailable: {exc}")
        with self.assertRaisesRegex(ConfigError, "outside the project"):
            self.read(MANIFEST.replace("sql/upgrade.sql", "sql/outside.sql"))

    def test_malformed_input_and_bounded_reads(self):
        for raw, match in (
            (b'format = 1\nformat = 1', "invalid TOML"),
            (b'\xff', "manifest must be UTF-8"),
            (b" " * (MAX_MANIFEST_BYTES + 1), "exceeds .* limit"),
        ):
            with self.subTest(match=match), self.assertRaisesRegex(ConfigError, match):
                self.path.write_bytes(raw)
                load_manifest(self.path)
        for raw, match in (
            (b'\xff', "SQL file must be UTF-8"),
            (b" ", "must be a nonblank string"),
            (b"SELECT\x001;", "without NUL"),
            (b" " * (MAX_SCRIPT_BYTES + 1), "exceeds .* limit"),
        ):
            with self.subTest(match=match), self.assertRaisesRegex(ConfigError, match):
                (self.sql / "upgrade.sql").write_bytes(raw)
                self.read()


if __name__ == "__main__":
    unittest.main()
