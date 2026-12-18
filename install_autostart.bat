@echo off
rem Optional: start ORION when you sign in to Windows (adds a shortcut to your Startup folder).
cd /d "%~dp0"
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup')+'\ORION.lnk'); $s.TargetPath='%~dp0start_orion.bat'; $s.WorkingDirectory='%~dp0'; $s.WindowStyle=7; $s.Description='ORION assistant'; $s.Save()"
echo ORION will start when you sign in. Run uninstall_autostart.bat to undo.
pause
