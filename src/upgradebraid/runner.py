"""Plan and replay independent version histories, then compare declared observations."""
from __future__ import annotations

import sqlite3
from dataclasses import asdict, dataclass
from typing import Iterable

from .compare import ProjectionError, Snapshot, compare, violation_evidence
from .graph import FixturePlan, build_plan
from .manifest import ConfigError, Contract, Edge, Fixture, Manifest
from .result import Check, FixtureResult, Issue, Report, RouteResult, StepSource
from .sqlitebox import (BudgetError, ExecutionError, UnsupportedError, apply_migration,
                        clone_database, observe, seed_database)

MAX_OBSERVATIONS = 10_000  # Avoid allocating an unbounded evidence matrix.
MAX_REPORT_SAMPLES = 200
MAX_REFERENCE_CELLS = 1_000_000
MAX_REFERENCE_PAYLOAD = 16 * 1024 * 1024


@dataclass(frozen=True)
class Limits:
    max_routes: int = 64
    max_rows: int = 10_000
    step_budget: int = 10_000_000
    samples: int = 3

    def __post_init__(self) -> None:
        for key, low, high in (("max_routes", 1, 4096), ("max_rows", 1, 100_000),
                               ("step_budget", 1, 1_000_000_000), ("samples", 0, 100)):
            value = getattr(self, key)
            if type(value) is not int or not low <= value <= high:
                raise ConfigError(f"{key} must be an integer from {low:,} to {high:,}")


def _contracts(m: Manifest, f: Fixture) -> tuple[Contract, ...]:
    return tuple(c for c in m.contracts if f.version in c.origins)


def _path(origin: int, edges: tuple[Edge, ...]) -> tuple[int, ...]:
    return (origin, *(e.target for e in edges))


def select_plans(manifest: Manifest, limits: Limits,
                 only_fixtures: Iterable[str] = ()) -> tuple[FixturePlan, ...]:
    plans = build_plan(manifest, limits.max_routes)
    if isinstance(only_fixtures, str):
        raise ConfigError("only_fixtures must be a sequence of complete fixture names")
    selected = set(only_fixtures)
    unknown = selected - {p.fixture.name for p in plans}
    if unknown:
        raise ConfigError("unknown fixture(s): " + ", ".join(repr(n) for n in sorted(unknown)))
    chosen = tuple(p for p in plans if not selected or p.fixture.name in selected)
    cost = 0
    for plan in chosen:
        contracts = _contracts(manifest, plan.fixture)
        comparisons = 0
        for index, route in enumerate(plan.routes):
            for edge in route:
                for contract in contracts:
                    if edge.target in contract.queries:
                        cost += 1
                        if contract.mode != "converge" or index != 0:
                            comparisons += 1  # A captured convergence reference is not a comparison.
            if cost > MAX_OBSERVATIONS:
                raise ConfigError(f"more than {MAX_OBSERVATIONS:,} planned observations; "
                                  "restrict fixtures or split the manifest")
        if comparisons == 0:
            raise ConfigError(f"fixture {plan.fixture.name!r} has no planned comparisons")
    return chosen


def _records(f: Fixture, edges: tuple[Edge, ...], contracts: tuple[Contract, ...],
             ref_path: tuple[int, ...], is_ref: bool) -> RouteResult:
    checks = []
    for edge in edges:
        for c in contracts:
            if edge.target not in c.queries:
                continue
            if c.mode == "assert-empty":
                role, reference = "assertion", ()
            elif c.mode == "preserve":
                role, reference = "preserve", (f.version,)
            else:
                role, reference = ("reference" if is_ref else "peer"), ref_path
            checks.append(Check(c.name, c.mode, edge.target, role, reference))
    sources = tuple(StepSource(e.source, e.target, e.script.name, e.provider, e.script.sha256)
                    for e in edges)
    return RouteResult(_path(f.version, edges), checks, sources=sources)


@dataclass
class _Retained:
    cells: int = 0
    payload: int = 0

    def accept(self, snap: Snapshot, contract: Contract) -> Snapshot:
        if snap.count < contract.min_rows:
            raise ProjectionError(f"reference returned {snap.count} row(s); "
                                  f"min_rows requires {contract.min_rows}")
        new_cells = self.cells + snap.count * len(snap.columns)
        new_payload = self.payload + snap.payload_size
        if new_cells > MAX_REFERENCE_CELLS or new_payload > MAX_REFERENCE_PAYLOAD:
            raise ProjectionError("retained references exceed this fixture's cell or payload limit; "
                                  "split contracts, project fewer fields or reduce fixture size")
        self.cells, self.payload = new_cells, new_payload
        return snap


def _read(conn: sqlite3.Connection, c: Contract, version: int, limits: Limits) -> Snapshot:
    return observe(conn, c.queries[version], key=c.key, max_rows=limits.max_rows,
                   step_budget=limits.step_budget)


def _explain_unrun(route: RouteResult, reason: str) -> None:
    for check in route.checks:
        if check.status == "not_run" and check.reason is None:
            check.reason = reason


