@echo off
rem Double-click to try OpenSky on Windows: sets it up in this folder the first
rem time, then opens the Control Center with the scripted demo model. It needs
rem no key, and nothing is clicked or typed. Delete the .venv folder to undo.
setlocal
cd /d "%~dp0"
title OpenSky demo
if exist ".venv\Scripts\opensky.exe" goto run
echo Setting up OpenSky. This takes a few minutes the first time...
set "PY=py -3.12"
%PY% --version >nul 2>&1 || set "PY=py -3"
%PY% -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 (
  echo.
  echo OpenSky needs Python 3.11 or newer. Install it from https://www.python.org/downloads/
  echo then double-click this file again.
  pause
  exit /b 1
)
%PY% -m venv .venv || goto failed
".venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -e . || goto failed

:run
echo Opening the Control Center in your browser. Close this window to stop OpenSky.
".venv\Scripts\opensky.exe" start --provider fake:demo --decider local
pause
exit /b

:failed
echo.
echo Setup did not finish. Copy the lines above to get help.
pause
exit /b 1
