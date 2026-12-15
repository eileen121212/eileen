@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [1/2] Python 패키지 설치 중...
py -3 -m pip install --upgrade pip
py -3 -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo 설치에 실패했습니다. Python 3.10 이상이 설치되어 있는지 확인하세요.
  pause
  exit /b 1
)
echo [2/2] Node.js 확인...
where node >nul 2>nul
if errorlevel 1 (
  echo Node.js 가 없습니다. https://nodejs.org 에서 LTS 버전을 설치하세요.
) else (
  node --version
)
echo.
echo 설치가 끝났습니다. 이제 실행.bat 을 더블클릭하세요.
pause
