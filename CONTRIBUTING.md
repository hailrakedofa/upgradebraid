# Contributing

Start with a concrete historical state, the SQL upgrade path, and one app-visible fact a user could lose. Synthetic examples are enough. Do not submit real user databases, logs, credentials, or proprietary migrations you cannot share.

## Development

Use Python 3.11+ with sqlite3. In a virtual environment:

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
python tools/verify_example.py
python tools/verify_layout.py
upgradebraid check examples/listen-later/fixed.toml
```

If build tools are unavailable offline, from the root on POSIX use `PYTHONPATH=src python -m unittest discover -s tests -v`; in PowerShell set `$env:PYTHONPATH="src"` first. The portable build uses the standard library. The runtime has no dependencies beyond Python's standard library. The optional JSON Schema validation test uses `jsonschema` only when available.

## Review checklist

1. Add a smallest useful **red** case and a genuinely equivalent **green** control. Do not lower a row minimum, omit a failing path, or rely solely on an empty seed to make a case pass.
2. Test the actual console interface as well as the small subsystem being changed. Preserve exit status, JSON structure and honest report coverage. For comparison changes, exercise duplicate/null/type boundaries.
3. Re-run against more than one linked SQLite release if available. Note what you could not test. Never infer device, framework or OS support just because an in-memory run passed.
4. For SQL-engine changes, keep fixture clones isolated and each edge atomic; classify unsupported semantics or exhausted limits as incomplete. Do not add silently lossy fallbacks.
5. Update the reference, quickstart or schema when outward behavior changes. Submit a focused change with a reproducible local command.

The package is split into manifest loading, graph planning, SQLite execution, typed comparison, orchestration, result representation, and renderers. Keep the domain runner independent of console/output formatting.

For layout changes, test both imported migrations and equivalent explicit SQL. For multi-runtime checks, run `python tools/verify_runtimes.py --python /absolute/path/to/python --python /another/python --min-engines 2` using interpreters you trust. The helper never installs an engine and will not count the same SQLite version twice.
