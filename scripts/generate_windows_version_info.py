#!/usr/bin/env python3
"""Generate PyInstaller Windows version metadata from app_metadata."""

from __future__ import annotations

import re
from pathlib import Path

from app_metadata import APP_TITLE, APP_VERSION


def numeric_version(version: str) -> tuple[int, int, int, int]:
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:-beta\.(\d+))?", version)
    if not match:
        raise ValueError(f"Unsupported release version: {version}")
    major, minor, patch, beta = match.groups()
    return int(major), int(minor), int(patch), int(beta or 0)


def render() -> str:
    numbers = numeric_version(APP_VERSION)
    dotted = ", ".join(str(value) for value in numbers)
    return f'''# UTF-8\nVSVersionInfo(\n  ffi=FixedFileInfo(\n    filevers=({dotted}),\n    prodvers=({dotted}),\n    mask=0x3f,\n    flags=0x0,\n    OS=0x40004,\n    fileType=0x1,\n    subtype=0x0,\n    date=(0, 0)\n  ),\n  kids=[\n    StringFileInfo([\n      StringTable(\n        u'040904B0',\n        [StringStruct(u'CompanyName', u'TechX1320'),\n         StringStruct(u'FileDescription', u'{APP_TITLE}'),\n         StringStruct(u'FileVersion', u'{APP_VERSION}'),\n         StringStruct(u'InternalName', u'NFSHP2-Mod-Suite'),\n         StringStruct(u'LegalCopyright', u'Copyright 2026 Dave Myers (TechX1320)'),\n         StringStruct(u'OriginalFilename', u'NFSHP2-Mod-Suite.exe'),\n         StringStruct(u'ProductName', u'{APP_TITLE}'),\n         StringStruct(u'ProductVersion', u'{APP_VERSION}')])\n    ]),\n    VarFileInfo([VarStruct(u'Translation', [1033, 1200])])\n  ]\n)\n'''


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    out = root / "build" / "generated_version_info.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(), encoding="utf-8", newline="\n")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
