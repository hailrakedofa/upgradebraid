"""Build a deterministic, dependency-free Python zip application from this checkout."""
from __future__ import annotations

import argparse
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
STAMP = (1980, 1, 1, 0, 0, 0)


def write_zip(path: Path, files: dict[str, bytes]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".partial", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        with ZipFile(tmp_path, "w") as archive:
            for key in sorted(files):
                info = ZipInfo(key, date_time=STAMP)
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, files[key], compress_type=ZIP_DEFLATED, compresslevel=9)
        tmp_path.replace(path)
    finally:
        tmp_path.unlink(missing_ok=True)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, default=ROOT / "dist" / "upgradebraid.pyz")
    args = p.parse_args()
    files = {p.relative_to(ROOT / "src").as_posix(): p.read_bytes()
             for p in (ROOT / "src" / "upgradebraid").glob("*.py")}
    files["__main__.py"] = b"from upgradebraid.cli import main\nraise SystemExit(main())\n"
    files["LICENSE"] = (ROOT / "LICENSE").read_bytes()
    write_zip(args.output, files)
    print(f"Built {args.output}")


if __name__ == "__main__":
    main()
