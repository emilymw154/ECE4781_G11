@echo off
rem Double-click to open the NeckBioZ GUI without a console window.
rem If nothing opens, use "Open NeckBioZ GUI (console).bat" to see the error.
cd /d "%~dp0"
set "PYW="
if exist "%~dp0..\..\..\.venv\Scripts\pythonw.exe" set "PYW=%~dp0..\..\..\.venv\Scripts\pythonw.exe"
if not defined PYW if exist "%~dp0.venv\Scripts\pythonw.exe" set "PYW=%~dp0.venv\Scripts\pythonw.exe"
if not defined PYW (where pythonw >nul 2>nul && set "PYW=pythonw")
if not defined PYW (where pyw >nul 2>nul && set "PYW=pyw")
if not defined PYW (
    echo Python was not found. Install Python 3 and run:  pip install -r requirements.txt
    pause
    exit /b 1
)
start "" "%PYW%" run_gui.py %*
