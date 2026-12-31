"""Validate migration graph coverage and enumerate bounded, deterministic routes."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .manifest import (
    MAX_CONTRACTS,
    MAX_FIXTURES,
    MAX_MIGRATIONS,
    MAX_VERSION,
    ConfigError,
    Edge,
    Fixture,
    Manifest,
)

DEFAULT_MAX_ROUTES = 64
HARD_MAX_ROUTES = 4096


@dataclass(frozen=True)
class FixturePlan:
    fixture: Fixture
    routes: tuple[tuple[Edge, ...], ...]


def build_plan(
    manifest: Manifest, max_routes: int = DEFAULT_MAX_ROUTES,
) -> tuple[FixturePlan, ...]:
    """Return fixture plans in manifest order, with route versions lexicographic.

    Count paths during a reverse topological pass before allocating any routes.
    Strictly increasing versions are already a topological ordering.
    """
    if type(max_routes) is not int or not 1 <= max_routes <= HARD_MAX_ROUTES:
        raise ConfigError(f"max_routes must be an integer from 1 to {HARD_MAX_ROUTES}")
    target = manifest.target
    if type(target) is not int or not 2 <= target <= MAX_VERSION:
        raise ConfigError(f"project target must be an integer from 2 to {MAX_VERSION}")
    for values, label, maximum in (
        (manifest.migrations, "migrations", MAX_MIGRATIONS),
        (manifest.fixtures, "fixtures", MAX_FIXTURES),
        (manifest.contracts, "contracts", MAX_CONTRACTS),
    ):
        if not 1 <= len(values) <= maximum:
            raise ConfigError(f"expected 1 to {maximum} {label}")

    outgoing: dict[int, list[Edge]] = defaultdict(list)
    endpoints: set[tuple[int, int]] = set()
    for edge in manifest.migrations:
        start, end = edge.source, edge.target
        if not (
            type(start) is int and type(end) is int and 1 <= start < end <= target
        ):
            raise ConfigError(f"migration {start!r} -> {end!r} must increase toward {target}")
        if (start, end) in endpoints:
            raise ConfigError(f"duplicate migration {start} -> {end}")
        endpoints.add((start, end))
        outgoing[start].append(edge)
    for edges in outgoing.values():
        edges.sort(key=lambda edge: edge.target)

    counts = {target: 1}
    for version in sorted(outgoing, reverse=True):
        counts[version] = min(
            max_routes + 1, sum(counts.get(edge.target, 0) for edge in outgoing[version]),
        )
    for start, end in sorted(endpoints):
        if not counts.get(end):
            raise ConfigError(f"migration {start} -> {end} cannot reach target {target}")

    origins = set()
    fixtures = set()
    total = 0
    for fixture in manifest.fixtures:
        origin = fixture.version
        if type(origin) is not int or not 1 <= origin < target:
            raise ConfigError(f"fixture {fixture.name!r} must start before target {target}")
        if fixture.name in fixtures:
            raise ConfigError(f"duplicate fixture name {fixture.name!r}")
        fixtures.add(fixture.name)
        if not counts.get(origin):
            raise ConfigError(f"fixture {fixture.name!r} at {origin} has no route to target {target}")
        origins.add(origin)
        total += counts[origin]
    if total > max_routes:
        raise ConfigError(
            f"more than {max_routes} fixture routes; "
            "raise the route limit or split the scenarios into separate manifests"
        )

    reachable = set(origins)
    for start in sorted(outgoing):
        if start in reachable:
            reachable.update(edge.target for edge in outgoing[start])
    for start, end in sorted(endpoints):
        if start not in reachable:
            raise ConfigError(f"migration {start} -> {end} is not exercised by any fixture")

    covered = set()
    contracts = set()
    for contract in manifest.contracts:
        if contract.name in contracts:
            raise ConfigError(f"duplicate contract name {contract.name!r}")
        contracts.add(contract.name)
        if contract.mode not in ("preserve", "converge", "assert-empty") or not contract.origins:
            raise ConfigError(f"contract {contract.name!r} needs a valid mode and fixture origins")
        if type(contract.min_rows) is not int or not 0 <= contract.min_rows <= MAX_VERSION:
            raise ConfigError(f"contract {contract.name!r} has invalid min_rows")
        if contract.mode == "assert-empty" and (contract.key != () or contract.min_rows != 0):
            raise ConfigError(f"assert-empty contract {contract.name!r} expects an empty key "
                              "and min_rows=0 in the Python API")
        for origin in contract.origins:
            if type(origin) is not int or origin not in origins:
                raise ConfigError(f"contract {contract.name!r} has no fixture at {origin!r}")
            if contract.mode == "converge" and counts[origin] < 2:
                raise ConfigError(
                    f"converge contract {contract.name!r} needs at least two routes from {origin}"
                )
            covered.add(origin)
        for version, query in contract.queries.items():
            if type(version) is not int or not 1 <= version <= MAX_VERSION:
                raise ConfigError(f"contract {contract.name!r} has invalid query version {version!r}")
            if not isinstance(query, str) or not query.strip() or "\0" in query:
                raise ConfigError(
                    f"contract {contract.name!r} query at version {version} "
                    "must be a nonblank string without NUL"
                )
        required = {target}
        if contract.mode == "preserve":
            required.update(contract.origins)
        missing = sorted(required - contract.queries.keys())
        if missing:
            raise ConfigError(
                f"contract {contract.name!r}: missing queries at versions "
                f"{', '.join(map(str, missing))}"
            )
        if contract.mode == "converge" and contract.queries.keys() != required:
            extras = sorted(contract.queries.keys() - required)
            raise ConfigError(
                f"contract {contract.name!r}: unexpected queries at versions "
                f"{', '.join(map(str, extras))}"
            )
        if contract.mode in ("preserve", "assert-empty"):
            # Preserve reads the starting fixture. An assertion runs strictly after
            # an applied edge, on every path that actually visits the checkpoint.
            visited = set(contract.origins)
            arrivals = set()
            for start in sorted(outgoing):
                if start in visited:
                    destinations = {edge.target for edge in outgoing[start]}
                    visited.update(destinations)
                    arrivals.update(destinations)
            checked = arrivals if contract.mode == "assert-empty" else visited
            irrelevant = sorted(contract.queries.keys() - checked)
            if irrelevant:
                raise ConfigError(
                    f"contract {contract.name!r}: no applicable route visits query "
                    f"versions {', '.join(map(str, irrelevant))}"
                )
    for fixture in manifest.fixtures:
        if fixture.version not in covered:
            raise ConfigError(f"fixture {fixture.name!r} has no applicable contract")

    def enumerate_routes(start: int) -> tuple[tuple[Edge, ...], ...]:
        routes = []
        stack: list[tuple[int, tuple[Edge, ...]]] = [(start, ())]
        while stack:
            version, prefix = stack.pop()
            if version == target:
                routes.append(prefix)
            else:
                for edge in reversed(outgoing[version]):
                    stack.append((edge.target, (*prefix, edge)))
        return tuple(routes)

    by_origin = {origin: enumerate_routes(origin) for origin in sorted(origins)}
    return tuple(
        FixturePlan(fixture, by_origin[fixture.version]) for fixture in manifest.fixtures
    )
