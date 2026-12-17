@echo off
cd /d "%~dp0"
where python >nul 2>nul && (set PY=python) || (set PY=py)
set NEED=1
if exist .deps_ok fc /b requirements.txt .deps_ok >nul 2>nul && set NEED=0
if "%NEED%"=="1" (
  echo Installing required packages...
  %PY% -m pip install -r requirements.txt --disable-pip-version-check
  if errorlevel 1 ( echo Installation failed. See the README section on blocked packages. & pause & exit /b 1 )
  copy /y requirements.txt .deps_ok >nul
)
%PY% run.py
pause
