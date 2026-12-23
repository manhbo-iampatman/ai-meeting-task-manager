@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Dang tat cac cua so MeetFlow (Ngrok, Frontend, Backend, Worker) ===
taskkill /FI "WINDOWTITLE eq MeetFlow - *" /T /F >nul 2>&1
taskkill /IM ngrok.exe /F >nul 2>&1

echo === Dang dung PostgreSQL, Redis va LiveKit (du lieu van con nguyen) ===
docker compose --profile lan stop
rem Dung container thoi thi Docker van giu RAM, phai thoat han Docker Desktop moi tra lai cho may
if errorlevel 1 (
  echo Docker dang tat san nen khong can dung them gi.
) else (
  echo.
  choice /C CK /N /T 15 /D C /M "Tat luon Docker Desktop de tra lai khoang 2,5 GB RAM? Bam C = co, K = khong (15 giay khong bam thi tu tat): "
  if not errorlevel 2 docker desktop stop
)

echo.
echo Da tat xong!
pause
