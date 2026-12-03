@echo off
chcp 65001 >nul
cd /d "%~dp0backend"
set PYTHONUTF8=1
.venv\Scripts\python.exe scripts\login_browser.py
pause
