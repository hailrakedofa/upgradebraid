"""Typed, order-independent comparison of SQLite query results."""

from __future__ import annotations

import sqlite3
from collections import Counter
from dataclasses import dataclass
from heapq import nsmallest
from types import MappingProxyType
from typing import Iterable, Mapping

# Bounds are independent of row count: a few wide or large rows can otherwise
# exhaust memory. Text counts Python code points, not encoded bytes.
MAX_COLUMNS = 256
MAX_SNAPSHOT_CELLS = 1_000_000
MAX_SNAPSHOT_PAYLOAD = 16 * 1024 * 1024
PREVIEW_LIMIT = 120
MAX_SAMPLES = 100

Cell = tuple[str, str | bytes]
Row = tuple[Cell, ...]


class ProjectionError(ValueError):
    """A query result cannot represent a comparable projection."""


@dataclass(frozen=True, slots=True)
class Snapshot:
    columns: tuple[str, ...]
    key: tuple[str, ...]
    count: int
    _keyed: Mapping[Row, Row]
    _bag: Mapping[Row, int]
    # Total TEXT code points plus BLOB bytes across every captured row.
    payload_size: int = 0


def _cell(value: object) -> Cell:
    if value is None:
        return ("null", "")
    if type(value) is int:
        return ("integer", str(value))
    if type(value) is float:
        # Python's repr round-trips SQLite's binary64 values, keeps signed
        # zero distinct when SQLite returns it, and represents infinities as
        # strings so samples remain strict JSON.
        return ("real", repr(value))
    if type(value) is str:
        return ("text", value)
    if type(value) is bytes:
        return ("blob", value)
    raise ProjectionError(f"Unsupported result value type: {type(value).__name__}")


def _ordered_rows(rows: Iterable[Row], limit: int) -> list[Row]:
    # For each kind the values have one fixed Python type, so tuple ordering
    # works even for projections mixing BLOBs, TEXT, and numbers. This is an
    # evidence order, not SQLite collation or numeric sort order.
    return nsmallest(limit, rows)


def _preview(cell: Cell) -> dict[str, object]:
    kind, value = cell
    if kind == "null":
        return {"type": kind, "value": None}
    if isinstance(value, bytes):
        preview: str = value[:PREVIEW_LIMIT].hex()
    else:
        preview = value[:PREVIEW_LIMIT]
    out: dict[str, object] = {"type": kind, "value": preview}
    if len(value) > PREVIEW_LIMIT:
        out["truncated"] = True
        out["length"] = len(value)  # Code points for TEXT, bytes for BLOB.
    return out


def _fields(columns: tuple[str, ...], row: Row) -> dict[str, dict[str, object]]:
    return {name: _preview(cell) for name, cell in zip(columns, row, strict=True)}


def capture(
    cursor: sqlite3.Cursor, *, key: tuple[str, ...] = (), max_rows: int = 10_000
) -> Snapshot:
    """Consume a query cursor, preserving full values until comparison.

    Require exact, unique result labels and exact key-column matches.
    Reject invalid or oversized input rather than comparing a prefix.
    """
    if type(max_rows) is not int or max_rows < 1:
        raise ProjectionError("max_rows must be a positive integer")
    if not cursor.description:
        raise ProjectionError("Projection must return query columns")
    columns = tuple(column[0] for column in cursor.description)
    if len(columns) > MAX_COLUMNS:
        raise ProjectionError(f"Projection exceeds the {MAX_COLUMNS}-column limit")
    if any(not name.strip() for name in columns):
        raise ProjectionError("Projection column names must not be blank")
    if len(set(columns)) != len(columns):
        raise ProjectionError("Projection column names must be unique; alias repeated names")
    if any(not isinstance(name, str) or not name.strip() for name in key):
        raise ProjectionError("Projection key columns must be nonblank names")
    key = tuple(key)
    if len(set(key)) != len(key):
        raise ProjectionError("Projection key columns must be unique")
    if absent := tuple(name for name in key if name not in columns):
        labels = ", ".join(repr(name) for name in absent)
        raise ProjectionError(f"Missing key column(s): {labels}")
    key_indices = tuple(columns.index(name) for name in key)

    keyed: dict[Row, Row] = {}
    bag: Counter[Row] = Counter()
    count = 0
    payload = 0
    for raw in cursor:
        count += 1
        if count > max_rows:
            raise ProjectionError(f"Projection exceeds the {max_rows:,}-row limit")
        if count * len(columns) > MAX_SNAPSHOT_CELLS:
            raise ProjectionError(f"Projection exceeds the {MAX_SNAPSHOT_CELLS:,}-cell limit")
        row = tuple(_cell(value) for value in raw)
        payload += sum(len(value) for kind, value in row if kind in {"text", "blob"})
        if payload > MAX_SNAPSHOT_PAYLOAD:
            raise ProjectionError("Projection exceeds the TEXT/BLOB payload limit")
        if key:
            identity = tuple(row[index] for index in key_indices)
            if any(kind == "null" for kind, _ in identity):
                raise ProjectionError(f"Projection key contains NULL at result row {count}")
            if identity in keyed:
                raise ProjectionError(f"Duplicate projection key at result row {count}")
            keyed[identity] = row
        else:
            bag[row] += 1
    return Snapshot(
        columns, key, count, MappingProxyType(keyed), MappingProxyType(bag), payload_size=payload
    )


