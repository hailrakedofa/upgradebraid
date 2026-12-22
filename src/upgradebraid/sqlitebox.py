"""Execute trusted SQL on disposable in-memory SQLite databases.

This is a migration rehearsal backend, not a sandbox for untrusted SQL.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import re
import sqlite3

from .compare import Snapshot, capture
from .manifest import Edge, Fixture, Script


DEFAULT_STEPS = 10_000_000
MAX_VALUE_BYTES = 8 * 1024 * 1024
MAX_DATABASE_BYTES = 64 * 1024 * 1024
MAX_STATEMENT_SCAN_CHARS = 16 * 1024 * 1024
# Skip quotes and comments when looking for *candidate* terminators; let
# SQLite decide whether a candidate finishes a statement (e.g. in triggers).
_SQL_TOKENS = re.compile(
    r"""--[^\n]*|/\*.*?(?:\*/|\Z)|'(?:[^']|'')*(?:'|\Z)|"""
    r'''"(?:[^"]|"")*(?:"|\Z)|`(?:[^`]|``)*(?:`|\Z)|\[[^\]]*(?:\]|\Z)|;''',
    re.S,
)
_SELECT_ACTIONS = frozenset({
    sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE,
})
_UNSUPPORTED_ACTIONS = {
    sqlite3.SQLITE_ATTACH: "attaching databases",
    sqlite3.SQLITE_DETACH: "detaching databases",
    sqlite3.SQLITE_PRAGMA: "PRAGMA statements",
    sqlite3.SQLITE_TRANSACTION: "explicit transactions",
    sqlite3.SQLITE_SAVEPOINT: "explicit savepoints",
}
_TEMP_CATALOG = frozenset({"sqlite_temp_master", "sqlite_schema", "sqlite_temp_schema", "sqlite_master"})
_EXTERNAL_FUNCTIONS = frozenset({"load_extension", "readfile", "writefile"})


class ExecutionError(ValueError):
    """A fixture, migration or observation could not be rehearsed."""


class UnsupportedError(ExecutionError):
    """SQL falls outside the rehearsal execution model."""


class BudgetError(ExecutionError):
    """SQLite exhausted a rehearsal step, value, or database size limit."""


def _statements(sql: str) -> Iterator[str]:
    start = 0
    scanned = 0
    for token in _SQL_TOKENS.finditer(sql):
        if token.group() != ";":
            continue
        end = token.end()
        # Complete-statement checks repeatedly scan a trigger's prefix. Bound
        # this work too; it runs outside SQLite's VM progress callback.
        scanned += end - start
        if scanned > MAX_STATEMENT_SCAN_CHARS:
            raise BudgetError(
                "SQLite statement scan budget exhausted; split large SQL scripts "
                "or shorten trigger bodies"
            )
        stmt = sql[start:end]
        if sqlite3.complete_statement(stmt):
            yield stmt
            start = end
    if sql[start:].strip():
        yield sql[start:]


@contextmanager
def _operation(
    conn: sqlite3.Connection,
    step_budget: int,
    *,
    read_only: bool = False,
    user_sql: bool = False,
) -> Iterator[None]:
    if type(step_budget) is not int or step_budget < 1:
        raise ExecutionError("step budget must be a positive integer")
    # SQLite can restart interval accounting between statements. A coarser
    # interval would never report the work of short statements individually,
    # allowing an arbitrarily long script of them to slip past the budget.
    steps = 0
    exhausted = False
    restriction = ""

    def progress() -> int:
        nonlocal steps, exhausted
        steps += 1
        exhausted = steps >= step_budget
        return int(exhausted)

    def authorize(
        action: int, first: str | None, second: str | None,
        database: str | None, _owner: str | None,
    ) -> int:
        nonlocal restriction
        if action in (sqlite3.SQLITE_CREATE_VTABLE, sqlite3.SQLITE_DROP_VTABLE):
            restriction = "virtual table creation/removal (such as FTS5 or RTree) is unsupported"
        elif action in _UNSUPPORTED_ACTIONS:
            restriction = f"{_UNSUPPORTED_ACTIONS[action]} are not supported"
        elif database == "temp" and not (
            # SQLite's ALTER TABLE implementation queries and updates its
            # internal temporary catalog even when no TEMP objects exist.
            action in (sqlite3.SQLITE_READ, sqlite3.SQLITE_UPDATE) and first in _TEMP_CATALOG
        ):
            restriction = "temporary schema objects are not supported; use main in-memory tables"
        elif action == sqlite3.SQLITE_FUNCTION and (second or "").lower() in _EXTERNAL_FUNCTIONS:
            restriction = f"external SQL function {second!r} is not supported"
        elif read_only and action not in _SELECT_ACTIONS:
            restriction = "observations must be a read-only SELECT"
        else:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    conn.set_progress_handler(progress, 1)
    if user_sql or read_only:
        conn.set_authorizer(authorize)
    try:
        yield
    except sqlite3.Error as exc:
        if exhausted:
            raise BudgetError(f"SQLite step budget exhausted ({step_budget:,} VM steps)") from exc
        if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
            raise BudgetError(f"SQLite database size limit exceeded ({MAX_DATABASE_BYTES:,} bytes)") from exc
        if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_TOOBIG:
            raise BudgetError(f"SQLite value or row exceeds the {MAX_VALUE_BYTES:,}-byte limit") from exc
        if restriction:
            raise UnsupportedError(restriction) from exc
        if user_sql and str(exc) == "cannot VACUUM from within a transaction":
            raise UnsupportedError("VACUUM is not supported inside the rehearsal transaction") from exc
        raise ExecutionError(str(exc)) from exc
    finally:
        if user_sql or read_only:
            conn.set_authorizer(None)
        conn.set_progress_handler(None, 0)


