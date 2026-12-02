@echo off
chcp 65001 >nul
echo === Dang tat cac cua so MeetFlow (Ngrok, Frontend, Backend, Worker) ===
taskkill /FI "WINDOWTITLE eq MeetFlow - *" /T /F >nul 2>&1
taskkill /IM ngrok.exe /F >nul 2>&1
echo Da tat xong! (Docker PostgreSQL va Redis van giu nguyen du lieu).
pause
