@echo off
rem Start ORION quietly (no console). The log is data\orion.log. If it is already running, this just shows the HUD.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo ORION is not installed yet. Run setup.bat first.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m orion
