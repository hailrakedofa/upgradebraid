# Where UpgradeBraid fits

The problem is data behavior across different upgrade histories, not just whether SQLite accepts a migration. Here's how to choose a tool.

| Tool | Prefer it when you need… |
|---|---|
| [Android Room migration tests](https://developer.android.com/training/data-storage/room/migrating-db-versions#test) | Testing the migrations and generated schema on Room itself. Its guide separately calls for assertions on migrated data. Use those device/framework tests alongside, not instead of, UpgradeBraid. |
| [SQLDelight verification](https://sqldelight.github.io/sqldelight/latest/jvm_sqlite/migrations/) | Checking that migrations from a reference database produce the expected SQLDelight schema. UpgradeBraid can now read the numeric SQLite migration files, but cannot compile SQLDelight or run Kotlin callbacks. |
| [Atlas migrate test](https://atlasgo.io/testing/migrate) | Programmable data and schema assertions integrated with Atlas's migration workflow; useful where a team already uses its tooling. |
| [RowWitness](https://github.com/victorbarrera1/rowwitness) | Generated synthetic rows to check preservation of declared data, relationships and fields, with reduced reproductions and a Drizzle integration. |
| [SQLite sqldiff](https://sqlite.org/sqldiff.html) | A structural/content difference between two database files, rather than a projection that must hold across an upgrade matrix. |
| UpgradeBraid | A small, offline fixture shared by every declared path; multiple app-readable projections across renamed or split tables; typed, duplicate-sensitive comparison with route and checkpoint evidence. |

Other tools can be scripted to test paths or data. The distinction here is the packaged workflow and explicit semantics, not a claim to have invented migration testing. For platform-specific callbacks, single-schema drift, profiling real workloads or deploying changes, choose a tool that actually runs that environment.

Primary references above informed the design. No code, tests or fixtures were copied from those projects. The fictional Listen Later schema and all sample data are original.
