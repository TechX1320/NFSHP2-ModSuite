# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import sys

PROJECT_ROOT = Path(SPECPATH).resolve().parent
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))
from app_metadata import PACKAGE_BASENAME

hiddenimports = ["py7zr"]
datas = [
    (str(PROJECT_ROOT / "docs" / "user-guide"), "docs/user-guide"),
    (str(PROJECT_ROOT / "docs" / "developer" / "CREDITS.md"), "docs/developer"),
    (str(PROJECT_ROOT / "README.md"), "."),
    (str(PROJECT_ROOT / "LICENSE"), "."),
    (str(PROJECT_ROOT / "THIRD_PARTY_NOTICES.md"), "."),
    (str(PROJECT_ROOT / "KNOWN_ISSUES.md"), "."),
    (str(PROJECT_ROOT / "tools" / "README.md"), "tools"),
]

if (SCRIPTS_DIR / "data").is_dir():
    datas.append((str(SCRIPTS_DIR / "data"), "scripts/data"))

a = Analysis(
    [str(PROJECT_ROOT / "main.py")],
    pathex=[str(PROJECT_ROOT), str(SCRIPTS_DIR)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=PACKAGE_BASENAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    version=str(PROJECT_ROOT / "build" / "generated_version_info.txt"),
    icon=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name=PACKAGE_BASENAME,
)
