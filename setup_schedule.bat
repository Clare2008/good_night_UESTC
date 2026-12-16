@echo off
setlocal EnableExtensions
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_schedule.ps1"
set "RC=%ERRORLEVEL%"
if "%NO_PAUSE%"=="1" exit /b %RC%
echo.
pause
exit /b %RC%