def _run_script(conn: sqlite3.Connection, script: Script, step_budget: int) -> None:
    # Scripts can return rows (including from DML RETURNING), but their values
    # aren't observations. Drain the cursor without decoding discarded TEXT.
    previous_factory = conn.text_factory
    conn.text_factory = bytes
    try:
        with _operation(conn, step_budget, user_sql=True):
            for number, stmt in enumerate(_statements(script.sql), 1):
                try:
                    # Stepping is necessary for SELECTs and statements with RETURNING.
                    with _closed_cursor(conn.execute(stmt)) as cursor:
                        for _ in cursor:
                            pass
                except sqlite3.Error as exc:
                    # The operation translates authorizer/progress errors outside this
                    # block, so append the statement number after translation below.
                    exc.add_note(f"SQL statement {number}")
                    raise
    finally:
        conn.text_factory = previous_factory


@contextmanager
def _closed_cursor(cursor: sqlite3.Cursor) -> Iterator[sqlite3.Cursor]:
    try:
        yield cursor
    finally:
        cursor.close()


def _apply_script(conn: sqlite3.Connection, script: Script, label: str, steps: int) -> None:
    try:
        _run_script(conn, script, steps)
    except ExecutionError as exc:
        notes = getattr(exc.__cause__, "__notes__", ())
        statement = f", {notes[0]}" if notes else ""
        raise type(exc)(f"{label} ({script.name}{statement}): {exc}") from exc


@contextmanager
def _transaction(conn: sqlite3.Connection) -> Iterator[None]:
    if conn.in_transaction:
        raise ExecutionError("expected an idle rehearsal connection, found an open transaction")
    try:
        conn.execute("BEGIN")
        yield
        conn.commit()
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise


def _validate_db(conn: sqlite3.Connection, label: str, expected: int, steps: int) -> None:
    try:
        with _operation(conn, steps):
            if conn.execute("PRAGMA foreign_keys").fetchone() != (1,):
                raise ExecutionError("expected SQLite foreign key enforcement to be on")
            if conn.execute("PRAGMA user_version").fetchone() != (expected,):
                raise ExecutionError(f"could not set SQLite user_version to {expected}")
            with _closed_cursor(conn.execute("PRAGMA foreign_key_check")) as cursor:
                violation = cursor.fetchone()
            if violation is not None:
                table, _rowid, target, constraint = violation
                raise ExecutionError(
                    f"foreign key check failed: table {table!r}, parent {target!r}, "
                    f"constraint index {constraint}"
                )
            with _closed_cursor(conn.execute("PRAGMA quick_check(1)")) as cursor:
                check = cursor.fetchone()
            if check != ("ok",):
                raise ExecutionError(f"SQLite quick_check failed: {check[0] if check else 'no result'}")
    except ExecutionError as exc:
        raise type(exc)(f"{label}: {exc}") from exc


def _version(value: int) -> int:
    if type(value) is not int or not 1 <= value <= 2**31 - 1:
        raise ExecutionError("expected a positive 32-bit SQLite user_version")
    return value


def _set_version(conn: sqlite3.Connection, version: int) -> None:
    conn.execute(f"PRAGMA user_version = {_version(version)}")


