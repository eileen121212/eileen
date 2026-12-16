@echo off
cd /d "%~dp0"
echo [1/2] Installing Python packages...
py -3 -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
  echo.
  echo FAILED. Check that Python 3.10+ is installed.
  pause
  exit /b 1
)
echo.
echo [2/2] Checking Node.js...
where node >nul 2>nul
if errorlevel 1 (
  echo Node.js NOT FOUND. Install the LTS version from https://nodejs.org
) else (
  node --version
)
echo.
echo Done. Now double-click the run file.
pause
