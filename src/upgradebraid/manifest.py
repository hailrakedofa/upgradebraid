"""Typed loading for version 1 of the UpgradeBraid manifest format."""

from __future__ import annotations

import hashlib
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import MappingProxyType

from .errors import ConfigError
from .sqldelight import discover

MAX_MANIFEST_BYTES = 256 * 1024
MAX_SCRIPT_BYTES = 2 * 1024 * 1024
MAX_PROJECT_SQL_BYTES = 16 * 1024 * 1024
MAX_VERSION = 2_147_483_647
MAX_MIGRATIONS = 256
MAX_FIXTURES = 64
MAX_CONTRACTS = 64
MAX_NAME_CHARS = 128
MAX_LAYOUT_ENTRIES = 1024


@dataclass(frozen=True)
class Script:
    name: str
    sql: str
    sha256: str | None = None  # Digest of exact file bytes, including any BOM.


@dataclass(frozen=True)
class Edge:
    source: int
    target: int
    script: Script
    provider: str = "explicit"


@dataclass(frozen=True)
class Fixture:
    name: str
    version: int
    schema: Script
    seed: Script


@dataclass(frozen=True)
class Contract:
    name: str
    mode: str
    key: tuple[str, ...]
    min_rows: int
    origins: tuple[int, ...]
    queries: Mapping[int, str]

    def __post_init__(self) -> None:
        # A frozen dataclass alone does not protect a caller-owned dictionary.
        object.__setattr__(self, "queries", MappingProxyType(dict(self.queries)))


@dataclass(frozen=True)
class Layout:
    kind: str
    directory: str
    first_version: int
    code_migrations: str
    excluded_older: tuple[str, ...]


@dataclass(frozen=True)
class Manifest:
    name: str
    target: int
    fixtures: tuple[Fixture, ...]
    migrations: tuple[Edge, ...]
    contracts: tuple[Contract, ...]
    layout: Layout | None = None


def _text(value: object, where: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ConfigError(f"{where} must be a nonblank string without NUL")
    return value


def _name(value: object, where: str) -> str:
    result = _text(value, where)
    if (
        result != result.strip()
        or len(result) > MAX_NAME_CHARS
        or not all(ch.isprintable() for ch in result)
    ):
        raise ConfigError(
            f"{where} must be printable, trimmed, and at most {MAX_NAME_CHARS} characters"
        )
    return result


def _int(value: object, where: str, low: int = 1, high: int = MAX_VERSION) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ConfigError(f"{where} must be an integer from {low} to {high}")
    return value


def _table(
    value: object,
    where: str,
    required: tuple[str, ...],
    optional: tuple[str, ...] = (),
) -> dict:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} must be a table")
    unknown = sorted(value.keys() - set(required) - set(optional))
    missing = [key for key in required if key not in value]
    if unknown:
        raise ConfigError(f"{where}: unknown key {unknown[0]!r}")
    if missing:
        raise ConfigError(f"{where}: missing required key {missing[0]!r}")
    return value


def _items(value: object, where: str, maximum: int, minimum: int = 1) -> list:
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise ConfigError(f"{where} must be an array with {minimum} to {maximum} entries")
    return value


def _read(path: Path, display: str, limit: int) -> bytes:
    try:
        if not path.is_file():
            raise ConfigError(f"{display}: expected a regular file")
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
    except OSError as exc:
        raise ConfigError(f"{display}: could not read file ({exc.strerror})") from exc
    if len(data) > limit:
        raise ConfigError(f"{display}: exceeds the {limit:,}-byte limit")
    return data


class _Scripts:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.cache: dict[Path, Script] = {}
        self.total = 0

    def load(self, value: object, where: str) -> Script:
        local = _relative(value, where, suffix=".sql")
        text = local.as_posix()
        try:
            path = (self.root / Path(*local.parts)).resolve()
        except (OSError, RuntimeError) as exc:
            raise ConfigError(f"{where}: could not resolve {text!r}") from exc
        if not path.is_relative_to(self.root):
            raise ConfigError(f"{where}: SQL file points outside the project: {text!r}")
        if path.suffix.lower() != ".sql":
            raise ConfigError(f"{where}: resolved SQL file must end in .sql")
        return self._read_canonical(path)

    def _read_canonical(self, path: Path) -> Script:
        if path not in self.cache:
            readable = path.relative_to(self.root).as_posix()
            data = _read(path, readable, MAX_SCRIPT_BYTES)
            self.total += len(data)
            if self.total > MAX_PROJECT_SQL_BYTES:
                raise ConfigError(f"total SQL inputs exceed {MAX_PROJECT_SQL_BYTES:,} bytes")
            try:
                sql = data.decode("utf-8-sig")
            except UnicodeError as exc:
                raise ConfigError(f"{readable}: SQL file must be UTF-8") from exc
            self.cache[path] = Script(readable, _text(sql, readable), hashlib.sha256(data).hexdigest())
        return self.cache[path]


