@echo off
rem Builds FrameTrigger.exe on your PC. Needs Python 3.12+ from python.org
rem (tick "Add python.exe to PATH" when installing it).
rem Everything is installed into a private folder (.venv) next to this file,
rem so your other Python projects are never changed.
cd /d "%~dp0"
if not exist "requirements-dev.txt" (
    echo This file must be inside the FrameTrigger project folder, next to run_frametrigger.py.
    echo Tip: you don't need to build at all - download FrameTrigger.exe from
    echo https://github.com/yaman7rs/frametrigger/releases/latest
    pause
    exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
    echo Creating a private Python environment in .venv ...
    python -m venv .venv || goto :fail
)
set "PY=.venv\Scripts\python.exe"
"%PY%" -m pip install --upgrade pip
"%PY%" -m pip install -r requirements-dev.txt || goto :fail
"%PY%" -m pytest -q || goto :fail
"%PY%" -m PyInstaller --noconfirm FrameTrigger.spec || goto :fail
echo.
echo Done! Your app is in the "dist" folder: dist\FrameTrigger.exe
pause
exit /b 0
:fail
echo.
echo Build failed - send the text above to Claude.
pause
exit /b 1
