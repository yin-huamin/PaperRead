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

%PY% -c "import requests, fitz, PIL" >nul 2>nul
if errorlevel 1 (
  echo Installing Python dependencies ^(requests, PyMuPDF, Pillow^)...
  %PY% -m pip install -r requirements.txt
  if errorlevel 1 (
    echo Dependency installation failed. Check your network and try again.
    pause
    exit /b 1
  )
)

if not exist ".env" (
  copy /y ".env.example" ".env" >nul
  echo Created .env from .env.example. Fill in your own DEEPSEEK_API_KEY before first use.
  echo Create a key at https://platform.deepseek.com/api_keys
  echo.
  echo Example:  DEEPSEEK_API_KEY=sk-...
  echo.
  echo Open .env in Notepad or any editor and save it after filling in the key.
)

echo Creating the desktop shortcut...
%PY% "tools\install_shortcut.py"
if errorlevel 1 (
  echo.
  echo Could not create the desktop shortcut. You can still start with start.bat.
  pause
  exit /b 1
)

echo.
echo Setup complete. Fill in .env with your API key if you have not done so.
echo Then double-click PaperRead on the Desktop to start.
if /i not "%~1"=="/quiet" pause
endlocal
