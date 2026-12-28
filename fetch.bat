@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if exist ".runtime\python.exe" (
  ".runtime\python.exe" fetch.py "%~1"
) else if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" fetch.py "%~1"
) else (
  py -3 fetch.py "%~1"
)
