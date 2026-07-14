@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "PYTHON=py -3.11"
where py >nul 2>&1 || set "PYTHON=python"
if not exist ".venv-build\Scripts\python.exe" (
  %PYTHON% -m venv .venv-build || exit /b 1
)

.venv-build\Scripts\python.exe -m pip install --upgrade pip || exit /b 1
.venv-build\Scripts\python.exe -m pip install -r requirements-dev.txt || exit /b 1
.venv-build\Scripts\python.exe -m pytest -q || exit /b 1
.venv-build\Scripts\python.exe scripts\generate_windows_version_info.py || exit /b 1
.venv-build\Scripts\pyinstaller.exe --clean --noconfirm packaging\NFSHP2-Mod-Suite.spec || exit /b 1
.venv-build\Scripts\python.exe scripts\smoke_packaged_app.py --dist "dist\NFSHP2-Mod-Suite" || exit /b 1
.venv-build\Scripts\python.exe scripts\package_release.py --windows-dist "dist\NFSHP2-Mod-Suite" || exit /b 1

echo.
echo Build complete. See release\ for ZIP files and SHA256SUMS.txt.
endlocal
