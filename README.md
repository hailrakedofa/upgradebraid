# UpgradeBraid

**Did users who skipped a release get the same data as users who installed every update?**

UpgradeBraid is a local CI tool for maintainers of apps that store data in SQLite. Give it your SQL migrations, small synthetic fixtures and the queries your application actually reads. It replays every declared upgrade path from an identical starting database, then shows which records changed and on which path.

No database server, credentials, runtime dependencies or uploaded fixtures. This is a test harness, not a deployment tool. It never accepts a production database filename.

**Scope:** offline SQL-only rehearsals on invented fixtures. UpgradeBraid does not deploy a migration, execute application callbacks, or certify a mobile database. See the [0.3 verification record](docs/verification-0.3.md) for the tested environments and the [execution model](docs/execution.md) for unsupported SQL.

## A migration that passes a row count

In the included listening app, a saved position of **0 ms** means “started at the beginning”; **NULL** means “never opened.” The upgrade from v1 to v3 splits the old table into a catalog and a playback table. Both upgrade routes finish, create the same schema and leave three rows in each table. Only the shortcut mistakes zero for false.

```text
at-the-beginning  [from v1]
  PASS       1 -> 2 -> 3  (2/2 comparisons)
  FAIL       1 -> 3  (0/2 comparisons)
    FAIL  resume-position at v3 [preserve]: 1 changed, 0 missing, 0 extra (3 -> 3 rows)
      First observed change: 1 -> 3
      key [slug=text "first-light"]  resume_ms: integer 0 -> NULL
```

A separate query for the new shelf also reports two in-progress items on the stepwise route but only one on the shortcut. The other fixtures pass, which tells you which initial state matters.

## Try it from this checkout

Requires Python 3.11+ with its standard `sqlite3` module. These commands work from the source directory; replace `python` with `py -3` on Windows if necessary. No virtual environment or network is needed for the portable build.

```console
python tools/build_portable.py
python dist/upgradebraid.pyz plan examples/listen-later/fixed.toml
python dist/upgradebraid.pyz check examples/listen-later/broken.toml
python dist/upgradebraid.pyz check examples/listen-later/fixed.toml
```

The broken run deliberately returns **1**: all five routes reach v3, seven of nine comparisons pass. The fixed run returns **0**: five routes, nine passing comparisons. To check the sample using SQLite directly, run `python tools/verify_example.py`.

For a normal console command, install from the checkout in a virtual environment with `python -m pip install .`. This may fetch build tools. Installing a locally supplied wheel needs no network:

```console
python -m pip install --no-index --no-deps dist/upgradebraid-0.3.0-py3-none-any.whl
upgradebraid check examples/listen-later/fixed.toml --fixture at-the-beginning
```

The sample SQL is in the source tree, not in the wheel. No package-index publication is assumed.

## What if every upgrade path makes the same mistake?

In the [Delivery Queue example](examples/delivery-queue/README.md), two routes assign a default worker to ready parcels. The routes agree on the same wrong data, so parity alone passes **6/6**. An `assert-empty` rule asks for the specific rows that should never exist:

```sql
SELECT id, parcel, worker FROM delivery WHERE state = 'ready' AND worker IS NOT NULL
```

Run `upgradebraid check examples/delivery-queue/broken.toml`. Both routes name the two offending parcels; the deliberately empty installation passes. Use `fixed.toml` to check the repaired migration. The rule also works on a single route without any reference history.

## Did the *new migration code* change what the application reads?

Two revisions can each pass their own tests and still disagree. In [Import Ledger](examples/import-ledger/README.md), a later-imported historical run has a larger ID. Both migrations keep the same schema and row count, yet one reports run **91** instead of the last completed run **12**.

```console
upgradebraid compare-revisions examples/import-ledger/case.toml --baseline examples/import-ledger/baseline.toml --candidate examples/import-ledger/candidate.toml
```

Replace `candidate.toml` with `corrected.toml` to see the same three fixtures agree. The [comparison guide](docs/revisions.md) explains how to use two local worktrees with one shared case, interpret partial coverage, or use the Python API.

## Already using SQLDelight?

Point the [SQLite migration-layout adapter](docs/sqldelight.md) at the directory containing your numbered `.sqm` files. UpgradeBraid checks those files in place; no SQL duplication or Gradle build is needed. The plan identifies each source file, and the JSON report records the exact bytes and whether each SQL step actually ran. Native Kotlin callbacks are outside this model.

The [Pick Ticket example](examples/pick-ticket/README.md) shows why duplicate-aware checks matter. A bad app-defined shortcut collapses two legitimate slots for the same SKU. One contract names the missing slot, another reports exactly one missing label. The empty queue still passes. Try `python dist/upgradebraid.pyz check examples/pick-ticket/broken.toml`, then replace `broken` with `fixed`.

## Bring an application

1. Write a small historical schema and a synthetic seed: an empty field, a duplicate label, or a valid value at a boundary that matters to your users.
2. Map the SQL files your application already ships to version edges. Include both the stepwise path and any direct upgrade. Run `plan` to see the exact histories and checkpoints.
3. Define a **preserve** contract for a fact that must stay true. Write a query for the origin and target with the same output aliases. Optional intermediate queries narrow the first observed change. Use **converge** for a new feature that should agree across routes. Use **assert-empty** to reject a specific forbidden state on every route.
4. Run the same `check` command in local development and CI. Synthetic example values may be printed in reports; do not use production records as fixtures.

A preservation contract from the [working example](examples/listen-later/fixed.toml):

```toml
[[contract]]
name = "resume-position"
mode = "preserve"
key = ["slug"]

[contract.queries]
"1" = "SELECT slug, resume_ms FROM episode"
"2" = "SELECT slug, resume_ms FROM listen_item"
"3" = """
SELECT c.slug, CASE p.started WHEN 1 THEN p.position_ms END AS resume_ms
FROM catalog AS c JOIN playback AS p USING (slug)
"""
```

Keys identify individual records; omit `key` to compare a multiset including duplicate occurrences. Query row order does not matter. Integer `7`, real `7.0`, text `'7'`, blobs and NULL remain distinct. Numeric witnesses in JSON are tagged strings, so JavaScript readers do not round 64-bit integers.

## Automate it

```console
upgradebraid check path/to/braid.toml --format json > upgrade-result.json
upgradebraid check path/to/braid.toml --format junit > upgrade-tests.xml
```

Keep the process exit code. **0** means all selected observations passed; **1** means a confirmed mismatch or a migration/constraint failed under the declared execution model; **2** means invalid input or incomplete evidence with no confirmed failure. A limit never silently reduces the test set. If a run contains both a failure and incomplete checks, it returns 1 and retains both in its report.

The [Python API and report format](docs/integration.md), [manifest reference](docs/manifest.md), [execution model](docs/execution.md) and [limits](docs/execution.md#bounds) describe the contract. See [how it compares](docs/alternatives.md), [verification](docs/verification.md), [contributing](CONTRIBUTING.md) and the [roadmap](ROADMAP.md).

**What a pass does not mean:** two routes can agree on the same wrong result. Add a preservation contract where old data supplies an independent expectation, or write an assert-empty query for a known forbidden state. A passing query only checks the condition and synthetic inputs you declared. Nothing here emulates Android Room, executes application callbacks, certifies complete schema equivalence or proves that every real-world device or data state is covered.

MIT licensed. All fixtures and example code are original and synthetic.
