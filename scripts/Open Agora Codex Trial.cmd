@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-family-voice.ps1" -DesktopTrial
if errorlevel 1 pause
