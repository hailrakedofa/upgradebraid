# Pick Ticket: test existing SQLDelight migration files

This fictional offline warehouse app prints one label per slot on a pick ticket. Two slots can request the same SKU. The tool reads the application's existing numbered `.sqm` files in place; the synthetic schema and seeds live separately under `db-tests/`.

| File | What the app does |
|---|---|
| `src/commonMain/sqldelight/migrations/1.sqm` | v1 → v2: renames the table and the slot column. |
| `src/commonMain/sqldelight/migrations/2.sqm` | v2 → v3: separates ticket headers from slots. |
| `app-shortcuts/{fixed,broken}.sql` | An additional 1 → 3 route explicitly supported by this fictional app. It is **not** generated or selected by SQLDelight. |
| `src/commonMain/sqldelight/com/example/stock/PickTicket.sq` | Current-schema/query illustration. UpgradeBraid does not read, compile or execute this file. |

Run from the project root:

```console
upgradebraid plan examples/pick-ticket/fixed.toml
upgradebraid check examples/pick-ticket/broken.toml
upgradebraid check examples/pick-ticket/fixed.toml
```

The broken shortcut keeps only the first occurrence of each SKU on a ticket. On `M-14`, the second `blue-tape` is legitimate. The composite-key contract reports the missing `(M-14, 3)` slot with its note. A separate label query with **no key** reports one missing occurrence of `(M-14, blue-tape)`, not all copies. The empty fixture is intentionally allowed by `min_rows = 0` and passes on both paths.

This is a synthetic layout and plain SQLite SQL rehearsal, not a compiled Kotlin project or an assertion about a physical device. No Gradle installation, .db snapshot or mobile app is needed. See the [adapter guide](../../docs/sqldelight.md) and the [independent verifier](../../tools/verify_layout.py).
