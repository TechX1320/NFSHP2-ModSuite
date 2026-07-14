@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 main.py
) else (
  python main.py
)
if not %errorlevel%==0 pause
endlocal
