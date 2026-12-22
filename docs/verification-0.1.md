# Verification: source milestone 0.1.0

Verified on 2026-12-22 on a Linux x86-64 cloud host, using invented data only.

| Interpreter and linked SQLite | Functional checks |
|---|---|
| CPython 3.12.16 / SQLite 3.55.0 | 79/79 unittest cases passed |
| CPython 3.13.5 / SQLite 3.46.1 | The same 79/79 cases passed |

The test count is the number of unittest methods, not the number of generated inputs. Those cases include an independent graph oracle over all 1,024 forward-edge subsets for five versions, 250 keyed and 250 bag-comparison oracle examples, a 10,000-row single-change example, clone isolation and transactional rollback. CLI tests cover an additional warehouse-lot history with four routes, compound keys, a broken intermediate value that is repaired later, a missing reference, and repeatable JSON/JUnit across Python hash seeds. JSON Schema conformance tests ran with the optional validator available.

The engine tests caught two implementation mistakes during development: ordinary SQLite table/column renames consult the temporary catalog even when the app uses no temporary tables, and many short statements have to be counted toward the same per-script VM budget. Both have explicit regressions in the suite.

## Independent readback

`python tools/verify_example.py` does **not** import UpgradeBraid. It uses SQLite directly, applies the example's SQL, reads back the target schema/column metadata, counts every target table and reconstructs the resume state independently. On each of the two SQLite releases:

- All ten fixture/route/variant combinations produced the same final schema and unchanged per-fixture table counts.
- On the at-the-beginning fixture, both routes left three catalog rows and three playback rows. Only the broken direct route converted `first-light` from 0 to NULL.
- In the actual CLI this produced two failures: the saved position and the derived shelf totals. The broken check reached its target on 5/5 routes and passed 7/9 comparisons; the corrected check passed 9/9.

## Build and install

An offline locally built `py3-none-any` wheel was installed with `--no-index --no-deps` in a fresh venv. From outside the checkout the installed console command passed version, plan, valid/invalid input, and both JSON/JUnit red and green checks. Source and portable `.pyz` JSON output also matched when the portable executable was run with isolated Python and no site-packages (`-I -S`).

Reproduce from the checkout (wheel build requires installed setuptools 77+ and wheel):

```console
python -m pip wheel --no-index --no-build-isolation --no-deps --wheel-dir dist .
python tools/smoke_wheel.py dist/upgradebraid-0.1.0-py3-none-any.whl
python tools/build_kit.py --wheel dist/upgradebraid-0.1.0-py3-none-any.whl
```

With the same source, toolchain and fixed `SOURCE_DATE_EPOCH=1767225600`, two wheel builds were byte-identical. Two portable builds also matched. This does not claim that different packaging or compression implementations produce identical bytes.

## Small performance baseline

`tools/benchmark.py` creates a synthetic fixture, executes a warm-up and then times manifest loading plus both complete histories with four passing comparisons. It checks the row counts and contract outcomes after each run. The scope excludes fixture file generation, process startup and rendering. One host, no network, default 10,000,000-step budget per operation.

| Linux runtime | Rows | Timed runs | Median | Observed range |
|---|---:|---:|---:|---:|
| CPython 3.12.16 / SQLite 3.55.0 | 1,000 | 7 | 80.83 ms | 75.59–88.61 ms |
| CPython 3.12.16 / SQLite 3.55.0 | 10,000 | 7 | 766.00 ms | 666.92–803.39 ms |
| CPython 3.13.5 / SQLite 3.46.1 | 10,000 | 3 | 760.91 ms | 690.42–986.13 ms |

After installing locally: `python tools/benchmark.py --rows 10000 --repeats 7`. These are observations, not a speed guarantee or a comparison with other tools.

## Not verified

No native Windows or macOS execution, CPython 3.11, third SQLite engine, Android/Room/SQLDelight callbacks, real device database, hosted CI run, public package publication, external adoption or large real workload has been verified. The checked-in CI matrix is a configuration, not proof that a hosted job passed. The project needs these follow-up checks before broad compatibility or maturity claims.
