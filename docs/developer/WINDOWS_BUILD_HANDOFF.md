# Native Windows Build Handoff

A Windows portable executable cannot be generated faithfully from the Linux cleanup environment. Run the build on a clean 64-bit Windows 10/11 host.

## Exact command

From the repository root:

```bat
build_windows.bat
```

The script creates `.venv-build`, installs the pinned development/release dependencies, runs the full tests, generates Windows version metadata, builds the one-folder PyInstaller application, and creates release ZIPs plus SHA-256 checksums.

Equivalent manual commands:

```bat
py -3.11 -m venv .venv-build
.venv-build\Scripts\python.exe -m pip install --upgrade pip
.venv-build\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv-build\Scripts\python.exe -m pytest -q
.venv-build\Scripts\python.exe scripts\generate_windows_version_info.py
.venv-build\Scripts\pyinstaller.exe --clean --noconfirm packaging\NFSHP2-Mod-Suite.spec
.venv-build\Scripts\python.exe scripts\smoke_packaged_app.py --dist dist\NFSHP2-Mod-Suite
.venv-build\Scripts\python.exe scripts\package_release.py --windows-dist dist\NFSHP2-Mod-Suite
```

## Required post-build checks

1. Copy `dist\NFSHP2-Mod-Suite` to a directory outside the repository.
2. Launch `NFSHP2-Mod-Suite.exe` on a machine without Python on `PATH`.
3. Confirm the title and About dialog show `v0.13.0-beta.1`.
4. Confirm Help → Mod Suite Guide opens.
5. Open and close the Game Patches dialog.
6. Save a tool path, restart, and confirm persistence under `%LOCALAPPDATA%\NFSHP2-Mod-Suite`.
7. Confirm a session log is created under the per-user log directory.
8. Confirm failed camera experiments are absent from public patch selection.
9. Confirm the executable closes cleanly.
10. Scan the portable ZIP for game files, local paths, secrets, logs, workspaces, and caches.

Do not publish the Windows artifact until these checks and a representative clean-ISO/PCSX2 workflow pass.
