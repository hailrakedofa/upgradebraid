import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from upgradebraid.graph import build_plan
from upgradebraid.manifest import MAX_SCRIPT_BYTES, ConfigError, load_manifest


BASE = """format=1
[project]
name="Inventory notes"
target=4
[[fixture]]
name="release"
version=1
schema="schema.sql"
seed="seed.sql"
[[contract]]
name="stock"
mode="preserve"
queries={"1"="SELECT sku FROM stock","4"="SELECT sku FROM stock"}
[layout]
kind="sqldelight"
directory="sources/migrations"
code_migrations="none"
"""


class SQLDelightTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.directory = self.root / "sources" / "migrations"
        self.directory.mkdir(parents=True)
        for name in ("3.sqm", "1.sqm", "2.sqm"):
            (self.directory / name).write_text("SELECT 1;", encoding="utf-8")
        (self.root / "schema.sql").write_text("CREATE TABLE stock(sku TEXT);", encoding="utf-8")
        (self.root / "seed.sql").write_text("INSERT INTO stock VALUES ('lime');", encoding="utf-8")

    def load(self, source=BASE):
        path = self.root / "braid.toml"
        path.write_text(source, encoding="utf-8")
        return load_manifest(path)

    def test_layout_only_loads_numeric_edges_in_order(self):
        (self.directory / "README.txt").write_bytes(b"\xff")
        plan = self.load()
        self.assertEqual(plan.layout.excluded_older, ())
        self.assertEqual(plan.layout.directory, "sources/migrations")
        self.assertEqual(plan.layout.code_migrations, "none")
        self.assertEqual(plan.layout.first_version, 1)
        self.assertEqual(
            [(e.source, e.target, e.provider, e.script.name) for e in plan.migrations],
            [(v, v + 1, "sqldelight", f"sources/migrations/{v}.sqm") for v in (1, 2, 3)],
        )
        self.assertEqual(len(build_plan(plan)[0].routes), 1)

    def test_excluded_files_recorded_but_never_read(self):
        (self.directory / "1.sqm").write_bytes(b"\xff")
        manifest = self.load(BASE.replace("version=1", "version=2").replace('"1"=', '"2"=')
                             + "first_version=2\n")
        self.assertEqual(manifest.layout.excluded_older, ("sources/migrations/1.sqm",))
        self.assertEqual([e.source for e in manifest.migrations], [2, 3])

    def test_explicit_shortcut_and_overlap(self):
        (self.root / "shortcut.sql").write_text("SELECT 1;", encoding="utf-8")
        shortcut = '\n[[migration]]\nfrom=1\nto=4\nfile="shortcut.sql"\n'
        manifest = self.load(BASE + shortcut)
        routes = build_plan(manifest)[0].routes
        self.assertEqual([tuple(e.target for e in route) for route in routes], [(2, 3, 4), (4,)])
        self.assertEqual(routes[-1][0].provider, "explicit")
        with self.assertRaisesRegex(ConfigError, "duplicate migration 1 -> 2"):
            self.load(BASE + shortcut.replace("to=4", "to=2"))

    def test_unknown_layout_and_callbacks_fail(self):
        for declaration in ('code_migrations="enabled"', 'code_migrations=false',
                            'code_migrations=[]', 'code_migrations="NONE"'):
            with self.subTest(declaration=declaration), self.assertRaisesRegex(
                ConfigError, "code migration callbacks are unsupported",
            ):
                self.load(BASE.replace('code_migrations="none"', declaration))
        for declaration, message in (
            ('kind="other"', "layout.kind"),
            ("", "missing required key 'code_migrations'"),
            ('code_migrations="none"\nunexpected=1', "unknown key 'unexpected'"),
        ):
            original = 'kind="sqldelight"' if declaration.startswith("kind") else 'code_migrations="none"'
            with self.subTest(declaration=declaration), self.assertRaisesRegex(ConfigError, message):
                self.load(BASE.replace(original, declaration))

    def test_malformed_version_names_and_target(self):
        for filename, message in (
            ("01.sqm", "canonical lowercase"),
            ("foo.sqm", "canonical lowercase"),
            ("0.sqm", "canonical lowercase"),
            ("7.SQM", "canonical lowercase"),
            ("4.sqm", "at or beyond target"),
            ("2147483648.sqm", "must be an integer"),
        ):
            with self.subTest(filename=filename):
                candidate = self.directory / filename
                candidate.write_text("SELECT 1;", encoding="utf-8")
                try:
                    with self.assertRaisesRegex(ConfigError, message):
                        self.load()
                finally:
                    candidate.unlink()

    def test_file_gap_flatness_and_traversal(self):
        file = self.directory / "2.sqm"
        file.unlink()
        with self.assertRaisesRegex(ConfigError, "missing 2.sqm"):
            self.load()
        file.write_text("SELECT 1;", encoding="utf-8")
        (self.directory / "nested").mkdir()
        with self.assertRaisesRegex(ConfigError, "not a link or directory"):
            self.load()
        with self.assertRaisesRegex(ConfigError, "project-relative"):
            self.load(BASE.replace("sources/migrations", "../migrations"))

    def test_rejects_file_and_directory_symlinks(self):
        try:
            (self.root / "alias").symlink_to(self.directory, target_is_directory=True)
            (self.directory / "ancillary.txt").symlink_to(self.root / "seed.sql")
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlinks unavailable: {exc}")
        with self.assertRaisesRegex(ConfigError, "cannot contain symbolic links"):
            self.load(BASE.replace("sources/migrations", "alias"))
        with self.assertRaisesRegex(ConfigError, "not a link or directory"):
            self.load()
        (self.directory / "ancillary.txt").unlink()
        (self.directory / "1.sqm").unlink()
        (self.directory / "1.sqm").symlink_to(self.directory / "2.sqm")
        with self.assertRaisesRegex(ConfigError, "not a link or directory"):
            self.load()

    def test_read_limits_and_extensions_are_shared_with_explicit_migrations(self):
        expected = "total SQL inputs exceed"
        with patch("upgradebraid.manifest.MAX_PROJECT_SQL_BYTES", 12):
            with self.assertRaisesRegex(ConfigError, expected):
                self.load()
        extra = '\n[[migration]]\nfrom=1\nto=4\nfile="sources/migrations/3.sqm"\n'
        with self.assertRaisesRegex(ConfigError, "project-relative .sql"):
            self.load(BASE + extra)
        with self.assertRaisesRegex(ConfigError, "project-relative .sql"):
            self.load(BASE.replace('schema="schema.sql"', 'schema="sources/migrations/3.sqm"'))
        for payload, match in ((b"\xff", "UTF-8"), (b"x" * (MAX_SCRIPT_BYTES + 1), "exceeds")):
            with self.subTest(match=match):
                (self.directory / "1.sqm").write_bytes(payload)
                with self.assertRaisesRegex(ConfigError, match):
                    self.load()

    def test_directory_count_and_edges_are_bounded(self):
        with patch("upgradebraid.manifest.MAX_LAYOUT_ENTRIES", 2):
            with self.assertRaisesRegex(ConfigError, "exceeds 2 entries"):
                self.load()
        with self.assertRaisesRegex(ConfigError, "256-edge limit"):
            self.load(BASE.replace("target=4", "target=2147483647"))
        with self.assertRaisesRegex(ConfigError, "layout.first_version must be an integer"):
            self.load(BASE + "first_version=4\n")


if __name__ == "__main__":
    unittest.main()
