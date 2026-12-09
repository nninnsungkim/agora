@echo off
"%~dp0runtime\python.exe" -I -B "%~dp0install.py" %*
if not "%~1"=="" exit /b %errorlevel%
if errorlevel 1 (
    echo Could not install the Agora rehearsal.
) else (
    echo Open Agora Rehearsal from the Start menu.
)
pause
