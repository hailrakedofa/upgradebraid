# Verify the revision comparison milestone

The inputs are invented and distributable. No application database, network endpoint, third-party project or package registry is involved in the rehearsal. The 0.2.1 [historical record](verification.md) describes the previous milestone, not a native-platform result for this revision.

## Observed on Linux x86-64, 23 December 2026

| Interpreter | Linked SQLite | Full suite |
| --- | --- | --- |
| CPython 3.12.16 | 3.55.0 | 150 passed |
| CPython 3.13.5 | 3.46.1 | 150 passed |
| Standalone PythonSlicer 3.12.10 | 3.51.2 | 142 passed; 8 optional JSON Schema tests skipped (validator not installed) |

- The new user-path test was red before implementation (the API did not exist). The complete suite now contains the original 115 tests and 35 differential tests.
- On each engine the ordinary, late-history and no-success fixtures gave the expected answers. In 64 further deterministic synthetic histories the incorrect rewrite changed 45 answers; the baseline and corrected SQL matched the independent domain rule on all 64.
- Exercised the real source CLI and the portable zipapp for `different` (exit 1), `equal` (0), and `incomplete` (2). Across the three engines all 18 JSON reports matched their scenario after removing only the runtime version. Within each engine source and zipapp matched as well.
- Built a wheel twice with the same toolchain and fixed build timestamp, and a zipapp twice: byte-identical in each case. The new wheel installed without an index into a clean environment and reproduced the 12→91 witness. Existing wheel CLI plan/check, JUnit, Unicode code-page and configuration checks also passed.

These are local results. Native Windows/macOS, Python 3.11, real mobile runtimes, application callbacks and real customer databases were **not tested for M3**. No inference about those platforms or deployment is made.

## Reproduce from this checkout

Use Python 3.11+ with SQLite. For the full suite install the optional test dependencies; without the JSON Schema validator those checks are explicitly skipped.

```console
python -m pip install ".[test]"
python -m unittest discover -s tests -v
python tools/verify_example.py
python tools/verify_layout.py
python tools/verify_revisions.py
python tools/build_portable.py
python dist/upgradebraid.pyz compare-revisions examples/import-ledger/case.toml --baseline examples/import-ledger/baseline.toml --candidate examples/import-ledger/candidate.toml
python dist/upgradebraid.pyz compare-revisions examples/import-ledger/case.toml --baseline examples/import-ledger/baseline.toml --candidate examples/import-ledger/corrected.toml
```

The candidate command intentionally exits 1 with a typed `mail: 12 → 91` witness. The corrected command exits 0. Add `--max-rows 1` to the corrected command to get exit 2: an incomplete observation is not equality. For the local wheel and self-contained kit, with setuptools 77+ and wheel already installed:

```console
python -m pip wheel --no-index --no-build-isolation --no-deps --wheel-dir dist .
python tools/smoke_wheel.py dist/upgradebraid-0.3.0-py3-none-any.whl
python tools/build_kit.py --wheel dist/upgradebraid-0.3.0-py3-none-any.whl
```

The wheel smoke installs into a fresh environment without network or dependencies and invokes its actual console script outside the checkout. Set `SOURCE_DATE_EPOCH=1767225600` before reproducible wheel builds. The zipapp is deterministic independently of filesystem timestamps.

## Interpretation

The standalone oracle replays each of the three SQL alternatives on identical synthetic histories using plain SQLite and checks the result against a Python rule based on (finish time, run ID). It separately confirms that schemas and output row counts match. These checks establish the scoped example, not general equivalence of arbitrary migrations or behavior on other operating systems.