def _relative(value: object, where: str, *, suffix: str = "") -> PurePosixPath:
    text = _text(value, where)
    local = PurePosixPath(text)
    if (
        not local.parts
        or local.is_absolute()
        or PureWindowsPath(text).anchor
        or "\\" in text
        or ":" in text
        or ".." in local.parts
        or (suffix and local.suffix.lower() != suffix)
        or not all(ch.isprintable() for ch in text)
    ):
        label = f"{suffix} path" if suffix else "directory"
        raise ConfigError(f"{where}: expected a project-relative {label} using '/'")
    return local


def _layout(raw: object, scripts: _Scripts, target: int,
            explicit: tuple[Edge, ...]) -> tuple[Layout, tuple[Edge, ...]]:
    table = _table(raw, "layout", ("kind", "directory", "code_migrations"), ("first_version",))
    if table["kind"] != "sqldelight":
        raise ConfigError("layout.kind must be 'sqldelight'")
    if table["code_migrations"] != "none":
        raise ConfigError(
            "layout.code_migrations must be 'none'; SQLDelight code migration callbacks "
            "are unsupported and are not inferred"
        )
    first = _int(table.get("first_version", 1), "layout.first_version", high=target - 1)
    if target - first + len(explicit) > MAX_MIGRATIONS:
        raise ConfigError(f"layout and explicit migrations exceed the {MAX_MIGRATIONS}-edge limit")
    local = _relative(table["directory"], "layout.directory")
    discovery = discover(scripts.root, local, first=first, target=target,
                         max_entries=MAX_LAYOUT_ENTRIES, max_version=MAX_VERSION)
    explicit_pairs = {(e.source, e.target) for e in explicit}
    for version, _ in discovery.files:
        if (version, version + 1) in explicit_pairs:
            raise ConfigError(f"duplicate migration {version} -> {version + 1} in layout and explicit declarations")

    imported = []
    for version, path in discovery.files:
        try:
            if path.is_symlink() or path.resolve() != path:
                raise ConfigError(f"layout migration {path.name!r} cannot be redirected")
        except (OSError, RuntimeError) as exc:
            raise ConfigError(f"could not resolve layout migration {path.name!r}") from exc
        script = scripts._read_canonical(path)
        imported.append(Edge(version, version + 1, script, provider="sqldelight"))
    layout = Layout("sqldelight", local.as_posix(), first, "none", discovery.excluded_older)
    return layout, tuple(imported)


def _unique(value: str, seen: set[str], where: str) -> str:
    if value in seen:
        raise ConfigError(f"{where}: duplicate name {value!r}")
    seen.add(value)
    return value


def _migrations(raw: object, scripts: _Scripts, target: int, *, minimum: int = 1) -> tuple[Edge, ...]:
    result = []
    seen = set()
    for i, item in enumerate(_items(raw, "migration", MAX_MIGRATIONS, minimum=minimum), 1):
        where = f"migration #{i}"
        table = _table(item, where, ("from", "to", "file"))
        source = _int(table["from"], f"{where}.from")
        dest = _int(table["to"], f"{where}.to")
        if not source < dest <= target:
            raise ConfigError(f"{where}: expected from < to <= project.target ({target})")
        if (source, dest) in seen:
            raise ConfigError(f"{where}: duplicate migration {source} -> {dest}")
        seen.add((source, dest))
        result.append(Edge(source, dest, scripts.load(table["file"], f"{where}.file")))
    return tuple(result)


def _fixtures(raw: object, scripts: _Scripts, target: int) -> tuple[Fixture, ...]:
    result = []
    seen: set[str] = set()
    for i, item in enumerate(_items(raw, "fixture", MAX_FIXTURES), 1):
        where = f"fixture #{i}"
        table = _table(item, where, ("name", "version", "schema", "seed"))
        name = _unique(_name(table["name"], f"{where}.name"), seen, where)
        version = _int(table["version"], f"{where}.version", high=target - 1)
        result.append(
            Fixture(
                name,
                version,
                scripts.load(table["schema"], f"{where}.schema"),
                scripts.load(table["seed"], f"{where}.seed"),
            )
        )
    return tuple(result)


