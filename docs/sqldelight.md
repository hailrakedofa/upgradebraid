# Use the SQLDelight SQLite migration files you already ship

Point UpgradeBraid at one SQLite database's migrations directory. It reads the actual migration files each time the manifest is loaded. You do not need a generated database dump or a second, manually maintained copy of the sequential migration list.

The [SQLDelight migration guide](https://sqldelight.github.io/sqldelight/latest/jvm_sqlite/migrations/#versioning) names files after the version upgraded **from**: `1.sqm` upgrades v1 to v2. SQLDelight also supports [code migrations](https://sqldelight.github.io/sqldelight/2.1.0/multiplatform_sqlite/migrations/#code-migrations) that run in addition to the SQL. UpgradeBraid does not execute those callbacks.

## Start in an existing project

Place `upgradebraid.toml` at a directory that contains both your application SQL and your synthetic test fixtures (usually the repository or app-module root). For a directory containing `1.sqm` and `2.sqm`:

```toml
format = 1

[project]
name = "My application"
target = 3

[layout]
kind = "sqldelight"
directory = "src/commonMain/sqldelight/migrations"
first_version = 1
code_migrations = "none"
```

Add at least one `[[fixture]]` with a small historical schema and seed and one `[[contract]]` (see the [complete fixed example](../examples/pick-ticket/fixed.toml)). A maximum of one layout is supported per manifest. If the app only has the ordinary sequential route, a **preserve** contract can still check that it retains data. A **converge** contract requires a real second route.

If the app also supports a direct upgrade or restore path, declare its actual SQL explicitly:

```toml
[[migration]]
from = 1
to = 3
file = "app-shortcuts/fixed.sql"
```

That shortcut is **application-defined**, not selected by SQLDelight. Do not add hypothetical shortcuts just to obtain two paths. `plan` identifies which steps came from the layout and which were declared explicitly. For the example it shows:

```text
1 -> 2  [sqldelight] src/commonMain/sqldelight/migrations/1.sqm
1 -> 3  [explicit] app-shortcuts/fixed.sql
2 -> 3  [sqldelight] src/commonMain/sqldelight/migrations/2.sqm
```

```console
upgradebraid plan examples/pick-ticket/fixed.toml
upgradebraid check examples/pick-ticket/broken.toml --fixture double-pick
upgradebraid check examples/pick-ticket/fixed.toml
```

## What is accepted, ignored or refused?

| Situation | Behavior |
|---|---|
| A file `N.sqm` | A canonical positive decimal `N`, lowercase suffix, taken verbatim as the SQL body for `N → N+1`. |
| Existing migrations older than the supported release range | Set `first_version` deliberately. Canonically numbered older files are listed under `input_layout.excluded_older`, in numeric order, but their contents are not opened. Default first version is 1. |
| A gap between the first version and the target | Refused. No empty migration is synthesized, and an explicit shortcut does not cover up a missing sequential file. |
| New `N.sqm` at or beyond the declared target | Refused rather than quietly ignoring a possible newer release. Review and update the target and contracts, or point at the intended directory. |
| `01.sqm`, `release1.sqm`, uppercase `.SQM`, or a noncanonical version | Refused rather than guessing which number was meant. A targeted subset of SQLDelight layouts is supported, not every filename the underlying framework may parse. |
| Ancillary regular file such as `README.md` | Its name is inspected during the directory listing; its contents are not opened. |
| Nested directory, redirect or symlink inside the nominated directory | Refused. Point at one dedicated flat migrations directory. The adapter does not recursively scan the project or follow map-like links. Directory entries are capped at 1,024. |
| Explicit `from/to` matching an imported edge | Refused, even if both files have the same contents. Use one source for each numbered transition. |
| Missing or non-`none` `code_migrations` | Refused. `none` is a maintainer's explicit declaration, **not** an automated scan or proof of absence. If your migration depends on native callbacks, keep using its framework test instead of making that declaration. |

The adapter shares the manifest loader's byte and edge budgets. All steps run under the [same SQLite transaction and feature limits](execution.md) as explicit SQL. `.sq` query files, Kotlin/Gradle files and `.db` snapshots are not input. This checks plain SQL layout and observable data, not Kotlin compilation, dialect rewriting, callback ordering, driver-specific behavior or device transactions. Keep SQLDelight's own migration verification in CI.

## Audit exactly what ran

JSON plans list the source version pair, provider, relative path, and SHA-256 of the exact file bytes (including any BOM). Check reports repeat those fields and add an outcome: `applied`, `failed`, `incomplete` or `not_run`. A step can be applied successfully **and** yield a failing data contract. The checksum identifies tested bytes; it does not certify the file's origin. `--samples 0` suppresses row witnesses, not file paths or checksums.

`python tools/verify_layout.py` runs the shipped example against an independent SQLite oracle and an equivalent manually declared graph. It uses only synthetic local inputs.
