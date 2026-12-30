@echo off
setlocal
cd /d "%~dp0"
set "NFSHP2_MOD_SUITE_HOME=%LOCALAPPDATA%\NFSHP2-Mod-Suite-Direct-Test"
set "RUNPY=python"
where py >nul 2>nul && set "RUNPY=py -3"
%RUNPY% -c "import sys, tkinter; sys.exit(0 if sys.version_info >= (3,11) else 1)"
if errorlevel 1 (
    echo Install Python 3.11 or newer with Tcl/Tk from python.org, then run this file again.
    pause
    exit /b 1
)
echo Direct ISO beta - separate settings and caches in "%NFSHP2_MOD_SUITE_HOME%"
if "%~1"=="" (
    %RUNPY% main.py
) else (
    %RUNPY% main.py --iso "%~1"
)
if errorlevel 1 pause
endlocal
