@echo off
setlocal
cd /d "%~dp0"

set "APP_PY=%~dp0app.py"
if not defined SHOPNOTE_VENV if exist "%~dp0.venv-path" set /p "SHOPNOTE_VENV="<"%~dp0.venv-path"
if not defined SHOPNOTE_VENV set "SHOPNOTE_VENV=%~dp0.venv"
set "APP_PYW=%SHOPNOTE_VENV%\Scripts\pythonw.exe"
if not exist "%APP_PYW%" set "APP_PYW=%~dp0.venv\Scripts\pythonw.exe"
if not defined SHOPNOTE_LAUNCH set "SHOPNOTE_LAUNCH=bat"

if not exist "%APP_PYW%" (
    echo.
    echo [ShopNote] Runtime not found.
    echo Please run setup.bat once to install dependencies.
    echo.
    pause
    exit /b 1
)

if not exist "%APP_PY%" (
    echo.
    echo [ShopNote] app.py not found next to this launcher.
    echo.
    pause
    exit /b 1
)

start "" "%APP_PYW%" "%APP_PY%"
exit /b 0
