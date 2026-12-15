@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -m sentiscope --open
) else (
  py -3.11 -m sentiscope --open
)
if errorlevel 1 pause
