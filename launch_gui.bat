@echo off
setlocal

cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo [ERROR] Missing virtual environment: .venv\Scripts\python.exe
  echo Please create venv and install dependencies first.
  pause
  exit /b 1
)

start "" ".venv\Scripts\python.exe" "gui.py"

endlocal
