# How a rehearsal runs

A rehearsal reads **trusted, reviewed** SQL files belonging to the project. It does not ingest a database dump, reach a service or inspect your machine for application data. All database work is in SQLite in the current Python interpreter. Reports may contain sample values, so use invented fixtures and inspect what you share.

1. Load all referenced scripts once; resolve and validate the forward graph. Count complete paths before enumerating them. A cap rejects the graph rather than truncating it. Every declared edge must be reachable from a fixture and lead to the target.
2. For each fixture, create an in-memory database. Run its schema and seed in one tool-owned transaction, set `PRAGMA user_version` to the declared origin, then check foreign keys and SQLite quick integrity. Capture baseline queries once.
3. For each route, use SQLite's backup API to clone that same committed origin. Apply one edge per transaction with foreign-key enforcement enabled. A statement error, failed constraint or integrity check rolls that edge back. After an accepted edge, its target version and changes commit together.
4. At each declared checkpoint, run a read-only query and compare its typed rows. At the target, compare convergence queries against the designated route. A failed edge stops that route, not other independent paths. Keep both failures and missing coverage in the report.
5. Close each temporary connection. No SQL is executed by `plan`.

This model does not reproduce wrapper-specific transaction boundaries, native callbacks, application-defined SQL functions/collations, external extensions, the device's SQLite binary, live locks, filesystem crash recovery, downgrades or storage pressures. Scripts containing transaction/savepoint control, PRAGMA directives, database attachment, TEMP schema objects or VACUUM are unsupported. Do not strip runner-relevant steps merely to turn a test green. Keep your actual application migration tests.

### Virtual tables and legacy TEXT

Virtual-table creation and removal are explicitly unsupported, including FTS5 full-text indexes and RTree indexes. These modules can perform internal operations outside this harness's declared transaction/statement policy. Even if native SQLite on the same machine can create the table, that fixture or edge is marked **incomplete**, not a broken schema and not a pass. No production database is accepted for bypassing this limitation.

SQL scripts may legitimately return rows the harness does not observe. These rows are fully drained so statements and later errors are not skipped; discarded TEXT values are not decoded just for reporting. Observation queries still require actually selected TEXT to be valid UTF-8. For synthetic fixtures representing legacy bytes, deliberately compare `hex(payload)` or `CAST(payload AS BLOB)` if byte preservation is the intended contract. UpgradeBraid does not silently re-label invalid text as a blob.

A trusted script that intentionally uses SQLite randomness or current time can produce different records on identical routes. Avoid volatile columns in a stability contract unless nondeterminism is what you are testing. A pass is evidence about these fixtures and queries, not an assertion that omitted data or schema objects match.

## Bounds

| Limit | Default / behavior |
|---|---|
| Manifest and scripts | 256 KiB manifest; 2 MiB per unique SQL file; 16 MiB total unique files |
| Graph | 64 fixtures, 256 directed edges, 64 contracts; 64 fixture×routes by default, hard maximum 4,096 via `--max-routes` |
| Work matrix | 10,000 checkpoint/reference observations per selected run |
| SQLite VM | Progress budget of 10,000,000 VM steps for each script/check/query, adjustable with `--step-budget`; not a wall-clock timeout |
| SQLite database | Per connection, at most 64 MiB of main database pages; 8 MiB SQLite single-value/encoded-row limit; temp store is in memory |
| Query result | `--max-rows` defaults to 10,000, maximum 100,000; 256 columns, 1,000,000 cells, 16 Mi TEXT code points + BLOB bytes per projection |
| Retained reference projections | Per fixture, 1,000,000 cells and 16 Mi TEXT code points + BLOB bytes combined; this is not a process-memory promise |
| Evidence | `--samples` defaults to 3 witnesses per comparison (0–100), capped at 200 witnesses across the report. Full difference counts are kept. Preview at most 120 text code points/blob bytes per cell |
| Statement boundary parsing | 16 Mi cumulative characters inspected at semicolon boundaries for one script |

The progress callback counts each VM step within an operation, including cumulative work across short statements, cursor iteration and integrity checks. Blocking calls and internal SQLite allocation/backup operations are not VM instructions. These bounds help keep ordinary test fixtures manageable; UpgradeBraid is **not a sandbox** or a way to run SQL from parties you do not trust.

## Numeric and text comparison

Use explicit casts in queries when a storage-type change is intentionally irrelevant to the app. Without a cast, INTEGER 1 and REAL 1.0 are different. REAL values use a round-tripping binary64 representation, including signed zero when the driver returns it distinctly. NULL is not empty TEXT; BLOB is not TEXT. Key comparisons are independent of SQLite collation, and row order does not affect evidence. The report compares full values, even when the printed prefix is truncated.
