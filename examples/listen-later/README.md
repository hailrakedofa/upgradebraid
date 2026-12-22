# Listen Later fixture

This fictional offline audio app records where a listener stopped. In v1 a nullable `resume_ms` stores both the state and position: NULL means unopened, 0 means opened at the first frame. v2 renames the table and title column. v3 separates display data into `catalog` and state into `playback`, with an explicit integer `started` flag.

```text
        v2
       /  \
     v1 -> v3
```

Run `upgradebraid check examples/listen-later/broken.toml`. Inspect `first-light` on the v1→v3 shortcut. All SQL statements ran and table counts match, but this version used `CASE WHEN resume_ms` to derive `started`. Zero and NULL both take that false branch.

The fixed shortcut computes `resume_ms IS NOT NULL` instead. Rerun with `fixed.toml`. Both variants use the same schemas, three synthetic fixture states, stepwise route and projections.

The `resume-position` contract checks original data; `shelf-summary` compares a feature added in v3. There is only one route from v2, so the convergence rule is scoped to v1. To reproduce the error quickly, add `--fixture at-the-beginning`; the full matrix is still validated, and the report says it is filtered.

The [independent verifier](../../tools/verify_example.py) checks the same outcome directly with sqlite3, without calling the product.
