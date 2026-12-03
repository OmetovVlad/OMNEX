@echo off
cd /d "%~dp0"
if not exist .venv (
    py -3.13 -m venv .venv
    .venv\Scripts\python.exe -m pip install -r requirements.txt
)
.venv\Scripts\python.exe -m app --configured-quick-tunnel
