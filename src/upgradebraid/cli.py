"""Console entry point: expose testable behavior without loading a database on disk."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from ._version import __version__
from .manifest import ConfigError, load_manifest
from .render import junit, pretty_json, text_plan, text_report
from .runner import Limits, check, describe_plan


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="upgradebraid", description="Compare what your app reads after different SQLite upgrades.")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command", required=True)
    for cmd, help_text in (("plan", "validate the graph and list fixture routes without executing SQL"),
                           ("check", "run all selected histories and compare their observations")):
        s = sub.add_parser(cmd, help=help_text)
        s.add_argument("manifest", type=Path, help="path to a version-1 TOML manifest")
        s.add_argument("--fixture", action="append", default=[], metavar="NAME",
                       help="run only this fixture (repeatable; full graph is still validated)")
        s.add_argument("--max-routes", type=int, default=64, metavar="N",
                       help="refuse more than N fixture routes in the full graph (default 64)")
        formats = ("text", "json", "junit") if cmd == "check" else ("text", "json")
        s.add_argument("--format", choices=formats, default="text")
        if cmd == "check":
            s.add_argument("--max-rows", type=int, default=10_000, metavar="N",
                           help="maximum rows per projection; refusing is never a pass (default 10000)")
            s.add_argument("--step-budget", type=int, default=10_000_000, metavar="N",
                           help="SQLite VM budget per operation (default 10000000)")
            s.add_argument("--samples", type=int, default=3, metavar="N",
                           help="maximum difference witnesses per comparison (default 3)")
    return p


def _emit(out: str | bytes, *, machine: bool) -> None:
    """Write protocols as UTF-8 bytes, independent of locale and newline rules."""
    if not machine:
        print(out, flush=True)
        return
    payload = (out if isinstance(out, bytes) else out.encode("utf-8")) + b"\n"
    binary = getattr(sys.stdout, "buffer", None)
    if binary is not None:
        binary.write(payload)
        binary.flush()
    else:  # Library callers may redirect stdout to an in-memory text stream.
        sys.stdout.write(payload.decode("utf-8"))
        sys.stdout.flush()


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        manifest = load_manifest(args.manifest)
        limits = Limits(max_routes=args.max_routes, max_rows=getattr(args, "max_rows", 10_000),
                        step_budget=getattr(args, "step_budget", 10_000_000),
                        samples=getattr(args, "samples", 3))
        if args.command == "plan":
            data = describe_plan(manifest, limits, only_fixtures=args.fixture)
            out, code = (pretty_json(data) if args.format == "json" else text_plan(data)), 0
        else:
            report = check(manifest, limits, only_fixtures=args.fixture)
            if args.format == "junit":
                out = junit(report)
            elif args.format == "json":
                out = pretty_json(report.to_dict())
            else:
                out = text_report(report)
            code = report.exit_code
    except ConfigError as exc:
        if args.format == "junit":
            out = junit(config_error=str(exc))
        elif args.format == "json":
            out = pretty_json({"report_version": 1, "kind": "error", "status": "incomplete",
                               "phase": "configuration", "message": str(exc)})
        else:
            # Configuration messages can contain input filenames and labels.
            safe = ascii(str(exc))[1:-1]
            print(f"upgradebraid: {safe}", file=sys.stderr)
            return 2
        code = 2
    try:
        _emit(out, machine=args.format in {"json", "junit"})
    except BrokenPipeError:
        # A closed output stream is not a successful check.
        return 2
    return code
