@echo off
cd /d "%~dp0"
where python >nul 2>nul && (set PY=python) || (set PY=py)
if not exist .deps_ok (
  echo First run: installing required packages...
  %PY% -m pip install -r requirements.txt --disable-pip-version-check
  if errorlevel 1 ( echo Installation failed. See the README section on blocked packages. & pause & exit /b 1 )
  echo ok> .deps_ok
)
%PY% run.py
pause
