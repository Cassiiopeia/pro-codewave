@echo off
setlocal EnableDelayedExpansion

if "%DIFFGUARD_HOME%"=="" set "DIFFGUARD_HOME=%USERPROFILE%\.diffguard"

if "%DIFFGUARD_PKG_DIR%"=="" (
    for %%I in ("%~dp0..") do set "CAND_PKG=%%~fI"
    if exist "!CAND_PKG!\diffguard\__init__.py" (
        set "DIFFGUARD_PKG_DIR=!CAND_PKG!"
    ) else if exist "%DIFFGUARD_HOME%\pkg_dir.txt" (
        for /f "usebackq delims=" %%A in ("%DIFFGUARD_HOME%\pkg_dir.txt") do if not defined DIFFGUARD_PKG_DIR set "DIFFGUARD_PKG_DIR=%%A"
    ) else (
        set "DIFFGUARD_PKG_DIR=%DIFFGUARD_HOME%"
    )
)

set "PYTHONPATH=%DIFFGUARD_PKG_DIR%;%DIFFGUARD_HOME%;%PYTHONPATH%"

set "PY_BIN=%DIFFGUARD_HOME%\venv\Scripts\python.exe"
if not exist "%PY_BIN%" set "PY_BIN=python"

"%PY_BIN%" -m diffguard %*
exit /b %ERRORLEVEL%
