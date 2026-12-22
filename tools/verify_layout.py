"""Verify the shipped Pick Ticket example independently with raw SQLite and the CLI."""

from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "pick-ticket"
MIGRATIONS = Path("src/commonMain/sqldelight/migrations")
MISSING = ("M-14", 3, "blue-tape", "reserve")
TARGET = "SELECT ticket_id, slot_no, sku, note FROM pick_line ORDER BY ticket_id, slot_no"


def require(condition, explanation):
    if not condition:
        raise AssertionError(explanation)


def raw_replay(example, seed, files):
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("PRAGMA foreign_keys = ON")
        for path in (example / "db-tests/v1.sql", example / "db-tests" / seed, *files):
            db.executescript(path.read_text(encoding="utf-8"))
        require(db.execute("PRAGMA foreign_key_check").fetchall() == [], "foreign key violation")
        return db.execute(TARGET).fetchall()


def _labels(rows):
    return Counter((row[0], row[2]) for row in rows)


def verify_oracle(example=EXAMPLE):
    sequential = tuple(example / MIGRATIONS / f"{v}.sqm" for v in (1, 2))
    expected = [
        ("M-14", 1, "blue-tape", None),
        ("M-14", 2, "kraft-paper", "wide roll"),
        MISSING,
        ("M-15", 1, "blue-tape", None),
    ]
    for seed, rows in (("double-pick.sql", expected), ("empty.sql", [])):
        steps = raw_replay(example, seed, sequential)
        fixed = raw_replay(example, seed, (example / "app-shortcuts/fixed.sql",))
        broken = raw_replay(example, seed, (example / "app-shortcuts/broken.sql",))
        require(steps == rows == fixed, f"{seed}: unexpected sequential or fixed result")
        require(broken == [row for row in rows if row != MISSING], f"{seed}: wrong broken result")
        expected_loss = Counter({("M-14", "blue-tape"): 1}) if rows else Counter()
        require(_labels(steps) - _labels(broken) == expected_loss, f"{seed}: wrong multiset loss")
        require(not _labels(broken) - _labels(steps), f"{seed}: unexpected extra labels")


def run_cli(manifest, command, expected):
    proc = subprocess.run(
        [sys.executable, "-m", "upgradebraid", command, str(manifest), "--format", "json"],
        cwd=manifest.parent,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONDONTWRITEBYTECODE": "1",
             "PYTHONIOENCODING": "utf-8"},
        capture_output=True, timeout=20,
    )
    require(proc.returncode == expected and not proc.stderr,
            f"{command} {manifest.name}: expected exit {expected}; got {proc.returncode}\n"
            f"{proc.stdout.decode(errors='replace')}\n{proc.stderr.decode(errors='replace')}")
    return json.loads(proc.stdout)


def _explicit(example, destination, variant):
    for directory in ("db-tests", "app-shortcuts"):
        shutil.copytree(example / directory, destination / directory, dirs_exist_ok=True)
    (destination / "mapped").mkdir(exist_ok=True)
    for v in (1, 2):
        shutil.copyfile(example / MIGRATIONS / f"{v}.sqm", destination / "mapped" / f"{v}.sql")
    source = (example / f"{variant}.toml").read_text(encoding="utf-8")
    source, n = re.subn(r"(?ms)^\[layout\][ \t]*\n.*?(?=^\[|\Z)", "", source)
    require(n == 1, "shipped [layout] block not found")
    for v in (1, 2):
        source += f'\n[[migration]]\nfrom = {v}\nto = {v + 1}\nfile = "mapped/{v}.sql"\n'
    manifest = destination / f"{variant}.toml"
    manifest.write_text(source, encoding="utf-8")
    return manifest


def _without_provenance(report, *, imported, variant):
    require(("input_layout" in report and report["input_layout"] is not None) == imported,
            "input_layout does not identify the source")
    report.pop("input_layout", None)
    for fixture in report["fixtures"]:
        for route in fixture["routes"]:
            files = []
            for step in route["steps"]:
                start, end = step["from"], step["to"]
                if (start, end) == (1, 3):
                    provider, expected = "explicit", f"app-shortcuts/{variant}.sql"
                elif imported:
                    provider, expected = "sqldelight", (MIGRATIONS / f"{start}.sqm").as_posix()
                else:
                    provider, expected = "explicit", f"mapped/{start}.sql"
                require(step.pop("provider") == provider and step.pop("file") == expected,
                        f"step {start}->{end} did not read its expected {expected}")
                files.append(expected)
            if report["kind"] == "plan":
                require(route.pop("scripts") == files, "legacy plan scripts differ from its steps")
    return report


def verify_cli(example=EXAMPLE):
    with tempfile.TemporaryDirectory() as temp:
        destination = Path(temp)
        for variant in ("fixed", "broken"):
            mapped = _explicit(example, destination, variant)
            for command in ("plan", "check"):
                code = int(variant == "broken" and command == "check")
                left = run_cli(example / f"{variant}.toml", command, code)
                right = run_cli(mapped, command, code)
                require(
                    _without_provenance(left, imported=True, variant=variant)
                    == _without_provenance(right, imported=False, variant=variant),
                    f"{variant} {command} differs between mapped and imported routes",
                )


if __name__ == "__main__":
    verify_oracle()
    verify_cli()
    print(f"SQLite {sqlite3.sqlite_version}: 6 direct replays and 4 CLI comparisons passed.")
    print("Fixed routes match. Broken routes lose slot M-14/3 and one blue-tape label.")
