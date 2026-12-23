#!/usr/bin/env python3
"""Measure local load-and-replay time for a deterministic SQLite upgrade matrix.

From the checkout: PYTHONPATH=src python tools/benchmark.py --rows 10000
"""

from __future__ import annotations

import argparse
import platform
import sqlite3
import statistics
import sys
import tempfile
from pathlib import Path
from time import perf_counter

from upgradebraid import Limits, Report, __version__, check, load_manifest

MANIFEST = """\
format = 1

[project]
name = "Benchmark"
target = 3

[[fixture]]
name = "synthetic-library"
version = 1
schema = "schema.sql"
seed = "seed.sql"

[[migration]]
from = 1
to = 2
file = "v1-v2.sql"

[[migration]]
from = 2
to = 3
file = "v2-v3.sql"

[[migration]]
from = 1
to = 3
file = "v1-v3.sql"

[[contract]]
name = "resume"
mode = "preserve"
key = ["id"]
min_rows = {rows}

[contract.queries]
"1" = "SELECT id, title, resume_ms FROM episode"
"2" = "SELECT id, label AS title, resume_ms FROM listen_item"
"3" = "SELECT id, label AS title, CASE started WHEN 1 THEN pos END AS resume_ms FROM library"

[[contract]]
name = "parity"
mode = "converge"
key = ["id"]
min_rows = {rows}

[contract.queries]
"3" = "SELECT id, started, pos FROM library"
"""

SCHEMA = """\
CREATE TABLE episode(id INTEGER PRIMARY KEY, title TEXT NOT NULL, resume_ms INTEGER);
"""

SEED = """\
WITH RECURSIVE sequence(id) AS (
  SELECT 1 UNION ALL SELECT id + 1 FROM sequence WHERE id < {rows}
)
INSERT INTO episode
SELECT id, printf('Recording %06d', id),
       CASE id % 3 WHEN 0 THEN NULL WHEN 1 THEN 0 ELSE id * 3 END
FROM sequence;
"""

INTERMEDIATE = """\
ALTER TABLE episode RENAME TO listen_item;
ALTER TABLE listen_item RENAME COLUMN title TO label;
"""

TARGET = """\
CREATE TABLE library(
  id INTEGER PRIMARY KEY,
  label TEXT NOT NULL,
  started INTEGER NOT NULL CHECK(started IN (0, 1)),
  pos INTEGER NOT NULL CHECK(pos >= 0)
);
INSERT INTO library
SELECT id, {label}, resume_ms IS NOT NULL, coalesce(resume_ms, 0) FROM {table};
CREATE INDEX library_started ON library(started, id);
DROP TABLE {table};
"""


def write_inputs(directory: Path, rows: int) -> Path:
    files = {
        "benchmark.toml": MANIFEST.format(rows=rows),
        "schema.sql": SCHEMA,
        "seed.sql": SEED.format(rows=rows),
        "v1-v2.sql": INTERMEDIATE,
        "v2-v3.sql": TARGET.format(label="label", table="listen_item"),
        "v1-v3.sql": TARGET.format(label="title", table="episode"),
    }
    for filename, body in files.items():
        (directory / filename).write_text(body, encoding="utf-8")
    return directory / "benchmark.toml"


def validate_report(report: Report, rows: int) -> None:
    coverage = report.coverage()
    expected = {"planned_routes": 2, "reached_target": 2, "planned_comparisons": 4,
                "passed": 4, "reference_observations": 1}
    if report.status != "pass" or any(coverage[k] != v for k, v in expected.items()):
        raise RuntimeError(f"Expected two route passes and four comparisons; got {report.to_dict()}")
    old, new = report.fixtures[0].routes
    if (old.path, new.path) != ((1, 2, 3), (1, 3)):
        raise RuntimeError(f"Unexpected route histories: {old.path}, {new.path}")
    for route in (old, new):
        for item in route.checks:
            if item.reference_rows != rows:
                raise RuntimeError(f"{route.path} compared {item.reference_rows}, not {rows} rows")
            if item.difference is not None and item.difference["after_rows"] != rows:
                raise RuntimeError(f"{route.path} returned a different row count from the fixture")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=1000, help="synthetic rows (1–100000)")
    parser.add_argument("--repeats", type=int, default=5, help="timed repetitions (1–100)")
    parser.add_argument("--step-budget", type=int, default=10_000_000,
                        help="SQLite instruction budget per phase (default: 10000000)")
    args = parser.parse_args()
    if not 1 <= args.repeats <= 100:
        parser.error("--repeats must be from 1 to 100")
    try:
        limits = Limits(max_rows=args.rows, samples=0, step_budget=args.step_budget)
        with tempfile.TemporaryDirectory(prefix="upgradebraid-benchmark-") as temp:
            manifest = write_inputs(Path(temp), args.rows)
            validate_report(check(load_manifest(manifest), limits), args.rows)  # Warm-up.
            samples = []
            for _ in range(args.repeats):
                start = perf_counter()
                report = check(load_manifest(manifest), limits)
                samples.append(perf_counter() - start)
                validate_report(report, args.rows)
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"Benchmark failed: {exc}", file=sys.stderr)
        return 1
    print(f"UpgradeBraid {__version__}; Python {platform.python_version()}; "
          f"SQLite {sqlite3.sqlite_version}; {platform.system()} {platform.machine()}")
    print(f"{args.rows:,} synthetic rows; 1->2->3 and 1->3; 4 passing comparisons; "
          f"budget {args.step_budget:,} VM steps per phase")
    print(f"Load + check median: {statistics.median(samples) * 1000:.2f} ms "
          f"over {args.repeats} timed runs (one separately validated warm-up)")
    print("Runs (ms): " + ", ".join(f"{value * 1000:.2f}" for value in samples))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
