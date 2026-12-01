@echo off
rem Same as "Open NeckBioZ GUI.bat" but keeps a Command Prompt open so any
rem error message stays on screen.
cd /d "%~dp0"
set "PY="
if exist "%~dp0..\..\..\.venv\Scripts\python.exe" set "PY=%~dp0..\..\..\.venv\Scripts\python.exe"
if not defined PY if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
if not defined PY (where python >nul 2>nul && set "PY=python")
if not defined PY (where py >nul 2>nul && set "PY=py")
if not defined PY (
    echo Python was not found. Install Python 3 and run:  pip install -r requirements.txt
    pause
    exit /b 1
)
"%PY%" run_gui.py %*
echo.
echo GUI closed (exit code %ERRORLEVEL%).
pause
