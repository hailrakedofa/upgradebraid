# Product roadmap

## 0.1: Compare real upgrade histories (completed locally)

A strict TOML graph, synthetic fixture snapshots, isolated SQLite route replay, preserve/converge observation contracts, and text/JSON/JUnit reports. A deliberately bad shortcut changes a saved zero into NULL even when schema and table counts match. A corrected graph passes every declared history. [First milestone verification](docs/verification-0.1.md).

## 0.2: Adopt actual migration files and trace the result (completed locally)

- Read a SQLDelight SQLite numeric `.sqm` directory in place, with an explicit statement about native callbacks. Allow separately declared application paths without overriding imported edges or concealing gaps.
- List exact planned and executed files, their providers, checksums, and each step's result. An SQL step succeeding is not presented as a data contract passing.
- Add a second worked domain with compound identities, legitimate duplicates and an intentional empty state. Compare the imported graph with a hand-mapped equivalent and independently read the database with plain SQLite.
- Rehearse the same source and portable build on three distinct local SQLite libraries, not simply three Python process names. Check actual engine versions and compare the same normalized reports.
- [Current verification and remaining limits](docs/verification.md).

## 0.2.1: scoped first release candidate

Independent review of the actual 0.2.0 artifact found a missing-evidence API path, a legacy-TEXT migration failure, and two JUnit interoperability issues. The scoped candidate addresses all four and explicitly rejects virtual-table migration work. [Release notes](CHANGELOG.md) and [verification](docs/verification.md) separate confirmed Linux behavior from untested native/framework environments.

## 0.3: Compare two revisions on shared evidence

The [differential rehearsal](docs/revisions.md) compares the same target question on two local migration graphs, without version renumbering, report sampling, or editing a deployed migration. [Import Ledger](examples/import-ledger/README.md) exercises the two versions of one edge and an independent oracle. Preparing this milestone does not publish a release.

## Next: make adoption reliable on supported machines

1. **Native platform and framework validation.** Run the existing test and package matrix on native Windows/macOS and Python 3.11, and compare the worked SQLDelight fixture with a real compiled SQLite driver using its offline test harness. Record exact versions and divergent behaviors. Do not infer these results from Linux or from configured CI jobs.
2. **Model real projects before adding adapters.** Evaluate an explicitly authorized project or a distributable representative fixture where callback or transaction semantics matter. Provide an optional faithful adapter only if those semantics can be tested; reject rather than silently skip unsupported work.

## Later: larger rehearsals and better diagnosis

Profile at least 100,000 rows and overlapping contracts before changing memory defaults. Consider exact streaming or explicit disk-backed comparison only when the workload justifies it. Explore opt-in, local reproduction bundles for one failing route with a clear inventory of included synthetic inputs.

There is no plan to deploy migrations, ingest production backups or add a hosted service to the core CLI.
