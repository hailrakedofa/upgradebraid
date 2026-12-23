"""Compare complete application projections across exact, paired revision histories."""
from __future__ import annotations

import hashlib
import sqlite3
from contextlib import ExitStack
from dataclasses import asdict, dataclass, field

from ._version import __version__
from .compare import ProjectionError, Snapshot, compare
from .graph import FixturePlan, build_plan
from .manifest import ConfigError, Edge, Fixture, Manifest, Script
from .result import StepSource
from .revision_case import RevisionCase, RevisionProjection
from .runner import Limits, MAX_OBSERVATIONS, MAX_REPORT_SAMPLES
from .sqlitebox import ExecutionError, apply_migration, clone_database, observe, seed_database

MAX_PLANNED_STEPS = 25_000
_SIDES = ("baseline", "candidate")


def _fold(statuses: list[str]) -> str:
    # A known change survives in the detailed comparisons, but cannot make an
    # incomplete rehearsal look exhaustive. An empty set is never a vacuous pass.
    if not statuses or any(s not in {"equal", "different"} for s in statuses):
        return "incomplete"
    return "different" if "different" in statuses else "equal"


@dataclass
class RevisionReport:
    case: RevisionCase
    limits: Limits
    baseline: dict
    candidate: dict
    matrix_planned: bool = False
    fixtures: list[dict] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        return "incomplete" if self.issues else _fold([f["status"] for f in self.fixtures])

    @property
    def exit_code(self) -> int:
        return {"equal": 0, "different": 1, "incomplete": 2}[self.status]

    def coverage(self) -> dict:
        routes = [r for f in self.fixtures for r in f["routes"]]
        obs = [o for r in routes for o in r["observations"]]
        return {
            "matrix_planned": self.matrix_planned,
            "fixture_names": len(self.fixtures), "reported_routes": len(routes),
            "paired_routes": sum(all(r[s] is not None for s in _SIDES) for r in routes),
            "observations": len(obs),
            **{s: sum(o["status"] == s for o in obs) for s in ("equal", "different", "incomplete")},
            "complete": self.status != "incomplete",
        }

    def to_dict(self) -> dict:
        return {
            "kind": "revision_comparison", "report_version": 1, "tool_version": __version__,
            "sqlite_version": sqlite3.sqlite_version, "case": self.case.name, "target": self.case.target,
            "status": self.status, "baseline": self.baseline, "candidate": self.candidate,
            "projections": [{"name": p.name, "columns": list(p.columns), "key": list(p.key),
                             "min_rows": p.min_rows, "sql_sha256": _sql_hash(p.sql)}
                            for p in self.case.projections],
            "limits": {**asdict(self.limits), "max_planned_steps": MAX_PLANNED_STEPS,
                       "max_observations": MAX_OBSERVATIONS, "max_report_samples": MAX_REPORT_SAMPLES},
            "coverage": self.coverage(), "issues": list(self.issues), "fixtures": self.fixtures,
        }


def _sql_hash(sql: str) -> str:
    if not isinstance(sql, str):
        raise ConfigError("SQL input must be text")
    try:
        return hashlib.sha256(sql.encode("utf-8")).hexdigest()
    except UnicodeError as exc:
        raise ConfigError("SQL input must be valid Unicode") from exc


def _origin(f: Fixture | None) -> dict | None:
    if f is None:
        return None

    def describe(s: Script) -> dict:
        # File bytes (when known) and decoded SQL are different provenance.
        return {"file": s.name, "file_sha256": s.sha256, "sql_sha256": _sql_hash(s.sql)}

    return {"version": f.version, "schema": describe(f.schema), "seed": describe(f.seed)}


def _same_script(a: Script, b: Script) -> bool:
    return a.sql == b.sql and (a.sha256 is None or b.sha256 is None or a.sha256 == b.sha256)


def _paths(plan: FixturePlan) -> dict[tuple[int, ...], tuple[Edge, ...]]:
    return {(plan.fixture.version, *(e.target for e in edges)): edges for edges in plan.routes}


def _steps(edges: tuple[Edge, ...] | None, hashes: dict[int, str]) -> list[dict] | None:
    if edges is None:
        return None
    result = []
    for e in edges:
        source = e.script
        # SQL text is available even for programmatic Script objects with no raw file SHA.
        # The manifest keeps every Script alive; overlapping routes reuse the same digest.
        if id(source) not in hashes:
            hashes[id(source)] = _sql_hash(source.sql)
        step = StepSource(e.source, e.target, source.name, e.provider, source.sha256).to_dict("not_run")
        step["sql_sha256"] = hashes[id(source)]
        result.append(step)
    return result


def _ready(origin: sqlite3.Connection, stack: ExitStack, edges: tuple[Edge, ...],
           route: dict, role: str, limits: Limits) -> sqlite3.Connection | None:
    phase = "clone"
    try:
        db = stack.enter_context(clone_database(origin, step_budget=limits.step_budget))
        phase = "migration"
        for index, edge in enumerate(edges):
            step = route[role][index]
            step["outcome"] = "incomplete"
            apply_migration(db, edge, step_budget=limits.step_budget)
            step["outcome"] = "applied"
        return db
    except ExecutionError as exc:
        route["issues"].append({"side": role, "phase": phase, "message": str(exc)})
        return None


