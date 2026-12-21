@echo off
cd /d "%~dp0\.."
set "APP_DIR=%CD%"
set "TASK_NAME=FeedRaderAutoStart"

echo [FeedRader] Windows Gorev Zamanlayicisina otomatik baslatma ekleniyor...
echo Klasor: "%APP_DIR%"

schtasks /Create /F /SC ONLOGON /TN "%TASK_NAME%" /TR "\"%APP_DIR%\run.bat\"" /RL LIMITED
if errorlevel 1 (
    echo [HATA] Gorev olusturulamadi. Yonetici olarak calistirmayi deneyin.
    pause
    exit /b 1
)

echo [BASARILI] FeedRader artik Windows oturum acilisinda otomatik baslatilacak.
echo Kaldirmak icin: schtasks /Delete /TN "%TASK_NAME%" /F
pause
