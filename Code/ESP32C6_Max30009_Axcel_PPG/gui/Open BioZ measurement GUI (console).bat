@echo off
rem Opens the BioZ measurement GUI with a Command Prompt window that stays open,
rem so any error message stays on screen.
cd /d "%~dp0"
set "PY="
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
if not defined PY if exist "%~dp0..\.venv\Scripts\python.exe" set "PY=%~dp0..\.venv\Scripts\python.exe"
if not defined PY (where python >nul 2>nul && set "PY=python")
if not defined PY (where py >nul 2>nul && set "PY=py")
if not defined PY (
    echo Python was not found. Install Python 3, then run:  pip install -r requirements.txt
    pause
    exit /b 1
)
rem First run after an update: install anything missing (e.g. matplotlib for the formula windows)
"%PY%" -c "import PyQt5, pyqtgraph, numpy, scipy, pandas, pywt, bleak, matplotlib" >nul 2>nul
if errorlevel 1 (
    echo Installing missing Python packages from requirements.txt ...
    "%PY%" -m pip install -r "%~dp0requirements.txt"
)
"%PY%" run_gui.py %*
echo.
echo BioZ measurement GUI closed (exit code %ERRORLEVEL%).
pause