def _pair_observation(base: sqlite3.Connection, cand: sqlite3.Connection, p: RevisionProjection,
                      limits: Limits, samples_left: list[int]) -> dict:
    result = {"projection": p.name, "status": "incomplete", "issues": []}
    snapshots: list[Snapshot] = []
    for side, db in zip(_SIDES, (base, cand), strict=True):
        try:
            snap = observe(db, p.sql, key=p.key, max_rows=limits.max_rows, step_budget=limits.step_budget)
            result[side + "_rows"] = snap.count
            if snap.columns != p.columns:
                raise ProjectionError(f"expected columns {p.columns!r}, got {snap.columns!r}")
            if side == "baseline" and snap.count < p.min_rows:
                raise ProjectionError(f"baseline returned {snap.count} rows; min_rows requires {p.min_rows}")
            snapshots.append(snap)
        except (ExecutionError, ProjectionError) as exc:
            result["issues"].append({"side": side, "phase": "projection", "message": str(exc)})
    if len(snapshots) == 2:
        # Not a digest, a row count, a report sample, or an intersection.
        # Both snapshots are complete with the same explicit column contract.
        diff = compare(*snapshots, sample_limit=min(limits.samples, samples_left[0]))
        samples_left[0] -= len(diff["samples"])
        result.update(status="equal" if diff["equal"] else "different", difference=diff)
    return result


def _paired_fixture(a: FixturePlan | None, b: FixturePlan | None, case: RevisionCase,
                    limits: Limits, samples_left: list[int], hashes: dict[int, str]) -> dict:
    base, cand = a.fixture if a else None, b.fixture if b else None
    result = {"name": (base or cand).name, "baseline": _origin(base), "candidate": _origin(cand),
              "status": "incomplete", "issues": [], "routes": []}
    left, right = (_paths(a) if a else {}), (_paths(b) if b else {})
    if base is None or cand is None:
        result["issues"].append("fixture is absent from " + ("baseline" if base is None else "candidate"))
    elif (base.version != cand.version or not _same_script(base.schema, cand.schema)
            or not _same_script(base.seed, cand.seed)):
        result["issues"].append("fixture origins disagree (version, schema, or seed); no replay")

    work = []
    for versions in sorted(left.keys() | right.keys()):
        le, re = left.get(versions), right.get(versions)
        route = {"path": list(versions), "baseline": _steps(le, hashes), "candidate": _steps(re, hashes),
                 "status": "incomplete", "issues": [],
                 "observations": [{"projection": p.name, "status": "incomplete"} for p in case.projections]}
        result["routes"].append(route)
        if le is None or re is None:
            route["issues"].append({"side": "baseline" if le is None else "candidate",
                                    "phase": "alignment", "message": "no route with this exact version path"})
        else:
            work.append((le, re, route))
    if result["issues"] or not work:
        return result
    try:
        # A fixture seed may generate values. Execute it ONCE and clone that
        # committed database for every side of every route in this fixture.
        with seed_database(base, step_budget=limits.step_budget) as origin:
            for le, re, route in work:
                with ExitStack() as stack:
                    old = _ready(origin, stack, le, route, "baseline", limits)
                    new = _ready(origin, stack, re, route, "candidate", limits)
                    if old is None or new is None:
                        continue
                    obs = [_pair_observation(old, new, p, limits, samples_left) for p in case.projections]
                    route.update(status=_fold([o["status"] for o in obs]), observations=obs)
    except ExecutionError as exc:
        result["issues"].append(f"shared origin: {exc}")
    if not result["issues"]:
        result["status"] = _fold([r["status"] for r in result["routes"]])
    return result


def compare_revisions(baseline: Manifest, candidate: Manifest, case: RevisionCase,
                      limits: Limits | None = None) -> RevisionReport:
    """Rehearse the union of exact fixture/version paths. No database file is opened.

    'equal' only concerns these declared projections, fixtures and routes.
    Differences are not necessarily defects. An incomplete matrix has priority
    over differences proven elsewhere; those witnesses remain in the report.
    """
    limits = limits or Limits()

    def revision(m: Manifest) -> dict:
        return {"project": m.name, "target": m.target, "declared_fixtures": len(m.fixtures)}

    report = RevisionReport(case, limits, revision(baseline), revision(candidate))
    if baseline.target != case.target or candidate.target != case.target:
        report.issues.append("baseline, candidate and case must have the same target version")
        return report
    plans = []
    for role, m in zip(_SIDES, (baseline, candidate), strict=True):
        try:
            # Validate each complete graph, including existing v1 contracts, but
            # use only the invariant case projection for cross-revision evidence.
            plans.append({p.fixture.name: p for p in build_plan(m, limits.max_routes)})
        except ConfigError as exc:
            report.issues.append(f"{role} planning: {exc}")
    if report.issues:
        return report
    left, right = plans
    fixture_names = sorted(left.keys() | right.keys())
    n_routes = steps = 0
    for name in fixture_names:
        paths_a = _paths(left[name]) if name in left else {}
        paths_b = _paths(right[name]) if name in right else {}
        n_routes += len(paths_a.keys() | paths_b.keys())
        steps += sum(map(len, paths_a.values())) + sum(map(len, paths_b.values()))
    if n_routes > limits.max_routes:
        report.issues.append(f"union of {n_routes} fixture routes exceeds max_routes={limits.max_routes}")
    if n_routes * len(case.projections) * 2 > MAX_OBSERVATIONS:
        report.issues.append(f"planned observations exceed {MAX_OBSERVATIONS:,} single-side projections")
    if steps > MAX_PLANNED_STEPS:
        report.issues.append(f"planned migration steps exceed {MAX_PLANNED_STEPS:,} across both revisions")
    if not report.issues:
        report.matrix_planned = True
        samples_left = [MAX_REPORT_SAMPLES]
        hashes: dict[int, str] = {}
        for name in fixture_names:
            result = _paired_fixture(left.get(name), right.get(name), case, limits, samples_left, hashes)
            report.fixtures.append(result)
    return report
