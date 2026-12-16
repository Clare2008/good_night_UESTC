@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "ROOT=%~dp0"
set "PY="
if defined CHECK_PYTHON set "PY=%CHECK_PYTHON%"
if not defined PY if exist "%ROOT%runtime\python\python.exe" set "PY=%ROOT%runtime\python\python.exe"
if not defined PY goto :no_runtime

echo [check] Running one auto check-in...
"%PY%" "%ROOT%bridge\bridge.py" run --mode api %*
set "RC=%ERRORLEVEL%"
if "%NO_PAUSE%"=="1" exit /b %RC%
echo.
pause
exit /b %RC%

:no_runtime
echo [check] Bundled runtime\python\python.exe not found.
echo [check] Extract the whole zip to a folder first, then run check.bat again.
goto :fail

:fail
if not "%NO_PAUSE%"=="1" pause
exit /b 1
