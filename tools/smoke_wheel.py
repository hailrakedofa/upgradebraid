"""Install the supplied wheel without an index and exercise its real console command."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import venv
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "examples" / "listen-later"


def run(command: list[str], expected: int, work: Path, env: dict[str, str]) -> str:
    res = subprocess.run(command, cwd=work, env=env, capture_output=True, text=True, encoding="utf-8",
                         timeout=90, check=False)
    if res.returncode != expected:
        raise SystemExit(f"Unexpected exit {res.returncode}, wanted {expected}:\n"
                         f"{res.stdout}\n{res.stderr}")
    return res.stdout


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    args = parser.parse_args()
    wheel = args.wheel.resolve(strict=True)
    if not wheel.is_file() or wheel.suffix != ".whl":
        parser.error("expected a local wheel")
    with TemporaryDirectory(prefix="upgradebraid-wheel-") as folder:
        work = Path(folder)
        install = work / "venv"
        venv.EnvBuilder(with_pip=True).create(install)
        base = install / ("Scripts" if os.name == "nt" else "bin")
        py = str(base / ("python.exe" if os.name == "nt" else "python"))
        exe = str(base / ("upgradebraid.exe" if os.name == "nt" else "upgradebraid"))
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        env.pop("PYTHONHOME", None)
        env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        run([py, "-I", "-m", "pip", "install", "--no-index", "--no-deps", str(wheel)], 0, work, env)
        version = run([exe, "--version"], 0, work, env).strip()
        for example, expected_routes, comparisons in (
            ("listen-later", 5, 9), ("pick-ticket", 4, 8), ("delivery-queue", 4, 10),
        ):
            folder = ROOT / "examples" / example
            plan = json.loads(run([exe, "plan", str(folder / "fixed.toml"), "--format", "json"],
                                  0, work, env))
            if sum(len(f["routes"]) for f in plan["fixtures"]) != expected_routes:
                raise SystemExit(f"incorrect installed plan for {example}")
            for name, code, failed in (("broken", 1, 2), ("fixed", 0, 0)):
                flags = [exe, "check", str(folder / (name + ".toml"))]
                data = json.loads(run([*flags, "--format", "json"], code, work, env))
                cov = data["coverage"]
                if (cov["passed"], cov["failed"], cov["reached_target"]) != (
                        comparisons - failed, failed, expected_routes):
                    raise SystemExit(f"incorrect installed coverage in {example}/{name}: {cov}")
                if example == "delivery-queue":
                    assertions = [c for f in data["fixtures"] for r in f["routes"]
                                  for c in r["checks"] if c["role"] == "assertion"]
                    counts = sorted(c["violations"]["rows"] for c in assertions)
                    expected = [0, 0, 2, 2] if code else [0, 0, 0, 0]
                    if counts != expected or any(c["reference_path"] for c in assertions):
                        raise SystemExit(f"incorrect independent assertions in {name}: {counts}")
                if example == "pick-ticket":
                    steps = data["fixtures"][0]["routes"][0]["steps"]
                    if [s["provider"] for s in steps] != ["sqldelight", "sqldelight"]:
                        raise SystemExit("installed artifact did not report source .sqm files")
                xml = ElementTree.fromstring(run([*flags, "--format", "junit"], code, work, env))
                if int(xml.get("tests")) != comparisons or int(xml.get("failures")) != failed:
                    raise SystemExit(f"incorrect installed JUnit in {example}/{name}")
        # This is an installed executable with genuinely redirected stdout.
        # Parse original XML bytes, not replacement-decoded terminal text.
        labeled = work / "unicode-ci"
        shutil.copytree(SAMPLE, labeled)
        title = "Café & Склад"
        for case, expected, failures in (("fixed", 0, "0"), ("broken", 1, "2")):
            path = labeled / (case + ".toml")
            path.write_text(path.read_text(encoding="utf-8").replace(
                'name = "Listen Later"', f'name = "{title}"'), encoding="utf-8")
            for charset in ("cp1252", "ascii", "utf-8"):
                p = subprocess.run([exe, "check", str(path), "--format", "junit"], cwd=work,
                                   env={**env, "PYTHONIOENCODING": charset},
                                   capture_output=True, check=False, timeout=30)
                if (p.returncode, p.stderr) != (expected, b""):
                    raise SystemExit(f"installed Unicode JUnit failed under {charset}: {p.stderr!r}")
                doc = ElementTree.fromstring(p.stdout)
                if (doc.get("name"), doc.get("failures")) != (title, failures):
                    raise SystemExit("installed Unicode JUnit changed the label or verdict")
        ledger = ROOT / "examples" / "import-ledger"
        for variant, code, counts in (("candidate", 1, (2, 1)), ("corrected", 0, (3, 0))):
            flags = [exe, "compare-revisions", str(ledger / "case.toml"),
                     "--baseline", str(ledger / "baseline.toml"),
                     "--candidate", str(ledger / (variant + ".toml")), "--format", "json"]
            data = json.loads(run(flags, code, work, env))
            if (data["coverage"]["equal"], data["coverage"]["different"]) != counts:
                raise SystemExit("wrong differential rehearsal from installed wheel")
            if code:
                late = next(f for f in data["fixtures"] if f["name"] == "late-history")
                diff = late["routes"][0]["observations"][0]["difference"]
                field = diff["samples"][0]["fields"]["run_id"]
                if [field[k]["value"] for k in ("before", "after")] != ["12", "91"]:
                    raise SystemExit("missing installed differential witness")
        bad = json.loads(run([exe, "check", str(SAMPLE / "absent.toml"), "--format", "json"], 2, work, env))
        if bad.get("kind") != "error":
            raise SystemExit("invalid input did not produce a machine-readable error")
        print(f"{version}: clean offline wheel install passed version, plan, red/green JSON and JUnit, code-page checks, "
              "revision comparisons, and invalid-input checks from outside the checkout.")


if __name__ == "__main__":
    main()
