@echo off
setlocal
cd /d "%~dp0"

set "PY="
where python >nul 2>nul
if not errorlevel 1 set "PY=python"
if not defined PY (
  where py >nul 2>nul
  if not errorlevel 1 set "PY=py -3"
)
if not defined PY (
  echo Python 3.11 was not found. Install Python from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  pause
  exit /b 1
)

%PY% app.py
if errorlevel 1 (
  echo.
  echo PaperRead exited with an error. Read the messages above.
  pause
)
endlocal
