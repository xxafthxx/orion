@echo off
rem One-time sign-in so ORION can hand tasks to Claude Code.
rem In the window that opens, type  /login  and finish in the browser. Then type  /exit .
cd /d "%~dp0"
set "CLI="
for /f "delims=" %%p in ('where claude 2^>nul') do if not defined CLI set "CLI=%%p"
if not defined CLI for /f "delims=" %%p in ('dir /b /s /o:d "%LOCALAPPDATA%\Claude-Data\claude.exe" 2^>nul ^| findstr /i "\\claude-code\\"') do set "CLI=%%p"
if not defined CLI (
  echo Claude Code was not found. Install it with:  npm install -g @anthropic-ai/claude-code
  pause
  exit /b 1
)
echo Using %CLI%
echo Type /login , finish the sign-in in your browser, then type /exit
"%CLI%"
pause
