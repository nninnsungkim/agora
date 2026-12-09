@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-iphone-family-test.ps1" -Port 8790 -ServerOnly -CompanionPilot -AllowPaidApi -SpeechProvider soniox
if errorlevel 1 pause
