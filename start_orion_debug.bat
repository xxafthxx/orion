@echo off
rem Start ORION with a console so errors are visible. Close the console (or Ctrl+C) to stop it.
cd /d "%~dp0"
title ORION service
".venv\Scripts\python.exe" -m orion
pause
