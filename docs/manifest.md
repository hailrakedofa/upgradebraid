# Manifest v1

A manifest is a UTF-8 TOML document. Unknown keys, duplicate labels and invalid routes are errors, not warnings. See [the complete example](../examples/listen-later/fixed.toml).

```toml
format = 1
[project]
name = "Reading app"
target = 3

[[migration]]
from = 1
to = 3
file = "migrations/v1-to-v3.sql"

[[fixture]]
name = "legacy-shelf"
version = 1
schema = "fixtures/schema-v1.sql"
seed = "fixtures/legacy-shelf.sql"

[[contract]]
name = "items-on-shelf"
mode = "preserve"
key = ["shelf_id", "book_id"]
min_rows = 1
origins = [1]

[contract.queries]
"1" = "SELECT shelf_id, book_id, position FROM shelf_entry"
"3" = "SELECT shelf AS shelf_id, book AS book_id, slot AS position FROM placements"
```

This illustrates the syntax, not a self-contained fixture. The paths and schema names belong to the hypothetical app.

## Data model

- **Project:** one target version per manifest. Versions are positive integers up to 2,147,483,647; an origin must precede the target. Version numbers need not be consecutive.
- **Layout (optional):** `[layout]` can import the original numbered SQLDelight SQLite `.sqm` files in one directory. With a layout, `[[migration]]` becomes optional; explicit shortcuts may supplement, but never override, imported edges. [Full adapter constraints](sqldelight.md).
- **Migration:** one unique forward edge per pair of versions. If the real app supports both v1→v3 and v1→v2→v3, list all three edges. No version edge is inferred from a filename, and a plan is not a prediction of which route a particular framework selects.
- **Fixture:** one schema file and one seed file at a named origin. Two fixtures can share a schema and a migration but express different states. Both files must be nonblank; use a comment-only seed to intentionally start empty. The full plan must exercise every edge, each fixture must reach the target, and reachable dead ends are invalid.
- **Contract:** a named application query with a preservation, convergence, or absence-of-violations rule. `origins` defaults to all fixture versions; choose an explicit subset when a feature is meaningful only for some origins. Every fixture must have at least one applicable contract.
- **Script paths:** project-relative UTF-8 `.sql` files under the manifest directory, using `/` even on Windows. SQL files may have a UTF-8 BOM. Absolute paths, parent traversal and symlinks resolved outside the project are rejected. Refer to a shared script more than once if needed; one run loads it once. The manifest is plain UTF-8 without a BOM.

## Which rule should I write?

**Preserve** compares a fact before and after a change. Supply projection queries for each applicable origin and the target. You may add other versions that at least one applicable path visits. At every such checkpoint, the actual projection is compared with the **origin fixture**, not with the last checkpoint. A failing intermediate assertion still fails the run even if a later migration repairs the value. The first mismatch reports the path from the most recent passing checkpoint. When there are unchecked versions inside that interval, the tool does not guess a single causal edge.

**Converge** compares the final answer to a query that exists only at the target. Supply only the target version. Every selected origin for that contract needs at least two possible paths. Within a fixture, paths are ordered lexicographically by the integer sequence of versions. The first path (e.g. 1→2→3 before 1→3) is a *reference*, not an oracle. Every other path is compared with it; equality is transitive, so the paths need not be compared pairwise. If the reference fails, peers are marked not run for this contract. A different reference is not secretly substituted.

### Assert-empty

Use this rule when you can describe **violations** directly, even if every migration makes the same mistake. One path is sufficient. Each applicable fixture and each declared route is checked independently after its migration reaches the target. Add a query for an optional intermediate version to check arrivals there as well. A fixture *starting* at that version is not checked until it migrates; a checkpoint that no applicable path can reach after an edge is rejected.

```toml
[[contract]]
name = "ready-parcels-have-no-worker"
mode = "assert-empty"
[contract.queries]
"3" = "SELECT id, parcel, worker FROM delivery WHERE state = 'ready' AND worker IS NOT NULL"
```

Return the offending rows, **not** a Boolean or `SELECT COUNT(*)`: even the scalar number zero is one result row. Zero rows pass, one or more fail. A projection error or resource limit yields incomplete evidence even if a prefix of the query returned rows. Include a broken fixture as a positive control; a condition that never matches cannot catch your bug.

Do not set `key` or `min_rows` on this mode. There is no reference or cross-version column comparison. Each query must still use distinct, nonblank column labels. Duplicate occurrences count; the bounded witness list groups identical typed rows with their multiplicities. `--samples 0` suppresses example values, not counts. A shortcut that skips an optional version does not claim to have checked it.

## Projection shape

Queries must each be one read-only statement returning columns, normally an explicit SELECT or WITH…SELECT. Use stable aliases instead of SELECT *. Compared projections (preserve/converge) must expose the same ordered output column labels (case-sensitive); row order is ignored. Separate data type and value are preserved. If a query uses `LIMIT`, add a deterministic ordering/tie-breaker when it changes **which** rows are returned.

- With `key = ["book_id", "shelf_id"]`, keys are typed tuples. Keys must exist, be unique and non-NULL. A changed identity appears as a missing key and an extra key; a stable identity with changed fields is shown as a field-level change. No implicit rowid.
- Without a key (or with `key = []`), the full typed row is the identity and duplicate multiplicity matters. Two copies becoming one is reported as one missing occurrence.
- `min_rows` is the minimum size of the origin/reference expected result, not a filter for the candidate. It defaults to 1 to prevent vacuous passes. Set it to 0 explicitly for allowed empty references. A nonempty reference and empty candidate are a real difference. The minimum counts output rows: a projection of COUNT(*) alone returns one row even for an empty table.
- Focusing on a fixture with `--fixture NAME` is disclosed in the report. It does not make an invalid graph valid, and the full route cap still applies.

Columns or keys that cannot be sensibly compared are not guessed. An absent key or duplicate aliases leaves the projection incomplete; comparable projections with different ordered headers produce a definite contract failure containing both header lists.
