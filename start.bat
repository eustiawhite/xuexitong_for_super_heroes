@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if exist ".runtime\python.exe" (
  ".runtime\python.exe" run.py
) else if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" run.py
) else (
  py -3 run.py
)
if errorlevel 1 pause