@contextmanager
def _connection() -> Iterator[sqlite3.Connection]:
    # Disable the statement cache: a previously prepared statement must not
    # outlive the authorizer policy used for that phase.
    conn = sqlite3.connect(":memory:", isolation_level=None, cached_statements=0)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA temp_store = MEMORY")
        page_size = conn.execute("PRAGMA page_size").fetchone()[0]
        conn.execute(f"PRAGMA max_page_count = {MAX_DATABASE_BYTES // page_size}")
        conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_VALUE_BYTES)
        yield conn
    finally:
        conn.close()


@contextmanager
def seed_database(
    fixture: Fixture, *, step_budget: int = DEFAULT_STEPS,
) -> Iterator[sqlite3.Connection]:
    """Run both fixture scripts in one transaction. Close after use."""
    with _connection() as conn:
        label = f"fixture {fixture.name!r} at v{fixture.version}"
        try:
            with _transaction(conn):
                _apply_script(conn, fixture.schema, f"{label} schema", step_budget)
                _apply_script(conn, fixture.seed, f"{label} seed", step_budget)
                _set_version(conn, fixture.version)
                _validate_db(conn, f"{label} integrity check", fixture.version, step_budget)
        except sqlite3.Error as exc:
            raise ExecutionError(f"{label}: {exc}") from exc
        yield conn


@contextmanager
def clone_database(
    source: sqlite3.Connection, *, step_budget: int = DEFAULT_STEPS,
) -> Iterator[sqlite3.Connection]:
    """Clone the committed main database into a new in-memory connection.

    SQLite's backup API does not execute SQL VM steps, so the step budget
    applies to backup metadata reads, not to the page copy itself.
    """
    if source.in_transaction:
        raise ExecutionError("cannot clone a rehearsal database with an open transaction")
    try:
        with _operation(source, step_budget):
            version = source.execute("PRAGMA user_version").fetchone()[0]
        _version(version)
    except ExecutionError as exc:
        raise type(exc)(f"clone source: {exc}") from exc

    # Do not enter SQLite's busy retry loop if a caller violates the API's
    # expectation that the source is an idle, privately owned in-memory DB.
    def progress(status: int, _remaining: int, _total: int) -> None:
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise ExecutionError("could not clone a busy or locked rehearsal database")

    with _connection() as target:
        try:
            source.backup(target, pages=256, progress=progress, sleep=0)
            if target.execute("PRAGMA user_version").fetchone() != (version,):
                raise ExecutionError("clone did not preserve SQLite user_version")
        except sqlite3.Error as exc:
            raise ExecutionError(f"could not clone rehearsal database: {exc}") from exc
        yield target


def apply_migration(
    conn: sqlite3.Connection, edge: Edge, *, step_budget: int = DEFAULT_STEPS,
) -> None:
    """Apply one declared, forward-only step or roll back the entire step."""
    label = f"migration v{edge.source} -> v{edge.target}"
    try:
        if _version(edge.source) >= _version(edge.target):
            raise ExecutionError(f"{label}: expected a forward version transition")
        with _transaction(conn):
            actual = conn.execute("PRAGMA user_version").fetchone()[0]
            if actual != edge.source:
                raise ExecutionError(f"{label}: expected SQLite user_version {edge.source}, found {actual}")
            if conn.execute("PRAGMA foreign_keys").fetchone() != (1,):
                raise ExecutionError(f"{label}: expected SQLite foreign key enforcement to be on")
            _apply_script(conn, edge.script, label, step_budget)
            _set_version(conn, edge.target)
            _validate_db(conn, f"{label} integrity check ({edge.script.name})", edge.target, step_budget)
    except sqlite3.Error as exc:
        raise ExecutionError(f"{label} ({edge.script.name}): {exc}") from exc


def observe(
    conn: sqlite3.Connection, query: str, *, key: tuple[str, ...] = (),
    max_rows: int = 10_000, step_budget: int = DEFAULT_STEPS,
) -> Snapshot:
    """Capture a read-only SELECT, including any SQLite work done on fetch."""
    previous_factory = conn.text_factory
    conn.text_factory = str
    try:
        with _operation(conn, step_budget, read_only=True):
            with _closed_cursor(conn.execute(query)) as cursor:
                if cursor.description is None:
                    raise ExecutionError("observation must be a single SELECT returning a result set")
                return capture(cursor, key=key, max_rows=max_rows)
    finally:
        conn.text_factory = previous_factory
