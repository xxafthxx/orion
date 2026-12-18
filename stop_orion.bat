@echo off
rem Stop the ORION service (whatever is listening on its port) .
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /r /c:"127.0.0.1:8790 .*LISTENING"') do (
  echo Stopping ORION, process %%p
  taskkill /f /pid %%p >nul 2>&1
)
