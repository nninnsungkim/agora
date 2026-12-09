@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-iphone-family-test.ps1" -Port 8778 -ServerOnly -RecordingTest -SpeechProvider compare -OpenRecording -AllowPaidApi
if errorlevel 1 pause
