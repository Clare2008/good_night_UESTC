@echo off
setlocal EnableExtensions

REM ============================================================
REM  Build script for "keeper" (WindowsProject1)
REM  - Prefers MSBuild (Visual Studio) when available.
REM  - Falls back to MinGW (g++ + windres) on this machine.
REM  Usage:  build.bat [Configuration] [Platform]
REM          e.g. build.bat Release x64   (defaults)
REM ============================================================

set "CONFIG=%~1"
if "%CONFIG%"=="" set "CONFIG=Release"
set "PLATFORM=%~2"
if "%PLATFORM%"=="" set "PLATFORM=x64"

cd /d "%~dp0"

REM ---------- locate MSBuild ----------
set "MSBUILD="
if defined VSINSTALLDIR (
    if exist "%VSINSTALLDIR%\MSBuild\Current\Bin\MSBuild.exe" set "MSBUILD=%VSINSTALLDIR%\MSBuild\Current\Bin\MSBuild.exe"
)
if not defined MSBUILD (
    for %%P in (
        "C:\Program Files\Microsoft Visual Studio\2022\Community\MSBuild\Current\Bin\MSBuild.exe"
        "C:\Program Files\Microsoft Visual Studio\2022\Professional\MSBuild\Current\Bin\MSBuild.exe"
        "C:\Program Files\Microsoft Visual Studio\2022\Enterprise\MSBuild\Current\Bin\MSBuild.exe"
        "C:\Program Files\Microsoft Visual Studio\2022\BuildTools\MSBuild\Current\Bin\MSBuild.exe"
        "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\MSBuild\Current\Bin\MSBuild.exe"
    ) do (
        if exist %%P if not defined MSBUILD set "MSBUILD=%%~P"
    )
)

if defined MSBUILD (
    echo [1/1] MSBuild: %CONFIG% ^| %PLATFORM%
    "%MSBUILD%" WindowsProject1.sln /p:Configuration=%CONFIG% /p:Platform=%PLATFORM% /m
    if errorlevel 1 (
        echo BUILD FAILED.
        exit /b 1
    )
    echo BUILD OK. Output: %PLATFORM%\%CONFIG%\WindowsProject1.exe
    exit /b 0
)

REM ---------- fallback: MinGW ----------
echo MSBuild not found - using MinGW toolchain.

set "GXX="
set "WINDRES="
where g++     >nul 2>nul && set "GXX=g++"
where windres >nul 2>nul && set "WINDRES=windres"
if not defined GXX     if exist "C:\msys64\ucrt64\bin\g++.exe"     set "GXX=C:\msys64\ucrt64\bin\g++.exe"
if not defined WINDRES if exist "C:\msys64\ucrt64\bin\windres.exe" set "WINDRES=C:\msys64\ucrt64\bin\windres.exe"

if not defined GXX     ( echo ERROR: g++ not found. Install MSYS2/MinGW-w64 or Visual Studio. & exit /b 1 )
if not defined WINDRES ( echo ERROR: windres not found. Install MSYS2/MinGW-w64 binutils. & exit /b 1 )

echo [1/3] Transcode .rc (UTF-16 -^> UTF-8)
powershell -NoProfile -Command "$t=[IO.File]::ReadAllText('WindowsProject1.rc',[Text.Encoding]::Unicode); $n=[char]13+[char]10; $t='#pragma code_page(65001)'+$n+$t; [IO.File]::WriteAllText('res_utf8.rc',$t,(New-Object Text.UTF8Encoding($false)))"
if errorlevel 1 ( echo ERROR: failed to transcode .rc & exit /b 1 )

echo [2/3] Compile resources
"%WINDRES%" -i res_utf8.rc -o res.o
if errorlevel 1 ( echo ERROR: windres failed & exit /b 1 )

echo [3/3] Compile and link
"%GXX%" -municode -mwindows -O2 -static WindowsProject1.cpp res.o -o keeper.exe -lshell32
if errorlevel 1 ( echo ERROR: compile failed & exit /b 1 )

del /q res_utf8.rc res.o >nul 2>nul
echo BUILD OK. Output: keeper.exe
exit /b 0
