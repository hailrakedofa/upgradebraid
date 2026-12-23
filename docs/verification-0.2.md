# Verification: private source milestone 0.2.0

Verified on 2026-12-22 on a Linux x86-64 cloud host, using invented data. No hosted CI or remote database was used. The [0.1 verification record](verification-0.1.md) is retained separately.

## Three actual SQLite libraries

| Interpreter | Linked SQLite | Full unittest run |
|---|---:|---|
| CPython 3.12.16 | 3.55.0 | 101 passed |
| CPython 3.13.5 | 3.46.1 | 101 passed |
| CPython 3.12.10, standalone application-bundled interpreter | 3.51.2 | 96 passed; 5 skipped because optional `jsonschema` was not installed |

The third interpreter was the [documented standalone PythonSlicer executable](https://slicer.readthedocs.io/en/latest/developer_guide/python_faq.html#what-is-the-pythonslicer-executable). Only Python's command-line environment and SQLite module were used; no graphical application or application data was involved. Its launcher needs its configured standard-library location. The portable isolation check still excluded site-packages, source paths and the working directory, and first verified that the package could not be imported without opening the archive.

Running `tools/verify_runtimes.py` with all three interpreters checked two projects × two variants × two commands (plan and check), once against source and once against the portable archive. **24 CLI invocations per artifact.** Every report matched across all three engines after removing only the SQLite-version field from check reports. This is a comparison of the included synthetic cases, not all SQL behavior.

## Cases with independent expectations

| Fixture | Confirmed behavior |
|---|---|
| Listen Later | Ten raw SQLite fixture/route/variant replays per engine confirmed equal target schema and per-fixture table counts. Only the broken direct route converted `first-light` from integer 0 to NULL. Fixed: 5/5 histories, 9/9 comparisons. Broken: 5/5 histories finish, 7/9 comparisons pass. |
| Pick Ticket | Six raw SQLite replays and four adapter-versus-explicit CLI comparisons per engine. The sequential files and corrected shortcut preserve all four pick slots. The bad shortcut loses exactly `(M-14, slot 3)` and one `(M-14, blue-tape)` label, not both copies. The empty queue is actually empty on every applicable path. Fixed: 4/4 histories, 8/8 comparisons. Broken: 4/4 histories finish, 6/8 comparisons pass. |

The explicit reference for Pick Ticket is built in a temporary directory using identical SQL bytes with different filenames. Comparisons retain engine outcomes, route coverage, typed witnesses and source digests; provider/path differences are intentional. A live edit to a numbered `.sqm` file changed the result without changing the manifest or copying the migration. A newly added out-of-range file, gap, conflicting custom edge, invalid filename, redirected directory or unsupported callback declaration failed as expected.

Other tests include a five-version graph oracle over all 1,024 possible forward-edge subsets, 500 generated keyed/multiset comparison cases, nested warehouse paths with a failing intermediate value repaired at the endpoint, SQL rollback, unknown and duplicate keys, length/row/VM limits, and stable JUnit/JSON output. Counts above are unittest cases, not the much larger number of generated subcases.

## Build and reproduce

The wheel was built offline and installed with `--no-index --no-deps` into a clean virtual environment. From outside the checkout, its real console command produced the expected plan, red and green JSON/JUnit and invalid-input exit for both examples. No package publication is assumed.

```console
python tools/build_portable.py
python -m pip wheel --no-index --no-build-isolation --no-deps --wheel-dir dist .
python tools/smoke_wheel.py dist/upgradebraid-0.2.0-py3-none-any.whl
python tools/verify_example.py
python tools/verify_layout.py
python tools/build_kit.py --wheel dist/upgradebraid-0.2.0-py3-none-any.whl
```

The offline wheel build needs preinstalled setuptools 77+ and wheel. The portable build and both sample verifiers do not need a package index. To compare locally installed engine builds:

```console
python tools/verify_runtimes.py --python /absolute/path/to/python-a --python /absolute/path/to/python-b --min-engines 2 --archive dist/upgradebraid.pyz
```

Provide only local interpreters you trust. Distinct engines are counted using actual SQLite versions from the CLI, not path names. The tool emits hashes of the artifact and input corpus and never installs another engine.

With a fixed `SOURCE_DATE_EPOCH=1767225600`, wheel builds on the same toolchain were compared byte-for-byte. The delivery kit contains the source, tests, documentation, both complete examples including the original `.sqm`, the portable CLI and the wheel. The small performance baseline in the 0.1 record was measured on that earlier source; it is not claimed as a new 0.2 benchmark.

## Not verified

Native Windows or macOS, CPython 3.11, Android devices, compiled Kotlin/SQLDelight/Gradle callbacks, live application transaction models, hosted CI results, real adoption and large production workloads have not been verified. The checked-in native CI matrix is a configuration, not a reported success. The tool is not a SQLDelight compiler, production migration runner, or substitute for a test using the actual app's driver.
