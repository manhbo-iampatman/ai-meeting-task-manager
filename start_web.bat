@echo off
chcp 65001 >nul
echo === Dang khoi dong MeetFlow che do Internet (Ngrok + LiveKit Cloud) ===
cd /d "%~dp0"

docker compose up -d postgres redis

start "MeetFlow - Backend API" cmd /k "cd /d %~dp0backend && .venv\Scripts\uvicorn app.main:app --reload --port 8000"
start "MeetFlow - Worker AI" cmd /k "cd /d %~dp0backend && .venv\Scripts\python -m app.workers.worker"
start "MeetFlow - Frontend Web" cmd /k "cd /d %~dp0frontend && npm run build && npx vite preview --mode web"
start "MeetFlow - Ngrok Tunnel" cmd /k "for /L %%i in (1,0,2) do @(C:\Users\Asus\AppData\Local\Microsoft\WinGet\Packages\Ngrok.Ngrok_Microsoft.Winget.Source_8wekyb3d8bbwe\ngrok.exe http --url=unflawed-nemesis-idly.ngrok-free.dev 5173 & timeout /t 2 >nul)"

echo.
echo Da bat 4 cua so chay doc lap! Link truy cap: https://unflawed-nemesis-idly.ngrok-free.dev
