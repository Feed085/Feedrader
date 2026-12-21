@echo off
cd /d "%~dp0\.."
set "APP_DIR=%CD%"
set "STARTUP_DIR=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "SHORTCUT=%STARTUP_DIR%\FeedRader.lnk"

echo [FeedRader] Windows baslangic klasorune sessiz otomatik baslatma ekleniyor...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%SHORTCUT%'); $s.TargetPath='wscript.exe'; $s.Arguments='\"%APP_DIR%\scripts\start_background.vbs\"'; $s.WorkingDirectory='%APP_DIR%'; $s.Save()"
if errorlevel 1 (
    echo [HATA] Baslangic kisayolu olusturulamadi.
    pause
    exit /b 1
)

echo [BASARILI] FeedRader artik Windows acilir acilmaz siyah pencere olmadan arka planda calisacak.
echo Tarayicidan acmak icin: http://127.0.0.1:8000
echo Kaldirmak icin su dosyayi silin:
echo   "%SHORTCUT%"
pause
