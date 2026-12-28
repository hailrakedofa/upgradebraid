"""Independent application oracle for the synthetic Import Ledger, no UpgradeBraid imports."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
import random
import sqlite3

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "import-ledger"


def synthetic(number: int) -> str:
    rng = random.Random(number)
    # IDs, finish order and ingestion order vary independently. Ties force the
    # deterministic secondary order; some sources never have a successful run.
    ids = rng.sample(range(1, 500), 15)
    seed = ["INSERT INTO sources VALUES ('mail'), ('notes'), ('empty');"]
    for ident in ids:
        source = rng.choice(("mail", "notes"))
        state = rng.choice(("ok", "ok", "error", "pending"))
        end = rng.choice(("10", "20", "30", "NULL"))
        seed.append(f"INSERT INTO runs VALUES ({ident},'{source}','{state}',{end});")
    return "\n".join(seed)


def check_seed(schema: str, seed: str, migrations: dict[str, str]) -> tuple[dict, bool]:
    answers = {}
    shapes = set()
    for variant, sql in migrations.items():
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("PRAGMA foreign_keys = ON")
            db.executescript(schema)
            db.executescript(seed)
            expected = {}
            history = list(db.execute("SELECT run_id, source, state, finished_at FROM runs"))
            for (source,) in db.execute("SELECT name FROM sources"):
                finished = [(end, ident) for ident, group, state, end in history
                            if group == source and state == "ok" and end is not None]
                expected[source] = max(finished)[1] if finished else None
            db.executescript(sql)
            values = dict(db.execute("SELECT source, run_id FROM last_success"))
            answers[variant] = values
            shapes.add((tuple(db.execute("PRAGMA table_info(last_success)")), len(values)))
            if variant != "candidate" and values != expected:
                raise AssertionError((variant, expected, values))
    if len(shapes) != 1:
        raise AssertionError("the three revisions should have the same schema and row count")
    return answers, answers["candidate"] != answers["baseline"]


def verify() -> tuple[int, int]:
    schema = (EXAMPLE / "schema.sql").read_text(encoding="utf-8")
    revisions = {p.stem: p.read_text(encoding="utf-8") for p in (EXAMPLE / "revisions").glob("*.sql")}
    if revisions.keys() != {"baseline", "candidate", "corrected"}:
        raise AssertionError("expected baseline, candidate and corrected migration files")
    for seed in sorted((EXAMPLE / "seeds").glob("*.sql")):
        answers, different = check_seed(schema, seed.read_text(encoding="utf-8"), revisions)
        if different != (seed.stem == "late-history"):
            raise AssertionError((seed.name, answers))
        if different and [answers[rev]["mail"] for rev in ("baseline", "candidate", "corrected")] != [12, 91, 12]:
            raise AssertionError(answers)
    changed = sum(check_seed(schema, synthetic(i), revisions)[1] for i in range(64))
    if not 0 < changed < 64:
        raise AssertionError("randomized controls should include both changed and unchanged observations")
    return 64, changed


if __name__ == "__main__":
    total, changed = verify()
    print(f"SQLite {sqlite3.sqlite_version}: hand-built late history 12 -> 91 -> 12; "
          f"{changed}/{total} additional deterministic histories distinguished the bad rewrite. "
          "The original and corrected SQL matched the independent oracle on every history.")
