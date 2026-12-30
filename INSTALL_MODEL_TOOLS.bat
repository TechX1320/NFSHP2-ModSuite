@echo off
setlocal
cd /d "%~dp0"
set "RUNPY=python"
where py >nul 2>nul && set "RUNPY=py -3"
echo Installing the optional model and paint tools for Python 3...
%RUNPY% -m pip install "numpy>=1.24" "Pillow>=10"
if errorlevel 1 (
  echo Installation failed. Check the Python installation and network connection.
  pause
  exit /b 1
)
%RUNPY% -c "import sys; sys.path.insert(0, 'scripts'); from mod_archive import seven_zip; sys.exit(0 if seven_zip() else 1)"
if not errorlevel 1 goto ready
echo ZIP imports are ready. Reading RAR and 7z files on Windows also needs 7-Zip.
choice /C YN /N /M "Install 7-Zip using Windows Package Manager? [Y/N] "
if errorlevel 2 goto ready
winget install --id 7zip.7zip --exact --source winget
if errorlevel 1 echo You can also install 7-Zip from https://www.7-zip.org/
:ready
echo Model tools installed. Restart Mod Suite with TEST_DIRECT_ISO.bat.
pause
