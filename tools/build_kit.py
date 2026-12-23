"""Assemble a deterministic source-and-portable-CLI archive. No network or publishing."""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import tomllib
from zipfile import ZipFile

from build_portable import ROOT, write_zip


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--wheel", type=Path, help="also include a wheel built from this exact checkout")
    p.add_argument("--output", type=Path)
    options = p.parse_args()
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    version = project["version"]
    base = f"upgradebraid-{version}/"
    sources = {".gitignore", ".github/workflows/test.yml", "pyproject.toml", "MANIFEST.in",
               "README.md", "CHANGELOG.md", "CONTRIBUTING.md", "ROADMAP.md", "LICENSE"}
    types = {"src/upgradebraid": {".py"}, "tests": {".py"}, "tools": {".py"},
             "examples": {".sql", ".sqm", ".sq", ".toml", ".md"}, "docs": {".md", ".json"}}
    for directory, extensions in types.items():
        for file in (ROOT / directory).rglob("*"):
            if file.suffix in extensions and file.is_file() and not file.is_symlink():
                sources.add(file.relative_to(ROOT).as_posix())
    files = {base + name: (ROOT / name).read_bytes() for name in sources}
    if options.wheel:
        expected = f"upgradebraid-{version}-py3-none-any.whl"
        if options.wheel.name != expected:
            p.error(f"expected {expected}")
        # Check packaged module bytes so a stale local wheel cannot be mislabeled.
        with ZipFile(options.wheel) as archive:
            wheel_modules = {n: archive.read(n) for n in archive.namelist() if n.endswith(".py")}
        src_modules = {n.removeprefix("src/"): (ROOT / n).read_bytes() for n in sources
                       if n.startswith("src/upgradebraid/") and n.endswith(".py")}
        if wheel_modules != src_modules:
            p.error("wheel modules differ from this checkout; rebuild the wheel")
        files[base + "dist/" + expected] = options.wheel.read_bytes()
    with TemporaryDirectory() as temp:
        pyz = Path(temp) / "upgradebraid.pyz"
        subprocess.run([sys.executable, str(ROOT / "tools/build_portable.py"), "--output", str(pyz)],
                       check=True, stdout=subprocess.DEVNULL)
        files[base + "dist/upgradebraid.pyz"] = pyz.read_bytes()
    target = options.output or ROOT / "dist" / f"UpgradeBraid-{version}-kit.zip"
    write_zip(target, files)
    print(f"Built {target.name}: {len(files)} files, {target.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
