@echo off
rem Установка OMNEX на Windows: двойной щелчок по этому файлу.
rem <nul: chcp вычитывает stdin, а с ним — ответы, если их подают из файла.
chcp 65001 >nul <nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
echo.
pause
