@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
call ".\install.bat" --auto
if not "%errorlevel%"=="0" goto failed
".runtime\python.exe" fetch.py "%~1"
if not "%errorlevel%"=="0" goto failed
exit /b 0
:failed
exit /b 1
