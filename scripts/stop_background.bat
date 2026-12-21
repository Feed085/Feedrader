@echo off
echo [FeedRader] Arka planda calisan sunucu durduruluyor...
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*uvicorn*backend.main:app*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
echo [TAMAM] FeedRader arka plan sureci durduruldu.
pause
