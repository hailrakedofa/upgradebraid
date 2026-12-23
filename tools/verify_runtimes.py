"""Run the real example CLI matrix on locally installed, trusted interpreters."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
CASES = {"listen-later": (3, 5, 9), "pick-ticket": (2, 4, 8)}


def require(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def fingerprint(files: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted(files):
        for data in (path.relative_to(ROOT).as_posix().encode(), path.read_bytes()):
            digest.update(len(data).to_bytes(8, "big"))
            digest.update(data)
    return digest.hexdigest()


def cell(kind: str, value: str | None) -> dict:
    return {"type": kind, "value": value}


def validate(case: str, variant: str, plan: dict, checked: dict) -> None:
    fixtures, routes, comparisons = CASES[case]
    failed = 2 if variant == "broken" else 0
    coverage = dict(
        selected_fixtures=fixtures, declared_fixtures=fixtures, planned_routes=routes,
        reached_target=routes, planned_comparisons=comparisons, passed=comparisons-failed,
        failed=failed, incomplete=0, not_run=0, planned_references=2, reference_observations=2,
    )
    require(plan["kind"] == "plan" and checked["kind"] == "check"
            and plan["report_version"] == checked["report_version"] == 1, "unexpected report kind/version")
    require(plan["target"] == checked["target"] == 3 and plan["project"] == checked["project"]
            and plan["declared_fixtures"] == fixtures, "unexpected plan provenance")
    require(checked["coverage"] == coverage and checked["status"] == ("fail" if failed else "pass"),
            f"{case}/{variant}: unexpected verdict or coverage")
    plans = {(f["name"], tuple(r["path"])): r for f in plan["fixtures"] for r in f["routes"]}
    checked_routes = {(f["name"], tuple(r["path"])): r
                      for f in checked["fixtures"] for r in f["routes"]}
    require(len(plans) == routes and plans.keys() == checked_routes.keys(), "route plan differs from check")
    for route_key, result in checked_routes.items():
        expected = [(c["contract"], c["at"], c["role"]) for c in plans[route_key]["checks"]]
        actual = [(c["contract"], c["version"], c["role"]) for c in result["checks"]]
        require(expected == actual and result["completed_steps"] == len(result["path"]) - 1
                and not result["issues"], f"{route_key}: planned work not completed")

    if case == "pick-ticket":
        empty = [c for (name, _), route in checked_routes.items() if name == "empty-queue"
                 for c in route["checks"]]
        require(len(empty) == 5 and all(c["reference_rows"] == 0 and (
            c["status"] == "reference" or (
                c["status"] == "pass" and c["difference"]["before_rows"] == 0
                and c["difference"]["after_rows"] == 0 and not c["difference"]["samples"]
            )) for c in empty), "empty-queue was not checked as an empty state")

    if failed:
        fixture, contract = (("at-the-beginning", "resume-position") if case == "listen-later"
                             else ("double-pick", "ticket-slots"))
        failing = [(key, c) for key, r in checked_routes.items() for c in r["checks"] if c["status"] == "fail"]
        require(len(failing) == 2 and all(key == (fixture, (1, 3)) for key, _ in failing),
                "unexpected failing routes")
        evidence = next(c for _, c in failing if c["contract"] == contract)
        require(evidence["window"] == [1, 3] and evidence["first_difference"], "wrong failure window")
        if case == "listen-later":
            sample = {"kind": "changed", "key": {"slug": cell("text", "first-light")},
                      "fields": {"resume_ms": {"before": cell("integer", "0"), "after": cell("null", None)}}}
        else:
            key = {"ticket": cell("text", "M-14"), "slot": cell("integer", "3")}
            sample = {"kind": "missing", "key": key,
                      "row": {**key, "sku": cell("text", "blue-tape"), "note": cell("text", "reserve")}}
        require(evidence["difference"]["samples"] == [sample], "wrong typed witness")


def run(exes: list[Path], archive: Path | None, minimum: int) -> dict:
    if archive is not None:
        require(archive.is_file() and zipfile.is_zipfile(archive), "archive must be a local ZIP application")
        with zipfile.ZipFile(archive) as z:
            require("__main__.py" in z.namelist() and "upgradebraid/cli.py" in z.namelist(),
                    "archive has no UpgradeBraid CLI")
        artifact = {"mode": "archive", "path": str(archive),
                    "sha256": hashlib.sha256(archive.read_bytes()).hexdigest()}
    else:
        artifact = {"mode": "source", "path": str(ROOT / "src"),
                    "sha256": fingerprint(list((ROOT / "src/upgradebraid").glob("*.py")))}
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    if archive is None:
        env["PYTHONPATH"] = str(ROOT / "src")
    runtimes = {}
    baseline: dict = {}
    with tempfile.TemporaryDirectory(prefix="upgradebraid-runtimes-") as neutral:
        for exe in exes:
            require(exe.is_absolute() and exe.is_file() and os.access(exe, os.X_OK),
                    f"not an absolute executable file: {exe}")
            identity = str(exe.resolve())
            if identity in runtimes:
                runtimes[identity]["requested_paths"].append(str(exe))
                continue
            command = [str(exe), "-B", "-s", *([str(archive)] if archive else ["-m", "upgradebraid"])]
            def invoke(args: list[str], code: int, *, cli: bool = True) -> str:
                p = subprocess.run((command if cli else [str(exe), "-B", "-s"]) + args,
                                   cwd=neutral, env=env, capture_output=True, encoding="utf-8", timeout=30)
                require(p.returncode == code and not p.stderr,
                        f"{exe.name} {args[:2]}: expected exit {code}, got {p.returncode}: {p.stderr[:1000]}")
                return p.stdout

            python = invoke(["-c", "import platform; print(platform.python_version())"], 0, cli=False).strip()
            engine = None
            for case in CASES:
                for variant in ("fixed", "broken"):
                    manifest = str(ROOT / "examples" / case / f"{variant}.toml")
                    plan = json.loads(invoke(["plan", manifest, "--format", "json"], 0))
                    checked = json.loads(invoke(["check", manifest, "--format", "json"], int(variant == "broken")))
                    validate(case, variant, plan, checked)
                    actual_engine = checked.pop("sqlite_version")
                    require(isinstance(actual_engine, str) and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", actual_engine)
                            and (engine is None or engine == actual_engine), "invalid or unstable SQLite runtime")
                    engine = actual_engine
                    key = (case, variant)
                    reports = (plan, checked)
                    require(baseline.setdefault(key, reports) == reports,
                            f"{exe}: normalized reports differ for {case}/{variant}")
            require(not any(Path(neutral).iterdir()), "CLI wrote into its neutral working directory")
            runtimes[identity] = {"executable": str(exe), "requested_paths": [str(exe)],
                                  "python_version": python, "sqlite_version": engine, "cli_runs": 8}
    engines = sorted({v["sqlite_version"] for v in runtimes.values()})
    require(len(engines) >= minimum, f"need {minimum} distinct SQLite engines, observed {len(engines)}: {engines}")
    fixtures_hash = fingerprint([p for case in CASES for p in (ROOT / "examples" / case).rglob("*")
                                 if p.is_file() and p.suffix in {".sql", ".sqm", ".toml"}])
    return {"artifact": artifact, "example_inputs_sha256": fixtures_hash,
            "sqlite_versions": engines, "runtimes": list(runtimes.values()),
            "normalized_reports_equal": True}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--python", action="append", required=True, type=Path,
                   help="trusted local interpreter's absolute path (repeatable)")
    p.add_argument("--min-engines", type=int, default=1, help="required distinct SQLite versions")
    p.add_argument("--archive", type=Path, help="test a local application ZIP instead of the source")
    args = p.parse_args()
    try:
        require(args.min_engines >= 1, "--min-engines must be positive")
        print(json.dumps(run(args.python, args.archive.resolve() if args.archive else None,
                             args.min_engines), indent=2))
    except (OSError, ValueError, KeyError, StopIteration, TypeError, zipfile.BadZipFile,
            subprocess.TimeoutExpired) as exc:
        print(f"Runtime verification failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
