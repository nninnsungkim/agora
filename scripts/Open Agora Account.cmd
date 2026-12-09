@echo off
powershell.exe -NoProfile -File "%~dp0start-account-app.ps1"
if errorlevel 1 pause
