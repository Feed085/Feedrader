@echo off
cd /d "%~dp0\.."

if not exist "venv\Scripts\python.exe" exit /b 1
if not exist "data" mkdir "data"
if not exist "data\screenshots" mkdir "data\screenshots"

"venv\Scripts\python.exe" -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 >> "data\server.log" 2>&1
