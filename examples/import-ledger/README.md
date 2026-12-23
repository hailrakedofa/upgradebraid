# Import Ledger: a higher run ID is not a later finish

An offline importer materializes the last successful run for each source. The proposed rewrite groups by source and takes `MAX(run_id)`. That looks plausible until old history is imported late.

| Fixture | Baseline | Candidate | Corrected |
| --- | --- | --- | --- |
| ordinary | mail → 12 | mail → 12 | mail → 12 |
| late-history | mail → **12** | mail → **91** | mail → **12** |
| no-success | empty and mail → NULL | same | same |

Run #91 finished at time 50, before #12 at time 200. Run #132 finished later but failed. For a tie, the app chooses the higher ID **among the runs tied on finish time**. The baseline uses an ordered correlated subquery; the corrected alternative ranks successful, dated runs by finish time and ID. The SQL files here are synthetic alternative implementations of a single proposed v1→v2 step. They are not a recipe for changing a migration already distributed to users.

From the repository root:

```console
upgradebraid check examples/import-ledger/baseline.toml
upgradebraid check examples/import-ledger/candidate.toml
upgradebraid compare-revisions examples/import-ledger/case.toml --baseline examples/import-ledger/baseline.toml --candidate examples/import-ledger/candidate.toml
upgradebraid compare-revisions examples/import-ledger/case.toml --baseline examples/import-ledger/baseline.toml --candidate examples/import-ledger/corrected.toml
python tools/verify_revisions.py
```

The original per-revision contract (“all sources remain”) passes on both sides; it never asks which run won. The shared comparison case asks exactly that question. The third command intentionally exits 1 and names the one changed keyed record. The fourth exits 0. The last command is an independent oracle: it uses Python and standard SQLite directly, checks table layout and row counts, then exercises 64 additional histories with mixed success, missing completion times and ties. Both the baseline and the corrected rewrite must match the independently computed domain answer.
