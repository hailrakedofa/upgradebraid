"""Versioned, serializable evidence; no live SQLite handles in a report."""
from __future__ import annotations

import sqlite3
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any

from ._version import __version__


@dataclass(frozen=True)
class Issue:
    status: str  # fail: a migration failed; incomplete: could not establish a verdict
    phase: str
    message: str
    contract: str | None = None
    version: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}


@dataclass
class Check:
    contract: str
    mode: str
    version: int
    role: str  # preserve / reference / peer / assertion
    reference_path: tuple[int, ...]
    status: str = "not_run"
    reason: str | None = None
    window: tuple[int, ...] = ()
    first_difference: bool = False
    reference_rows: int | None = None
    difference: dict[str, Any] | None = None
    violations: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        out = {k: v for k, v in vars(self).items() if v is not None}
        out["reference_path"] = list(self.reference_path)
        out["window"] = list(self.window)
        return out


def verdict(statuses: list[str]) -> str:
    if "fail" in statuses:
        return "fail"
    if any(s in {"incomplete", "not_run"} for s in statuses):
        return "incomplete"
    return "pass"


@dataclass(frozen=True)
class StepSource:
    source: int
    target: int
    file: str
    provider: str
    sha256: str | None = None

    def to_dict(self, outcome: str | None = None) -> dict[str, Any]:
        entry: dict[str, Any] = {"from": self.source, "to": self.target, "file": self.file,
                                 "provider": self.provider}
        if self.sha256 is not None:
            entry["sha256"] = self.sha256
        if outcome is not None:
            entry["outcome"] = outcome
        return entry


@dataclass
class RouteResult:
    path: tuple[int, ...]
    checks: list[Check]
    completed_steps: int = 0
    issues: list[Issue] = field(default_factory=list)
    sources: tuple[StepSource, ...] = ()

    def step_results(self) -> list[dict[str, Any]]:
        stopped = next((issue for issue in self.issues if issue.phase == "migration"), None)
        out = []
        for i, source in enumerate(self.sources):
            if i < self.completed_steps:
                status = "applied"
            elif i == self.completed_steps and stopped is not None:
                status = "failed" if stopped.status == "fail" else "incomplete"
            else:
                status = "not_run"
            out.append(source.to_dict(status))
        return out

    @property
    def status(self) -> str:
        return verdict([i.status for i in self.issues] + [a.status for a in self.checks])

    def to_dict(self) -> dict[str, Any]:
        return {"path": list(self.path), "status": self.status,
                "completed_steps": self.completed_steps, "steps": self.step_results(),
                "issues": [x.to_dict() for x in self.issues],
                "checks": [x.to_dict() for x in self.checks]}


@dataclass
class FixtureResult:
    name: str
    origin: int
    routes: list[RouteResult]
    issues: list[Issue] = field(default_factory=list)

    @property
    def status(self) -> str:
        return verdict([i.status for i in self.issues] + [r.status for r in self.routes])

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "origin": self.origin, "status": self.status,
                "issues": [x.to_dict() for x in self.issues],
                "routes": [r.to_dict() for r in self.routes]}


@dataclass
class Report:
    project: str
    target: int
    fixtures: list[FixtureResult]
    limits: dict[str, int]
    total_fixture_count: int
    input_layout: dict[str, Any] | None = None

    @property
    def status(self) -> str:
        return verdict([f.status for f in self.fixtures])

    @property
    def exit_code(self) -> int:
        return {"pass": 0, "fail": 1, "incomplete": 2}[self.status]

    def coverage(self) -> dict[str, int]:
        routes = [r for f in self.fixtures for r in f.routes]
        checks = [a for r in routes for a in r.checks if a.role != "reference"]
        counts = Counter(a.status for a in checks)
        return {
            "selected_fixtures": len(self.fixtures), "declared_fixtures": self.total_fixture_count,
            "planned_routes": len(routes),
            "reached_target": sum(r.completed_steps == len(r.path) - 1 for r in routes),
            "planned_comparisons": len(checks), "passed": counts["pass"],
            "failed": counts["fail"], "incomplete": counts["incomplete"],
            "not_run": counts["not_run"],
            "planned_references": sum(a.role == "reference" for r in routes for a in r.checks),
            "reference_observations": sum(a.status == "reference" for r in routes for a in r.checks),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_version": 1, "kind": "check", "tool_version": __version__,
            "sqlite_version": sqlite3.sqlite_version, "project": self.project, "target": self.target,
            "status": self.status, "limits": self.limits, "coverage": self.coverage(),
            **({"input_layout": self.input_layout} if self.input_layout is not None else {}),
            "fixtures": [f.to_dict() for f in self.fixtures],
        }
