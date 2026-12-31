# Release notes

## Unreleased

- Add opt-in [assert-empty rules](docs/manifest.md#assert-empty): check every selected migration path and optional intermediate checkpoints for rows that must not exist, without designating a reference route. Failure reports give exact occurrence counts and bounded, typed row examples; a query error or limit is incomplete, not a pass.
- The synthetic [Delivery Queue](examples/delivery-queue/README.md) demonstrates two wrong upgrades that agree and how an independent invariant catches both. The packaged version remains 0.3.0 until a release is cut.

## 0.3.0: Compare application-visible data across migration revisions

- Add [`compare-revisions` and its Python API](docs/revisions.md). Replay exact version paths on independent clones of one shared synthetic database and compare the same typed query outcome. Missing or incompatible inputs yield exit 2, not a green or selectively filtered check.
- Include the [late-import example](examples/import-ledger/README.md), an independent SQLite oracle, a versioned JSON schema, and an installed-wheel smoke test. Existing `plan`/`check`, their exit codes and their reports stay unchanged apart from tool version.
- [Verification and limits](docs/verification-0.3.md). No package-index publication is implied.

## 0.2.1: first scoped distribution

Prepared for local use and independent acceptance; this source tree does not imply that a public package index or hosted release exists.

**Release scope:** an offline Linux CLI and Python library for SQL-only SQLite upgrade rehearsals. It compares application projections on synthetic fixtures, including plain numbered SQLDelight migration files. It is not a database deployment tool, compiled SQLDelight/Room integration, or native-device compatibility certification.

This version closes issues found by testing the preceding milestone as an installed user would:

- The validated mapping of versions to projection queries is read-only and detached from callers' dictionaries. Planning revalidates required origin and target queries in explicitly rebuilt manifests. A malformed contract cannot turn missing evidence into a pass.
- When a migration returns rows the tool does not use (e.g. `UPDATE … RETURNING`), it still finishes stepping the statement and checks for SQL errors, but does not decode discarded text. Apps can explicitly compare legacy non-UTF-8 bytes with `hex()` or `CAST(... AS BLOB)`. Comparing an invalid UTF-8 value as text remains incomplete.
- Redirected JUnit and JSON are UTF-8 byte streams, independent of terminal code page. JUnit declares its encoding. Multiple origin failures have individually identifiable test cases naming the fixture, contract, and version.
- Creating or dropping a virtual table, including FTS5 and RTree tables, gives an explicit unsupported verdict. A linked SQLite runtime providing a module does not imply that this harness models its behavior. Unsupported work never counts as a successful upgrade.

See [verification](docs/verification.md) for actual runtimes, artifact checks, and limits.

## Earlier private milestones

- **0.2.0:** SQLDelight numeric-file layout discovery, per-step source evidence, a composite-key/duplicate-sensitive second example, and cross-runtime checks. [Verification record](docs/verification-0.2.md).
- **0.1.0:** offline route planner, isolated SQLite rehearsals, preservation and convergence contracts, intermediate checkpoints and typed report formats. [Verification record](docs/verification-0.1.md).
