# Acceptance record: UpgradeBraid 0.2.1

Tested on 2026-12-22 on Linux x86-64 with synthetic inputs. This record describes the exact scope of the prepared distribution; it does not imply publication, adoption or approval by another project.

| Interpreter | SQLite actually reported by the CLI | Full test suite |
|---|---:|---|
| CPython 3.12.16 | 3.55.0 | 115 passed |
| CPython 3.13.5 | 3.46.1 | 115 passed |
| CPython 3.12.10, [standalone PythonSlicer interpreter](https://slicer.readthedocs.io/en/latest/developer_guide/python_faq.html#what-is-the-pythonslicer-executable) | 3.51.2 | 110 passed; 5 optional JSON Schema tests skipped because the validator was not installed |

The same two projects × two variants × plan/check ran against the three SQLite libraries: 24 real CLI invocations on source and another 24 on the portable application. The normalized reports matched after removing **only** the SQLite-version field. Repeating an executable path does not count as a new engine.

## Corrections exercised from the caller's side

- **Raw protocol bytes.** The original 0.2.0 ZIP reproduced the review finding: a CP1252 stream for `Café` could exit 0 with invalid XML, and Cyrillic under CP1252 could raise a Unicode encoding error. In 0.2.1 raw XML bytes parse correctly and retain exact Unicode suite/fixture/contract names, including XML metacharacters. Green and red runs keep exit 0 and 1. Tests explicitly confirmed the child stdout codec under CP1252, ASCII, UTF-8 and UTF-16, with byte-identical UTF-8 XML. Invalid input remains exit 2 in JUnit and JSON. The installed wheel was separately exercised through real redirected CP1252, ASCII and UTF-8 processes.
- **No zero-evidence pass.** A caller cannot delete or replace the target query on a loaded contract or mutate it by changing the original mapping passed into a programmatically constructed contract. Both `describe_plan` and `check` reject explicitly reconstructed invalid contracts. Deliberately empty but valid fixtures with `min_rows=0` pass only after actual comparisons.
- **Ignored versus observed text.** A synthetic legacy record contains `CAST(X'80' AS TEXT)` alongside valid `café`. A migration using `UPDATE … RETURNING payload` completes and the observation of `hex(payload)` passes for both rows. Selecting the invalid value as raw TEXT remains incomplete. A later real uniqueness error rolls the migration back; the original bytes, version, and previous text factory are preserved.
- **JUnit setup identity.** Two failed baseline queries on two fixtures emit four distinct JUnit error names with the fixture, contract, and source version. No setup failure becomes a passing or overwritten test case.
- **Intentional unsupported behavior.** On builds where native SQLite creates FTS5/RTree tables, the rehearsal explicitly refuses virtual-table creation/removal and reports the fixture or edge as incomplete. The harness was not loosened to accommodate module internals.

Code-page tests were run by setting the encoding on real processes on Linux. They are not a substitute for a native Windows run.

## Worked examples with independent expectations

| Project | What the separate SQLite oracle established | Fixed / broken CLI |
|---|---|---|
| Listen Later | Each route produces the same final schema and per-fixture table counts. Only the faulty shortcut turns a saved zero position into NULL. | Fixed 9/9 comparisons; broken 7/9, despite all 5 histories reaching the target. |
| Pick Ticket | Stepwise `.sqm` files and the fixed app shortcut preserve every slot. The bad shortcut loses exactly `M-14/3` and one `blue-tape` label. The genuinely empty queue remains empty. An equivalent explicit graph produces the same semantic evidence. | Fixed 8/8; broken 6/8, despite all 4 histories reaching the target. |

For graph and comparison oracle coverage, file-layout constraints, and the prior small performance baseline, see the [0.2.0](verification-0.2.md) and [0.1.0](verification-0.1.md) records. Those earlier benchmark numbers are not fresh performance claims for 0.2.1.

## Reproduce from the delivered source

```console
python tools/build_portable.py
python -m pip wheel --no-index --no-build-isolation --no-deps --wheel-dir dist .
python tools/smoke_wheel.py dist/upgradebraid-0.2.1-py3-none-any.whl
python tools/verify_example.py
python tools/verify_layout.py
python tools/build_kit.py --wheel dist/upgradebraid-0.2.1-py3-none-any.whl
```

The offline wheel build requires preinstalled setuptools 77+ and wheel; the portable build uses only Python's standard library. For multiple actual local interpreters:

```console
python tools/verify_runtimes.py --python /absolute/path/to/python-a --python /absolute/path/to/python-b --min-engines 2 --archive dist/upgradebraid.pyz
```

The release kit includes source, complete fixtures, tests, documentation, a portable Python CLI and a locally installable wheel. Clean installation tests run from outside the checkout. The fixed-toolchain wheel, portable application and kit can be rebuilt byte-for-byte; the wheel check uses `SOURCE_DATE_EPOCH=1767225600`. No general cross-toolchain reproducibility claim is made.

## Scope not verified

No native Windows/macOS execution, CPython 3.11, Android device, compiled Kotlin/SQLDelight or Room integration, live framework callbacks, hosted-CI result, external adoption, or large production workload was verified. The GitHub Actions matrix is supplied configuration. Passing checks do not establish complete schema equivalence or correctness for unrepresented user states.
