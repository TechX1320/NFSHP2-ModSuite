#!/usr/bin/env python3
"""Create deterministic source/repository/Windows release ZIPs and checksums."""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import tempfile
import zipfile
from pathlib import Path

from app_metadata import APP_VERSION, PACKAGE_BASENAME

EXCLUDED_DIRS = {
    ".git", ".github-cache", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".venv", ".venv-build", "build", "dist", "release", "workspace", "workspaces",
    "__pycache__",
}
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".iso", ".log"}
EXCLUDED_NAMES = {"settings.json", "Thumbs.db", ".DS_Store"}


def should_include(path: Path, root: Path) -> bool:
    rel = path.relative_to(root)
    if any(part in EXCLUDED_DIRS for part in rel.parts):
        return False
    if path.name in EXCLUDED_NAMES or path.suffix.lower() in EXCLUDED_SUFFIXES:
        return False
    return path.is_file()


def write_zip(source: Path, output: Path, prefix: str | None = None) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(source.rglob("*"), key=lambda item: item.as_posix().lower()):
            if not should_include(path, source):
                continue
            rel = path.relative_to(source)
            arcname = Path(prefix) / rel if prefix else rel
            info = zipfile.ZipInfo(arcname.as_posix(), date_time=(2026, 7, 13, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o644 & 0xFFFF) << 16
            archive.writestr(info, path.read_bytes())


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def package_windows_dist(dist: Path, release_dir: Path) -> Path:
    if not (dist / f"{PACKAGE_BASENAME}.exe").is_file():
        raise FileNotFoundError(f"Expected packaged executable was not found in {dist}")
    out = release_dir / f"{PACKAGE_BASENAME}-v{APP_VERSION}-windows-portable.zip"
    write_zip(dist, out, prefix=f"{PACKAGE_BASENAME}-v{APP_VERSION}")
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--windows-dist", type=Path)
    args = parser.parse_args()

    root = Path(__file__).resolve().parent.parent
    release_dir = root / "release"
    release_dir.mkdir(exist_ok=True)

    outputs = []
    source_zip = release_dir / f"{PACKAGE_BASENAME}-v{APP_VERSION}-source.zip"
    write_zip(root, source_zip, prefix=f"{PACKAGE_BASENAME}-v{APP_VERSION}")
    outputs.append(source_zip)

    github_zip = release_dir / f"{PACKAGE_BASENAME}-v{APP_VERSION}-github-ready.zip"
    write_zip(root, github_zip, prefix=f"{PACKAGE_BASENAME}")
    outputs.append(github_zip)

    if args.windows_dist:
        outputs.append(package_windows_dist(args.windows_dist.resolve(), release_dir))

    sums = release_dir / "SHA256SUMS.txt"
    sums.write_text("".join(f"{sha256(path)}  {path.name}\n" for path in outputs), encoding="utf-8")
    print("\n".join(str(path) for path in [*outputs, sums]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
