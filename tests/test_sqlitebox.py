"""Execution-layer tests use real, disposable SQLite connections."""
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3
import unittest

from upgradebraid.manifest import Edge, Fixture, Script, load_manifest
from upgradebraid.runner import check
from upgradebraid.sqlitebox import (
    BudgetError, ExecutionError, UnsupportedError, apply_migration, clone_database,
    observe, seed_database,
)


def fixture(
    schema="CREATE TABLE reading(id INTEGER PRIMARY KEY, position INTEGER)",
    seed="INSERT INTO reading VALUES (1, 0), (2, 42)",
):
    return Fixture(
        "existing-library", 1, Script("schema.sql", schema), Script("seed.sql", seed),
    )


def edge(sql, source=1, target=2):
    return Edge(source, target, Script("upgrade.sql", sql))


class SQLiteBoxTests(unittest.TestCase):
    def test_seed_version_and_foreign_keys(self):
        with seed_database(fixture()) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (1,))
            self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone(), (1,))
            self.assertEqual(conn.execute("PRAGMA temp_store").fetchone(), (2,))
            self.assertEqual(observe(conn, "SELECT * FROM reading", key=("id",)).count, 2)
        with self.assertRaises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")

    def test_forks_are_independent_and_close_on_exit(self):
        with seed_database(fixture()) as origin:
            with clone_database(origin) as first, clone_database(origin) as second:
                self.assertEqual(first.execute("PRAGMA foreign_keys").fetchone(), (1,))
                self.assertEqual(first.execute("PRAGMA user_version").fetchone(), (1,))
                apply_migration(first, edge("UPDATE reading SET position = 99 WHERE id = 1"))
                apply_migration(second, edge("DELETE FROM reading WHERE id = 2", target=3))
                self.assertEqual(first.execute("SELECT * FROM reading").fetchall(), [(1, 99), (2, 42)])
                self.assertEqual(second.execute("SELECT * FROM reading").fetchall(), [(1, 0)])
                self.assertEqual(origin.execute("SELECT * FROM reading").fetchall(), [(1, 0), (2, 42)])
                self.assertEqual(first.execute("PRAGMA user_version").fetchone(), (2,))
                self.assertEqual(second.execute("PRAGMA user_version").fetchone(), (3,))
                self.assertEqual(origin.execute("PRAGMA user_version").fetchone(), (1,))
            with self.assertRaises(sqlite3.ProgrammingError):
                first.execute("SELECT 1")

    def test_complete_trigger_plus_quoted_and_commented_semicolons(self):
        data = fixture(
            """CREATE TABLE reading(id INTEGER PRIMARY KEY, position INT);
            CREATE TABLE [semi;log]("when;at" TEXT, `old;pos` INT);
            -- These punctuation marks are inside a comment: ; ' ` [
            CREATE TRIGGER after_pos AFTER UPDATE ON reading BEGIN
              INSERT INTO [semi;log] VALUES ('before;it''s ok', OLD.position);
              /* semicolon ; and unpaired ' */ INSERT INTO [semi;log] VALUES ('after;', NEW.position);
            END;""",
            "/* initial states */ INSERT INTO reading VALUES (1, 0); INSERT INTO reading VALUES (2, 1)",
        )
        with seed_database(data) as conn:
            apply_migration(conn, edge("UPDATE reading SET position=4 WHERE id=1; -- ; trailing"))
            self.assertEqual(
                conn.execute('SELECT "when;at", `old;pos` FROM [semi;log] ORDER BY rowid').fetchall(),
                [("before;it's ok", 0), ("after;", 4)],
            )

    def test_rename_table_and_column_with_dependent_view(self):
        data = fixture(
            "CREATE TABLE reading(id INTEGER PRIMARY KEY, position INTEGER); "
            "CREATE VIEW saved AS SELECT id, position FROM reading",
        )
        with seed_database(data) as conn:
            apply_migration(conn, edge("ALTER TABLE reading RENAME TO bookmark"))
            self.assertEqual(conn.execute("SELECT * FROM bookmark").fetchall(), [(1, 0), (2, 42)])
            self.assertEqual(conn.execute("SELECT * FROM saved").fetchall(), [(1, 0), (2, 42)])
            apply_migration(conn, edge("ALTER TABLE bookmark RENAME COLUMN position TO progress", 2, 3))
            self.assertEqual(conn.execute("SELECT progress FROM bookmark").fetchall(), [(0,), (42,)])
            self.assertEqual(conn.execute("SELECT * FROM saved").fetchall(), [(1, 0), (2, 42)])
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (3,))

    def test_constraint_failure_aborts_entire_edge_and_keeps_version(self):
        with seed_database(fixture()) as conn:
            with self.assertRaisesRegex(ExecutionError, r"v1 -> v2.*upgrade.sql, SQL statement 2.*UNIQUE"):
                apply_migration(conn, edge(
                    "UPDATE reading SET position=4 WHERE id=1; INSERT INTO reading VALUES(2,8);"
                ))
            self.assertFalse(conn.in_transaction)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (1,))
            self.assertEqual(conn.execute("SELECT position FROM reading WHERE id=1").fetchone(), (0,))
            apply_migration(conn, edge("UPDATE reading SET position=8 WHERE id=1"))
            self.assertEqual(conn.execute("SELECT position FROM reading WHERE id=1").fetchone(), (8,))

    def test_deferred_foreign_keys_can_be_fixed_before_commit(self):
        data = fixture("""
        CREATE TABLE library(id INTEGER PRIMARY KEY);
        CREATE TABLE bookmark(id INTEGER, library_id INTEGER REFERENCES library
             DEFERRABLE INITIALLY DEFERRED);
        """, "INSERT INTO bookmark VALUES (5, 10); INSERT INTO library VALUES (10)")
        with seed_database(data) as conn:
            apply_migration(conn, edge("UPDATE bookmark SET library_id=20; INSERT INTO library VALUES (20)"))
            self.assertEqual(conn.execute("SELECT * FROM bookmark").fetchone(), (5, 20))

    def test_unresolved_deferred_foreign_key_rolls_back_schema_and_data(self):
        data = fixture("""
        CREATE TABLE library(id INTEGER PRIMARY KEY);
        CREATE TABLE bookmark(id INTEGER, library_id INTEGER REFERENCES library
             DEFERRABLE INITIALLY DEFERRED);
        """, "INSERT INTO library VALUES (10); INSERT INTO bookmark VALUES (5, 10)")
        with seed_database(data) as conn:
            with self.assertRaisesRegex(ExecutionError, r"foreign key check failed.*bookmark.*library"):
                apply_migration(conn, edge("CREATE TABLE untouched(a); UPDATE bookmark SET library_id=20"))
            self.assertEqual(conn.execute("SELECT * FROM bookmark").fetchone(), (5, 10))
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (1,))
            self.assertIsNone(conn.execute("SELECT name FROM sqlite_schema WHERE name='untouched'").fetchone())

    def test_invalid_foreign_key_in_fixture_reported_as_fixture_problem(self):
        data = fixture("""
        CREATE TABLE library(id INTEGER PRIMARY KEY);
        CREATE TABLE bookmark(library_id INTEGER REFERENCES library DEFERRABLE INITIALLY DEFERRED);
        """, "INSERT INTO bookmark VALUES (10)")
        with self.assertRaisesRegex(ExecutionError, r"fixture 'existing-library' at v1 integrity check.*foreign key"):
            with seed_database(data):
                self.fail("invalid fixture yielded a connection")

    def test_broken_schema_names_file_and_sql_statement(self):
        with self.assertRaisesRegex(ExecutionError, r"fixture .* schema \(schema.sql, SQL statement 2\)"):
            with seed_database(fixture("CREATE TABLE demo(i); NOT SQL")):
                self.fail("invalid schema yielded a connection")

    def test_wrong_source_and_version_tampering(self):
        with seed_database(fixture()) as conn:
            with self.assertRaisesRegex(ExecutionError, "expected SQLite user_version 2, found 1"):
                apply_migration(conn, edge("DELETE FROM reading", source=2, target=3))
            with self.assertRaisesRegex(ExecutionError, "PRAGMA statements are not supported"):
                apply_migration(conn, edge("PRAGMA user_version=60; DELETE FROM reading"))
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (1,))
            self.assertEqual(conn.execute("SELECT count(*) FROM reading").fetchone(), (2,))

    def test_connection_pragmas_and_transaction_owned_by_harness(self):
        for sql, notice in (
            ("BEGIN; SELECT 1; COMMIT;", "explicit transactions"),
            ("SAVEPOINT test; SELECT 1; RELEASE test;", "explicit savepoints"),
            ("PRAGMA foreign_keys=OFF", "PRAGMA statements"),
            ("CREATE TEMP TABLE accidental(id INT)", "temporary schema"),
        ):
            with self.subTest(sql=sql), seed_database(fixture()) as conn:
                with self.assertRaisesRegex(UnsupportedError, notice):
                    apply_migration(conn, edge(sql))
                self.assertFalse(conn.in_transaction)
                self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone(), (1,))

    def test_prevent_accidental_attach_and_vacuum_copy(self):
        # Denied before SQLite attempts to open the file. Use a path guaranteed
        # not to exist in the checkout and assert there are no added files.
        from pathlib import Path
        path = Path("__upgradebraid_test_unopened__.db")
        self.assertFalse(path.exists())
        with seed_database(fixture()) as conn:
            with self.assertRaisesRegex(UnsupportedError, "attaching databases are not supported"):
                apply_migration(conn, edge(f"ATTACH DATABASE '{path}' AS accessory"))
            with self.assertRaisesRegex(UnsupportedError, r"VACUUM.*transaction"):
                apply_migration(conn, edge(f"VACUUM INTO '{path}'"))
        self.assertFalse(path.exists())

    def _check_virtual_module(self, declaration):
        statement = f"CREATE VIRTUAL TABLE native_search USING {declaration}"
        with closing(sqlite3.connect(":memory:")) as native:
            try:
                native.execute(statement)
            except sqlite3.OperationalError as exc:
                if "no such module" in str(exc):
                    self.skipTest(f"{declaration} not compiled into this SQLite runtime")
                raise
            native.execute("DROP TABLE native_search")

        notice = "virtual table creation/removal"
        with seed_database(fixture()) as conn:
            with self.assertRaisesRegex(UnsupportedError, notice):
                apply_migration(conn, edge(statement))
            conn.execute(statement)
            with self.assertRaisesRegex(UnsupportedError, notice):
                apply_migration(conn, edge("DROP TABLE native_search"))
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (1,))

        root = Path(__file__).resolve().parents[1]
        manifest = load_manifest(root / "examples" / "listen-later" / "fixed.toml")
        first = manifest.fixtures[0]
        changed = replace(first, seed=replace(first.seed, sql=f"{first.seed.sql}\n;{statement}"))
        seeded = check(replace(manifest, fixtures=(changed, *manifest.fixtures[1:])))
        self.assertEqual(seeded.exit_code, 2)
        self.assertIn(notice, seeded.fixtures[0].issues[0].message)
        first_edge = manifest.migrations[0]
        changed_edge = replace(first_edge, script=replace(first_edge.script, sql=statement))
        migrated = check(replace(manifest, migrations=(changed_edge, *manifest.migrations[1:])))
        self.assertEqual(migrated.exit_code, 2)
        issues = [issue for f in migrated.fixtures for route in f.routes for issue in route.issues]
        self.assertTrue(issues)
        self.assertTrue(all(issue.status == "incomplete" and notice in issue.message for issue in issues))

    def test_fts5_virtual_tables_are_explicitly_unsupported(self):
        self._check_virtual_module("fts5(content)")

    def test_rtree_virtual_tables_are_explicitly_unsupported(self):
        self._check_virtual_module("rtree(id, min_x, max_x)")

    def test_observe_allows_select_cte_but_no_writes(self):
        with seed_database(fixture()) as conn:
            result = observe(conn, """WITH RECURSIVE s(n) AS (
                VALUES(1) UNION ALL SELECT n+1 FROM s WHERE n<10
            ) SELECT n FROM s""")
            self.assertEqual(result.count, 10)
            for sql in (
                "UPDATE reading SET position=99 RETURNING id",
                "WITH c AS (SELECT 1) DELETE FROM reading WHERE id IN c RETURNING id",
                "PRAGMA user_version", "SELECT 1; DELETE FROM reading",
            ):
                with self.subTest(sql=sql), self.assertRaises(ExecutionError):
                    observe(conn, sql)
            self.assertEqual(conn.execute("SELECT * FROM reading").fetchall(), [(1, 0), (2, 42)])
            apply_migration(conn, edge("UPDATE reading SET position=8 WHERE id=1"))
            self.assertEqual(conn.execute("SELECT position FROM reading WHERE id=1").fetchone(), (8,))

    def test_returning_drains_legacy_non_utf8_without_decoding(self):
        data = fixture(
            "CREATE TABLE reading(id INTEGER PRIMARY KEY, payload TEXT)",
            "INSERT INTO reading VALUES (1, 'café'), (2, CAST(X'80' AS TEXT)) RETURNING payload",
        )
        with seed_database(data) as origin, clone_database(origin) as conn:
            apply_migration(conn, edge("UPDATE reading SET id = id+10 RETURNING payload"))
            self.assertIs(conn.text_factory, str)
            self.assertEqual(conn.execute("SELECT id, hex(payload) FROM reading ORDER BY id").fetchall(),
                             [(11, "636166C3A9"), (12, "80")])
            self.assertEqual(observe(conn, "SELECT id, hex(payload) FROM reading").count, 2)
            self.assertEqual(conn.execute("SELECT payload FROM reading WHERE id=11").fetchone(), ("café",))
            with self.assertRaisesRegex(ExecutionError, "UTF-8"):
                observe(conn, "SELECT payload FROM reading ORDER BY id")
            self.assertIs(conn.text_factory, str)

    def test_returning_followed_by_real_sql_failure_rolls_back(self):
        data = fixture("CREATE TABLE reading(id INTEGER PRIMARY KEY, payload TEXT)",
                       "INSERT INTO reading VALUES (1, CAST(X'80' AS TEXT))")
        with seed_database(data) as conn:
            with self.assertRaisesRegex(ExecutionError, r"SQL statement 2.*UNIQUE"):
                apply_migration(conn, edge("UPDATE reading SET id=2 RETURNING payload;"
                                           "INSERT INTO reading VALUES (2, 'duplicate');"))
            self.assertIs(conn.text_factory, str)
            self.assertEqual(conn.execute("SELECT id, hex(payload) FROM reading").fetchall(), [(1, "80")])
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (1,))

    def test_budget_during_iteration_not_only_prepare(self):
        with seed_database(fixture()) as conn:
            with self.assertRaisesRegex(BudgetError, "step budget exhausted"):
                observe(conn, """WITH RECURSIVE s(n) AS (
                    VALUES(1) UNION ALL SELECT n+1 FROM s WHERE n<1000000
                ) SELECT n FROM s""", step_budget=100)
            self.assertEqual(observe(conn, "SELECT 42").count, 1)

    def test_many_short_statements_share_one_script_budget(self):
        with seed_database(fixture()) as origin:
            with clone_database(origin) as conn:
                short = "UPDATE reading SET position=8 WHERE id=1; SELECT 1; SELECT 2;"
                apply_migration(conn, edge(short), step_budget=10000)
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (2,))
                self.assertEqual(conn.execute("SELECT position FROM reading WHERE id=1").fetchone(), (8,))
            with clone_database(origin) as conn:
                long = "UPDATE reading SET position=8 WHERE id=1;" + "SELECT 1;" * 100000
                with self.assertRaisesRegex(BudgetError, r"upgrade.sql.*step budget exhausted"):
                    apply_migration(conn, edge(long), step_budget=10000)
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (1,))
                self.assertEqual(conn.execute("SELECT position FROM reading WHERE id=1").fetchone(), (0,))

    def test_budget_rollback_when_migration_cannot_finish(self):
        with seed_database(fixture()) as conn:
            with self.assertRaisesRegex(BudgetError, r"upgrade.sql.*step budget exhausted"):
                apply_migration(conn, edge("""UPDATE reading SET position=7 WHERE id=1;
                WITH RECURSIVE s(n) AS (VALUES(10) UNION ALL SELECT n+1 FROM s WHERE n<1000000)
                INSERT INTO reading SELECT n, n FROM s;"""), step_budget=500)
            self.assertEqual(conn.execute("SELECT * FROM reading").fetchall(), [(1, 0), (2, 42)])
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (1,))

    def test_large_script_statement_scan_is_bounded(self):
        with seed_database(fixture()) as conn:
            script = ("CREATE TRIGGER giant AFTER INSERT ON reading BEGIN "
                      + " SELECT 1;" * 2200 + " END;")
            with self.assertRaisesRegex(BudgetError, r"upgrade.sql.*statement scan budget exhausted"):
                apply_migration(conn, edge(script))
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (1,))

    def test_value_and_database_limits_fail_closed(self):
        with seed_database(fixture()) as origin, clone_database(origin) as conn:
            max_pages = conn.execute("PRAGMA max_page_count").fetchone()[0]
            self.assertEqual(max_pages * conn.execute("PRAGMA page_size").fetchone()[0], 64 * 1024**2)
            with self.assertRaisesRegex(BudgetError, "value or row exceeds"):
                observe(conn, "SELECT zeroblob(9000000)")
            # Lower the cap directly to exercise SQLITE_FULL without allocating
            # 64 MiB during every test run. A manifest cannot alter this cap.
            conn.execute("PRAGMA max_page_count=16")
            with self.assertRaisesRegex(BudgetError, "database size limit exceeded"):
                apply_migration(conn, edge("CREATE TABLE notes(b); INSERT INTO notes VALUES(zeroblob(100000))"))
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (1,))

    def test_explicit_invalid_budget_and_uncommitted_clone_do_not_hang(self):
        for bad in (False, 0, -1, 2.5):
            with self.subTest(bad=bad), self.assertRaisesRegex(ExecutionError, "positive integer"):
                with seed_database(fixture(), step_budget=bad):
                    self.fail("budget accepted")
        with seed_database(fixture()) as conn:
            conn.execute("BEGIN")
            with self.assertRaisesRegex(ExecutionError, "open transaction"):
                with clone_database(conn):
                    self.fail("uncommitted source accepted")
            self.assertTrue(conn.in_transaction)
            conn.rollback()


if __name__ == "__main__":
    unittest.main()
