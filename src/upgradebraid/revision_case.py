"""Independent, immutable observations for a pair of migration manifests."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .compare import MAX_COLUMNS
from .manifest import (MAX_CONTRACTS, MAX_MANIFEST_BYTES, ConfigError, _int, _items,
                       _name, _table, _text, _toml_file)


def _names(values: object, where: str, *, minimum: int) -> tuple[str, ...]:
    if not isinstance(values, (list, tuple)) or not minimum <= len(values) <= MAX_COLUMNS:
        raise ConfigError(f"{where} must contain {minimum} to {MAX_COLUMNS} column names")
    result = tuple(_name(v, where) for v in values)
    if len(set(result)) != len(result):
        raise ConfigError(f"{where} contains a duplicate column")
    return result


@dataclass(frozen=True)
class RevisionProjection:
    name: str
    sql: str
    columns: tuple[str, ...]
    key: tuple[str, ...] = ()
    min_rows: int = 1

    def __post_init__(self) -> None:
        _name(self.name, "projection.name")
        _text(self.sql, "projection.sql")
        try:
            size = len(self.sql.encode("utf-8"))
        except UnicodeError as exc:
            raise ConfigError("projection.sql must be valid Unicode") from exc
        if size > MAX_MANIFEST_BYTES:
            raise ConfigError("projection.sql exceeds the case file byte limit")
        cols = _names(self.columns, "projection.columns", minimum=1)
        keys = _names(self.key, "projection.key", minimum=0)
        if set(keys) - set(cols):
            raise ConfigError("projection.key must be a subset of the declared columns")
        _int(self.min_rows, "projection.min_rows", low=0)
        object.__setattr__(self, "columns", cols)
        object.__setattr__(self, "key", keys)


@dataclass(frozen=True)
class RevisionCase:
    name: str
    target: int
    projections: tuple[RevisionProjection, ...]

    def __post_init__(self) -> None:
        _name(self.name, "case.name")
        _int(self.target, "case.target", low=2)
        if (not isinstance(self.projections, (tuple, list))
                or not 1 <= len(self.projections) <= MAX_CONTRACTS
                or not all(isinstance(p, RevisionProjection) for p in self.projections)):
            raise ConfigError(f"case needs 1 to {MAX_CONTRACTS} projections")
        if len({p.name for p in self.projections}) != len(self.projections):
            raise ConfigError("duplicate revision projection name")
        object.__setattr__(self, "projections", tuple(self.projections))


def load_revision_case(path: str | Path) -> RevisionCase:
    """Read a local TOML case. Projection SQL is declared once for both sides."""
    _, raw = _toml_file(path)
    top = _table(raw, "revision case", ("format", "case", "projection"))
    _int(top["format"], "format", low=1, high=1)
    header = _table(top["case"], "case", ("name", "target"))
    projections = []
    for entry in _items(top["projection"], "projection", MAX_CONTRACTS):
        p = _table(entry, "projection", ("name", "sql", "columns"), ("key", "min_rows"))
        projections.append(RevisionProjection(**p))
    return RevisionCase(header["name"], header["target"], tuple(projections))
