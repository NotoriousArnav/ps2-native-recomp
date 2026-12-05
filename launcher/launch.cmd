@echo off
rem Start the launcher with Python 3. Close this window to stop it.
setlocal
set "APP=%~dp0app.py"
py -3 "%APP%" %* 2>nul
if not errorlevel 1 goto :eof
python "%APP%" %* 2>nul
if not errorlevel 1 goto :eof
echo Python 3 was not found. Install it from https://www.python.org/downloads/ and run this again.
pause