def violation_evidence(snapshot: Snapshot, sample_limit: int) -> dict:
    """Summarize a complete bag projection, never a truncated prefix of rows."""
    if snapshot.key or type(sample_limit) is not int or not 0 <= sample_limit <= MAX_SAMPLES:
        raise ProjectionError("expected an unkeyed projection and valid sample limit")
    witnesses = [{"row": _fields(snapshot.columns, row), "multiplicity": snapshot._bag[row]}
                 for row in _ordered_rows(snapshot._bag, sample_limit)]
    return {"rows": snapshot.count, "distinct_rows": len(snapshot._bag), "samples": witnesses}


def _keyed_diff(before: Snapshot, after: Snapshot, limit: int) -> tuple[int, int, int, list]:
    old, new = before._keyed, after._keyed
    missing = old.keys() - new.keys()
    extra = new.keys() - old.keys()
    changed = [key for key in old.keys() & new.keys() if old[key] != new[key]]
    samples: list[dict[str, object]] = []
    # Prefer value-change evidence when a report is truncated.
    for kind, rows, source in (
        ("changed", changed, old),
        ("missing", missing, old),
        ("extra", extra, new),
    ):
        for key in _ordered_rows(rows, limit - len(samples)):
            sample: dict[str, object] = {"kind": kind, "key": _fields(before.key, key)}
            if kind == "changed":
                sample["fields"] = {
                    column: {"before": _preview(old_cell), "after": _preview(new_cell)}
                    for column, old_cell, new_cell in zip(
                        before.columns, old[key], new[key], strict=True
                    )
                    if old_cell != new_cell
                }
            else:
                sample["row"] = _fields(before.columns, source[key])
            samples.append(sample)
    return len(missing), len(extra), len(changed), samples


def _bag_diff(before: Snapshot, after: Snapshot, limit: int) -> tuple[int, int, int, list]:
    samples: list[dict[str, object]] = []
    totals = []
    for kind, old, new in (
        ("missing", before._bag, after._bag),
        ("extra", after._bag, before._bag),
    ):
        deltas = {row: count - new.get(row, 0) for row, count in old.items()
                  if count > new.get(row, 0)}
        totals.append(sum(deltas.values()))
        for row in _ordered_rows(deltas, limit - len(samples)):
            samples.append({
                "kind": kind, "multiplicity": deltas[row], "row": _fields(before.columns, row)
            })
    return totals[0], totals[1], 0, samples


def compare(before: Snapshot, after: Snapshot, *, sample_limit: int = 5) -> dict[str, object]:
    """Compare typed rows or keyed records independently of query row order.

    Column order is part of the projection contract. When the ordered columns
    differ, the report includes both headers; row diff counts are zero because
    aligning the results would require guessing. In keyed mode, counters count
    keys. In bag mode, they count occurrences.
    """
    if type(sample_limit) is not int or not 0 <= sample_limit <= MAX_SAMPLES:
        raise ProjectionError(f"sample_limit must be an integer from 0 to {MAX_SAMPLES}")
    if before.key != after.key:
        raise ProjectionError("Cannot compare projections using different key columns")
    result: dict[str, object] = {
        "equal": False,
        "before_rows": before.count,
        "after_rows": after.count,
        "mode": "keyed" if before.key else "bag",
        "missing": 0,
        "extra": 0,
        "changed": 0,
        "samples": [],
    }
    if before.columns != after.columns:
        result.update(
            reason="columns_mismatch",
            columns_before=list(before.columns),
            columns_after=list(after.columns),
        )
        return result
    diff = _keyed_diff if before.key else _bag_diff
    missing, extra, changed, samples = diff(before, after, sample_limit)
    result.update(
        equal=not (missing or extra or changed),
        missing=missing,
        extra=extra,
        changed=changed,
        samples=samples,
    )
    return result
