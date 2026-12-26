@echo off
setlocal
cd /d "%~dp0.."
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo Run setup.bat first.
    exit /b 1
)
"%PY%" -X utf8 tools\single_release.py || exit /b 1
"%PY%" -X utf8 tools\check_single.py || exit /b 1
echo Verified release files in backups.
