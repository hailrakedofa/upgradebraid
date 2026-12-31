# Using UpgradeBraid in a build

From a checked-out project with Python installed, the portable CLI can run offline without dependency resolution:

```sh
python tools/build_portable.py
python dist/upgradebraid.pyz check examples/listen-later/fixed.toml --format junit > upgrade-tests.xml
```

In your own application CI, use a reviewed build of the CLI and your own manifest path. Store the XML result as a test report **even when the command fails**. Configure the job to respect the process exit code; printing JSON is not equivalent to checking success. Reports can include synthetic record values. `--samples 0` suppresses row witnesses, not error messages, paths, header names or counts.

## GitHub Actions example

This example assumes a reviewed wheel at `tools/vendor/upgradebraid-0.2.1-py3-none-any.whl` and your own `upgradebraid.toml`. The job needs only read access. The final upload is optional: leave it out if CI should not retain data witnesses.

```yaml
name: sqlite-upgrade-histories
on: [pull_request, push]
permissions:
  contents: read
jobs:
  rehearse:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          persist-credentials: false
      - uses: actions/setup-python@v7
        with:
          python-version: "3.12"
      - run: python -m pip install --no-index --no-deps tools/vendor/upgradebraid-0.2.1-py3-none-any.whl
      - run: upgradebraid check upgradebraid.toml --format junit > upgrade-tests.xml
      - uses: actions/upload-artifact@v7
        if: always()
        with:
          name: sqlite-upgrade-results
          path: upgrade-tests.xml
```

The example uses the documented major tags for [checkout](https://github.com/actions/checkout), [setup-python](https://github.com/actions/setup-python), and [upload-artifact](https://github.com/actions/upload-artifact). Shell redirection preserves the exit code of the check. This sample is distinct from the project's own source-test matrix in `.github/workflows/test.yml`.

## Library

```python
from upgradebraid import Limits, check, describe_plan, load_manifest

manifest = load_manifest("examples/listen-later/fixed.toml")
plan = describe_plan(manifest)  # validates paths and graph; executes no SQL
report = check(manifest, Limits(max_rows=20_000), only_fixtures=["at-the-beginning"])
print(report.status, report.coverage())
assert report.exit_code == 0
payload = report.to_dict()
```

`load_manifest` and `describe_plan`/`check` may raise `ConfigError` for bad input or graph/limit settings. Loaded manifests are immutable input snapshots. Reload the file to test a new revision; a rebuilt programmatic contract with missing origin/target queries is invalid. A completed rehearsal returns a `Report` even when migrations, comparisons, or coverage fail. Report objects contain plain data, not active database connections. Library imports are under `upgradebraid`; internal modules are not a stable extension API.

## Machine reports

JSON and JUnit are UTF-8 byte streams with LF line endings, regardless of the terminal/redirected stdout code page. JUnit declares UTF-8 in its XML header. Parse the original bytes (or explicitly decode UTF-8).

`check --format json` writes a versioned object to stdout, even on a recognized configuration error. A check includes `report_version`, `kind`, tool and SQLite versions, status, effective CLI limits, coverage, and a hierarchy of fixture → route → check. The [local JSON Schema](report-v1.schema.json) describes both checks and configuration-error reports. A usage error from argparse still prints help to stderr.

- As of 0.2, each route includes source `steps` with relative filename, provider, original-byte digest, and execution outcome. A layout-backed check includes `input_layout`, including excluded older filenames. A successful SQL step can still lead to a failed data observation. These are additive fields in report v1.
- `planned_routes` and `reached_target` are different: an integrity failure early in a route is not counted as a completed history.
- `planned_comparisons` counts preserve checks, convergence peers, and each visited assert-empty checkpoint on every route. Successfully reading a reference route is **not** a passing comparison. It is counted under `reference_observations`; `planned_references` includes blocked ones.
- `window` starts at the last passing checkpoint and ends at this checkpoint for a preservation comparison. `first_difference` marks the first difference actually observed on that route for that contract; it does not blame an unchecked edge.
- `difference.changed/missing/extra` count keys in keyed mode; in multiset mode, missing/extra count occurrences. Ordered column mismatch reports both headers instead of inventing row alignments. Truncated witness cells include their original length.
- Assert-empty checks have `role: "assertion"`, an empty `reference_path`, and no `reference_rows` or `difference`. A completed query adds `violations` with total `rows`, `distinct_rows`, and bounded `samples` of typed fields plus multiplicity. Incomplete or unrun queries do not fabricate counts. Witness values are treated as synthetic fixture data.
- A completed run can contain `pass`, `fail`, `incomplete`, `not_run` and `reference` check entries. Top-level priority is failed, then incomplete, then passed. The report records a failure even if a later checkpoint passes.
- JUnit emits one test for each comparison, plus explicit errors for failed setup/references. Origin errors are separately named by fixture, contract and version so consumers do not collapse them. A blocked peer is skipped, not passed. A successful reference is not emitted as a passing test. XML-invalid control characters in diagnostics are represented as printable escapes.

For deterministic SQL and fixed inputs, the check report contains no timestamps, runtime timing or absolute working directory. Config diagnostics for I/O failures can mention a supplied path. The product intentionally does not pretend that an alternate route agreeing with a reference proves either route's absolute correctness.