def _contracts(raw: object, versions: tuple[int, ...], target: int) -> tuple[Contract, ...]:
    result = []
    seen: set[str] = set()
    for i, item in enumerate(_items(raw, "contract", MAX_CONTRACTS), 1):
        where = f"contract #{i}"
        table = _table(
            item, where, ("name", "mode", "queries"), ("key", "min_rows", "origins"),
        )
        name = _unique(_name(table["name"], f"{where}.name"), seen, where)
        where = f"contract {name!r}"
        mode = _text(table["mode"], f"{where}.mode")
        if mode not in ("preserve", "converge", "assert-empty"):
            raise ConfigError(f"{where}.mode must be 'preserve' or 'converge' for comparison, "
                              "or 'assert-empty' for a violation query")
        if mode == "assert-empty" and ("key" in table or "min_rows" in table):
            raise ConfigError(f"{where}: assert-empty does not take key or min_rows; "
                              "return one row per violation")
        key = tuple(
            _name(column, f"{where}.key entry")
            for column in _items(table.get("key", []), f"{where}.key", 64, minimum=0)
        )
        if len(set(key)) != len(key):
            raise ConfigError(f"{where}.key contains a duplicate column name")
        min_rows = _int(table.get("min_rows", 0 if mode == "assert-empty" else 1),
                        f"{where}.min_rows", low=0)
        if "origins" in table:
            origins = tuple(
                _int(version, f"{where}.origins entry")
                for version in _items(table["origins"], f"{where}.origins", MAX_FIXTURES)
            )
            if len(set(origins)) != len(origins):
                raise ConfigError(f"{where}.origins contains a duplicate version")
            unknown = sorted(set(origins) - set(versions))
            if unknown:
                raise ConfigError(f"{where}.origins has no fixture at {unknown[0]}")
        else:
            origins = versions
        raw_queries = table["queries"]
        if not isinstance(raw_queries, dict):
            raise ConfigError(f"{where}.queries must be a table of version keys and SQL strings")
        queries = {}
        for version, sql in raw_queries.items():
            if re.fullmatch(r"[1-9][0-9]{0,9}", version) is None:
                raise ConfigError(f"{where}.queries: invalid version key {version!r}")
            query_version = _int(int(version), f"{where}.queries version")
            queries[query_version] = _text(sql, f"{where}.queries.{version}")
        expected = {target, *origins} if mode == "preserve" else {target}
        missing = sorted(expected - queries.keys())
        if missing:
            raise ConfigError(
                f"{where}: missing queries at versions {', '.join(map(str, missing))}"
            )
        extra = sorted(queries.keys() - expected)
        if mode == "converge" and extra:
            raise ConfigError(
                f"{where}: unexpected queries at versions {', '.join(map(str, extra))}"
            )
        result.append(Contract(name, mode, key, min_rows, origins, queries))
    return tuple(result)


def _toml_file(path: str | Path) -> tuple[Path, dict]:
    """Read one bounded TOML document for the local manifest and case formats."""
    try:
        manifest_path = Path(path).resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise ConfigError("could not resolve manifest path") from exc
    data = _read(manifest_path, manifest_path.name, MAX_MANIFEST_BYTES)
    try:
        raw = tomllib.loads(data.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError) as exc:
        if isinstance(exc, UnicodeError):
            raise ConfigError(f"{manifest_path.name}: manifest must be UTF-8") from exc
        if isinstance(exc, RecursionError):
            raise ConfigError(f"{manifest_path.name}: TOML nesting is too deep") from exc
        raise ConfigError(f"{manifest_path.name}: invalid TOML: {exc}") from exc
    return manifest_path, raw


def load_manifest(path: str | Path) -> Manifest:
    """Load a manifest and resolve SQL files against its on-disk directory."""
    manifest_path, raw = _toml_file(path)
    if "layout" in raw:
        required = ("format", "project", "fixture", "contract")
        table = _table(raw, "manifest", required, ("migration", "layout"))
    else:
        table = _table(raw, "manifest", ("format", "project", "fixture", "migration", "contract"))
    _int(table["format"], "format", low=1, high=1)
    project = _table(table["project"], "project", ("name", "target"))
    name = _name(project["name"], "project.name")
    target = _int(project["target"], "project.target", low=2)
    scripts = _Scripts(manifest_path.parent)
    layout = None
    if "layout" in table:
        migrations = _migrations(table.get("migration", []), scripts, target, minimum=0)
        layout, imported = _layout(table["layout"], scripts, target, migrations)
        migrations = (*migrations, *imported)
    else:
        migrations = _migrations(table["migration"], scripts, target)
    fixtures = _fixtures(table["fixture"], scripts, target)
    versions = tuple(sorted({fixture.version for fixture in fixtures}))
    contracts = _contracts(table["contract"], versions, target)
    return Manifest(name, target, fixtures, migrations, contracts, layout)
