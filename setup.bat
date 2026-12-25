@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title ShopNote - Setup

set "VENV_DIR=%~dp0.venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"
set "REQ=%~dp0requirements.txt"

echo ============================================
echo   ShopNote - Install dependencies
echo ============================================
echo.

if exist "%VENV_PY%" goto install

echo [1/3] Creating virtual environment .venv ...
where py >nul 2>nul
if errorlevel 1 goto use_python
py -3.12 -m venv "%VENV_DIR%" >nul 2>nul
if not exist "%VENV_PY%" py -3 -m venv "%VENV_DIR%"
goto check_venv

:use_python
python -m venv "%VENV_DIR%"

:check_venv
if not exist "%VENV_PY%" (
    echo [ERROR] Failed to create .venv.
    echo Install 64-bit Python 3.12 and tick "Add python.exe to PATH",
    echo then run setup.bat again.
    pause
    exit /b 1
)
goto install

:install
echo [2/3] Installing dependencies. About 115 MB without cache. Size varies by version.
"%VENV_PY%" -m pip install --disable-pip-version-check -r "%REQ%"
if errorlevel 1 goto fail

echo [3/3] Checking imports ...
"%VENV_PY%" -c "import rapidocr, onnxruntime, mss, PIL, numpy; print('deps ok')"
if errorlevel 1 goto fail

echo.
echo Setup complete. Double-click run.bat to start ShopNote.
pause
exit /b 0

:fail
echo.
echo [ERROR] Dependency installation failed. Check your network and run setup.bat again.
echo If downloads are slow, try the mirror:
echo   "%VENV_PY%" -m pip install -r "%REQ%" -i https://pypi.tuna.tsinghua.edu.cn/simple
pause
exit /b 1
