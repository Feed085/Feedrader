@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

title FeedRader - MT5 Trade Journal and BEM 5K Kokpiti

if exist "venv\Scripts\python.exe" goto :activate_venv

echo [FeedRader] Sanal ortam venv olusturuluyor...
set "PY_EXE="
set "PY_ARGS="

if exist "%LOCALAPPDATA%\Programs\Python\Python314\python.exe" (
    set "PY_EXE=%LOCALAPPDATA%\Programs\Python\Python314\python.exe"
    goto :found_python
)

if exist "%LOCALAPPDATA%\Programs\Python\Launcher\py.exe" (
    set "PY_EXE=%LOCALAPPDATA%\Programs\Python\Launcher\py.exe"
    set "PY_ARGS=-3"
    goto :found_python
)

python --version >nul 2>&1
if not errorlevel 1 (
    set "PY_EXE=python"
    goto :found_python
)

echo [HATA] Python bulunamadi. Lutfen Python 3.11+ yukleyin.
pause
exit /b 1

:found_python
"%PY_EXE%" %PY_ARGS% -m venv venv
if errorlevel 1 goto :venv_error

echo [FeedRader] Bagimliliklar kuruluyor...
call "venv\Scripts\activate.bat"
"venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto :pip_error
goto :start_server

:venv_error
echo [HATA] Sanal ortam olusturulamadi.
pause
exit /b 1

:pip_error
echo [HATA] Paket kurulumu basarisiz oldu.
pause
exit /b 1

:activate_venv
call "venv\Scripts\activate.bat"

:start_server
if not exist "data\screenshots" mkdir "data\screenshots"

echo [FeedRader] Sunucu baslatiliyor: http://127.0.0.1:8000
start "" cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:8000"

"venv\Scripts\python.exe" -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
if errorlevel 1 (
    echo [HATA] Sunucu baslatilamadi.
)
pause