def _check_route(base: sqlite3.Connection, route: RouteResult, edges: tuple[Edge, ...],
                 contracts: dict[str, Contract], references: dict[str, Snapshot],
                 retained: _Retained, limits: Limits, samples_left: list[int]) -> None:
    # Recording all planned checks upfront makes a broken early edge visible as
    # missing coverage, instead of silently reducing the denominator.
    by_version: dict[int, list[Check]] = {}
    for check in route.checks:
        by_version.setdefault(check.version, []).append(check)
    last_passed: dict[str, int] = {}
    observed_difference: set[str] = set()
    try:
        with clone_database(base, step_budget=limits.step_budget) as conn:
            for position, edge in enumerate(edges, start=1):
                try:
                    apply_migration(conn, edge, step_budget=limits.step_budget)
                except ExecutionError as exc:
                    level = "incomplete" if isinstance(exc, (BudgetError, UnsupportedError)) else "fail"
                    route.issues.append(Issue(level, "migration", str(exc)))
                    _explain_unrun(route, f"migration {edge.source} -> {edge.target} did not complete")
                    return
                route.completed_steps += 1
                for item in by_version.get(edge.target, ()):
                    c = contracts[item.contract]
                    if item.role in {"preserve", "peer"} and c.name not in references:
                        item.reason = ("origin reference unavailable" if c.mode == "preserve"
                                       else "reference route observation unavailable")
                        continue
                    try:
                        got = _read(conn, c, edge.target, limits)
                        if item.role == "assertion":
                            evidence = violation_evidence(got, min(limits.samples, samples_left[0]))
                            samples_left[0] -= len(evidence["samples"])
                            item.violations = evidence
                            item.status = "fail" if got.count else "pass"
                            continue
                        if item.role == "reference":
                            references[c.name] = retained.accept(got, c)
                            item.status, item.reference_rows = "reference", got.count
                            continue
                        ref = references[c.name]
                        item.reference_rows = ref.count
                        result = compare(ref, got, sample_limit=min(limits.samples, samples_left[0]))
                        samples_left[0] -= len(result["samples"])
                        item.difference = result
                        item.status = "pass" if result["equal"] else "fail"
                        if item.role == "preserve":
                            start = last_passed.get(c.name, 0)
                            item.window = route.path[start:position + 1]
                            if result["equal"]:
                                last_passed[c.name] = position
                            elif c.name not in observed_difference:
                                item.first_difference = True
                                observed_difference.add(c.name)
                    except (ProjectionError, ExecutionError) as exc:
                        item.status, item.reason = "incomplete", str(exc)
    except ExecutionError as exc:
        route.issues.append(Issue("incomplete", "clone", str(exc)))
        _explain_unrun(route, "could not create an independent starting database")


def _fixture(plan: FixturePlan, contracts: tuple[Contract, ...], limits: Limits,
             samples_left: list[int]) -> FixtureResult:
    f = plan.fixture
    reference_path = _path(f.version, plan.routes[0])
    result = FixtureResult(f.name, f.version, [
        _records(f, edges, contracts, reference_path, i == 0)
        for i, edges in enumerate(plan.routes)
    ])
    references: dict[str, Snapshot] = {}
    retained = _Retained()
    lookup = {c.name: c for c in contracts}
    try:
        with seed_database(f, step_budget=limits.step_budget) as base:
            for c in contracts:
                if c.mode != "preserve":
                    continue
                try:
                    references[c.name] = retained.accept(_read(base, c, f.version, limits), c)
                except (ExecutionError, ProjectionError) as exc:
                    result.issues.append(Issue("incomplete", "origin",
                                              f"{c.name} at v{f.version}: {exc}",
                                              contract=c.name, version=f.version))
            for edges, route in zip(plan.routes, result.routes, strict=True):
                _check_route(base, route, edges, lookup, references, retained, limits, samples_left)
    except ExecutionError as exc:
        result.issues.append(Issue("incomplete", "fixture", str(exc)))
        for route in result.routes:
            _explain_unrun(route, "fixture could not be seeded")
    return result


def _input_layout(manifest: Manifest) -> dict | None:
    if manifest.layout is None:
        return None
    layout = manifest.layout
    return {"kind": layout.kind, "directory": layout.directory,
            "first_version": layout.first_version, "code_migrations": layout.code_migrations,
            "excluded_older": list(layout.excluded_older)}


def check(manifest: Manifest, limits: Limits | None = None, *,
          only_fixtures: Iterable[str] = ()) -> Report:
    """Rehearse declared fixture histories. Invalid matrices raise ConfigError."""
    limits = limits or Limits()
    plans = select_plans(manifest, limits, only_fixtures)
    samples_left = [MAX_REPORT_SAMPLES]
    fixtures = [_fixture(p, _contracts(manifest, p.fixture), limits, samples_left) for p in plans]
    return Report(manifest.name, manifest.target, fixtures,
                  {**asdict(limits), "max_report_samples": MAX_REPORT_SAMPLES,
                   "max_observations": MAX_OBSERVATIONS}, len(manifest.fixtures), _input_layout(manifest))


def describe_plan(manifest: Manifest, limits: Limits | None = None, *,
                  only_fixtures: Iterable[str] = ()) -> dict:
    """Describe the verified graph without executing any SQL."""
    plans = select_plans(manifest, limits or Limits(), only_fixtures)
    result = []
    for plan in plans:
        f = plan.fixture
        contracts = _contracts(manifest, f)
        routes = []
        ref_path = _path(f.version, plan.routes[0])
        for i, route in enumerate(plan.routes):
            record = _records(f, route, contracts, ref_path, i == 0)
            routes.append({"path": list(record.path), "scripts": [e.script.name for e in route],
                           "steps": [s.to_dict() for s in record.sources],
                           "checks": [{"contract": a.contract, "at": a.version, "role": a.role}
                                      for a in record.checks]})
        result.append({"name": f.name, "origin": f.version, "routes": routes})
    return {"report_version": 1, "kind": "plan", "project": manifest.name,
            "target": manifest.target, "fixtures": result,
            **({"input_layout": _input_layout(manifest)} if manifest.layout else {}),
            "declared_fixtures": len(manifest.fixtures)}
