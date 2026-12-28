# Compare two migration revisions

Use this before shipping a migration change when you know what an application should still read. `check` compares histories **inside** one graph. `compare-revisions` compares **two** graphs on the same origin, path and application query. It may discover a change even if both ordinary checks are green. It does not claim the baseline is right.

## Bring two local manifests and one case

Point `--baseline` and `--candidate` at existing v1 manifests in two trusted local worktrees or two local directories. The command does not fetch commits, require Git, contact a database, or accept database files. Both targets must match the case. Version numbers are real identifiers, not positions to renumber.

```console
upgradebraid compare-revisions case.toml --baseline baseline/project.toml --candidate proposed/project.toml --format json
```

The independent case keeps the application question fixed. Do not write one query per revision: two independent queries can accidentally explain away the very difference you want to detect.

```toml
format = 1
[case]
name = "Latest completed import"
target = 2

[[projection]]
name = "last successful run per source"
sql = "SELECT source, run_id FROM last_success"
columns = ["source", "run_id"]
key = ["source"]
min_rows = 1
```

Declare every target column in order with exact, unique labels. A `key` is optional: without it, comparison uses a typed multiset and preserves duplicate counts. With one, the named columns identify each row and cannot be NULL or repeated. `min_rows` (default 1) protects **baseline** evidence from a vacuous match. Explicitly use zero for legitimate empty projections. If baseline has rows and candidate loses them all, that is a measured difference, not missing evidence. Every declared projection applies to every declared fixture/route.

## What the comparison actually does

- Validate the complete migration graphs (including SQLDelight SQL file layouts and existing v1 contract definitions). The original manifests' `preserve`/`converge` queries do not decide the cross-revision result. Continue running `check` separately for those guarantees.
- Match fixtures by exact name and origin version. Verify that both versions declare identical schema and seed SQL; also compare raw byte hashes when both are available (so a line-ending/BOM-only change to the origin is conservatively reported as incompatible). Moving unchanged fixture files is OK. Never pick one side's changed synthetic data over the other.
- Actually execute the schema and seed **once** per matching fixture. Clone that one committed in-memory database for each revision of each matched route. No app or production database is opened. Match routes by their entire version tuple (e.g. 1→2→4 is not 1→3→4), not ordinal position, endpoint or filename. An extra route or a missing fixture stays visible rather than being silently dropped from the denominator.
- Run the fixed query on both targets. Compare **every** typed row and value: INTEGER, REAL, TEXT, BLOB, and NULL stay distinct. Input checksums are traceability metadata, not a substitute for exact row comparison. A `different` finding diagnoses an observed target contract, **not** which statement caused it.
- Proven differences in other parts of an incomplete matrix remain available. Unsupported SQL, failed SQL, query type/shape/identity problems, or missing evidence never become zero differences.

## Read the result

| Exit | Status | What it establishes |
| --- | --- | --- |
| 0 | `equal` | All declared paired routes and projections agreed on these fixtures. Not equivalence of whole databases. |
| 1 | `different` | The complete matrix ran and at least one projection changed; review whether that change is intended. |
| 2 | `incomplete` | Some comparison could not be established. Known changes are still recorded. Invalid configuration or CLI syntax also exits 2. |

JSON uses `kind: revision_comparison` and an independent [report schema](revision-report-v1.schema.json), which shares typed cells and step definitions with the sibling [check schema](report-v1.schema.json). Each fixture reports both origins' hashes; each paired route lists both sides' files, providers, hashes of decoded SQL (plus raw file hashes when available) and step outcomes. A missing side is JSON `null`, not an applied empty route. Each completed observation has exact difference counts and bounded diagnostic witnesses.

If `coverage.matrix_planned` is false, the target or entire route matrix could not be validated within bounds. Zero populated counters in that state do **not** mean there was nothing to compare. Otherwise the reported observation slots include unavailable evidence. `paired_routes` counts exact version paths present on both sides, not successful executions: inspect route status and completed observations to see what was compared. A report can have both `coverage.different > 0` and overall status `incomplete`. TOML/input errors use the existing structured `kind: error` envelope; command-line syntax errors use argparse's usage message.

The existing `--max-routes` applies to each entire graph **and** their union. `--max-rows` and `--step-budget` apply to each complete projection and bounded SQLite operation. The comparison refuses over 10,000 planned single-side observations or over 25,000 total planned migration applications, before SQL runs. At most two snapshot results are retained for one projection; see the [SQLite and payload limits](execution.md#bounds). `--samples 0` disables witnesses, **not** detection. Text and blob witnesses may show only their first 120 code points or bytes, even when later content is what actually differed. Use a focused case projection for the differing region if needed.

## Python API

```python
from upgradebraid import Limits, compare_revisions, load_manifest, load_revision_case

report = compare_revisions(
    load_manifest("baseline/project.toml"),
    load_manifest("proposed/project.toml"),
    load_revision_case("case.toml"),
    Limits(max_rows=8_000),
)
print(report.status, report.coverage())
for fixture in report.to_dict()["fixtures"]:
    for route in fixture["routes"]:
        for observation in route["observations"]:
            if observation["status"] == "different":
                print(fixture["name"], route["path"], observation["difference"])
```

For programmatic cases use immutable `RevisionCase`/`RevisionProjection`. File/format errors raise `ConfigError`; compatible, incompatible and budget-limited graph comparisons return a `RevisionReport`. Use deterministic trusted migration/projection SQL: volatile functions, undefined tie order and environmental differences can affect the observed result. This local pre-release rehearsal does not replace SQLDelight migration verification, real Room/application tests, native callbacks, platform testing or user-data recovery. [Run the worked example](../examples/import-ledger/README.md).
