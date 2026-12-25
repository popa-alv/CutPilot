@echo off
setlocal
cd /d "%~dp0"
if exist "app\dist\CutPilot.exe" (
    start "" "app\dist\CutPilot.exe" %*
) else (
    python -B "engine\launch_studio.py" %*
)
