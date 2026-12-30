@echo off
setlocal
cd /d "%~dp0"
set "RUNPY=python"
where py >nul 2>nul && set "RUNPY=py -3"
echo Installing the optional Underground 1 model tools for Python 3...
%RUNPY% -m pip install "numpy>=1.24" "Pillow>=10"
if errorlevel 1 (
  echo Installation failed. Check the Python installation and network connection.
  pause
  exit /b 1
)
echo Model tools installed. Restart Mod Suite with TEST_DIRECT_ISO.bat.
pause
