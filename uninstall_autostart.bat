@echo off
powershell -NoProfile -Command "Remove-Item ([Environment]::GetFolderPath('Startup')+'\ORION.lnk') -ErrorAction SilentlyContinue"
echo ORION no longer starts with Windows.
pause
