#!/usr/bin/env python3
"""Check Listen Later's synthetic example using only Python's SQLite interface."""

from __future__ import annotations

import argparse
import sqlite3
import sys
import tomllib
from contextlib import closing
from pathlib import Path

DEFAULT_EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "listen-later"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def read_case(root: Path, variant: str) -> dict:
    with (root / f"{variant}.toml").open("rb") as handle:
        return tomllib.load(handle)


def read_sql(root: Path, relative: str) -> str:
    path = (root / relative).resolve()
    require(path.is_relative_to(root), f"SQL path escapes the example: {relative}")
    return path.read_text(encoding="utf-8")


def replay(root: Path, fixture: dict, edges: dict, route: tuple[int, ...]) -> tuple:
    with closing(sqlite3.connect(":memory:")) as database:
        database.execute("PRAGMA foreign_keys = ON")
        for filename in (fixture["schema"], fixture["seed"]):
            database.executescript(read_sql(root, filename))
        source_table = "episode" if route[0] == 1 else "listen_item"
        original = dict(database.execute(f"SELECT slug, resume_ms FROM {source_table}"))
        for at, next_version in zip(route, route[1:]):
            database.executescript(read_sql(root, edges[at, next_version]))
        schema = tuple(database.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_schema ORDER BY type, name"
        ))
        tables = {name for kind, name, _, _ in schema if kind == "table"}
        require(tables == {"catalog", "playback"}, f"Unexpected v3 tables on {route}: {tables}")
        counts = {table: database.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                  for table in ("catalog", "playback")}
        metadata = {table: tuple(database.execute(f"PRAGMA table_info({table})")) for table in counts}
        require(not database.execute("PRAGMA foreign_key_check").fetchall(),
                f"Referential integrity failed on {route}")
        # Independent app readback: reconstruct NULL vs zero in Python rather than
        # importing the tested runner or copying the manifest's SQL projection.
        resumed = {
            slug: position if started == 1 else None
            for slug, started, position in database.execute(
                "SELECT slug, started, position_ms FROM playback"
            )
        }
        return original, schema, metadata, counts, resumed


def verify(root: Path) -> list[str]:
    configs = {mode: read_case(root, mode) for mode in ("broken", "fixed")}
    require(configs["broken"]["fixture"] == configs["fixed"]["fixture"],
            "The broken and fixed cases do not use identical fixtures")
    expected_origins = {"at-the-beginning": 1, "ordinary-list": 1, "v2-install": 2}
    fixtures = configs["fixed"]["fixture"]
    require({f["name"]: f["version"] for f in fixtures} == expected_origins,
            "Listen Later no longer contains the expected v1/v2 fixtures")
    results = []
    expected_schema = None
    for fixture in fixtures:
        origin = fixture["version"]
        route_options = ((1, 2, 3), (1, 3)) if origin == 1 else ((2, 3),)
        expected_counts = None
        for mode, case in configs.items():
            edges = {(entry["from"], entry["to"]): entry["file"]
                     for entry in case["migration"]}
            for route in route_options:
                original, schema, metadata, counts, resumed = replay(root, fixture, edges, route)
                if expected_schema is None:
                    expected_schema = (schema, metadata)
                if expected_counts is None:
                    expected_counts = counts
                label = f"{fixture['name']} {mode} {'->'.join(map(str, route))}"
                require((schema, metadata) == expected_schema, f"{label}: v3 schema differs")
                require(counts == expected_counts == dict.fromkeys(counts, len(original)),
                        f"{label}: table row counts differ")
                if fixture["name"] == "at-the-beginning":
                    require("first-light" in original and original["first-light"] == 0,
                            f"{label}: first-light did not start at zero")
                expected_data = original.copy()
                if fixture["name"] == "at-the-beginning" and mode == "broken" and route == (1, 3):
                    expected_data["first-light"] = None
                require(resumed == expected_data, f"{label}: unexpected visible rows: {resumed!r}")
                suffix = f"; first-light={resumed['first-light']!r}" if "first-light" in resumed else ""
                results.append(f"{label}: catalog={counts['catalog']}, playback={counts['playback']}{suffix}")
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--example", type=Path, default=DEFAULT_EXAMPLE,
                        help="path to the Listen Later example directory")
    args = parser.parse_args()
    try:
        results = verify(args.example.resolve())
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        print(f"Independent verification failed: {exc}", file=sys.stderr)
        return 1
    print(f"SQLite {sqlite3.sqlite_version}: identical v3 schemas and per-fixture table counts")
    print("\n".join(results))
    print("Only the broken v1->v3 shortcut turns first-light from 0 into NULL.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
