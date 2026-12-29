@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" tools\air_drum_studio.py --connect %*
) else (
    python tools\air_drum_studio.py --connect %*
)
if errorlevel 1 (
    echo Check Python, Tk and the packages in requirements.txt. See README.md.
    pause
    exit /b 1
)
