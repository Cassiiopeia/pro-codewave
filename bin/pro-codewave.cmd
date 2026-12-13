@echo off
setlocal EnableDelayedExpansion

if "%PROCODEWAVE_HOME%"=="" set "PROCODEWAVE_HOME=%USERPROFILE%\.pro-codewave"

if "%PROCODEWAVE_PKG_DIR%"=="" (
    for %%I in ("%~dp0..") do set "CAND_PKG=%%~fI"
    if exist "!CAND_PKG!\procodewave\__init__.py" (
        set "PROCODEWAVE_PKG_DIR=!CAND_PKG!"
    ) else if exist "%PROCODEWAVE_HOME%\pkg_dir.txt" (
        for /f "usebackq delims=" %%A in ("%PROCODEWAVE_HOME%\pkg_dir.txt") do if not defined PROCODEWAVE_PKG_DIR set "PROCODEWAVE_PKG_DIR=%%A"
    ) else (
        set "PROCODEWAVE_PKG_DIR=%PROCODEWAVE_HOME%"
    )
)

rem an empty PYTHONPATH entry means the current (scanned) folder, so never create one
set "NoDefaultCurrentDirectoryInExePath=1"
if defined PYTHONPATH (
    set "PYTHONPATH=%PROCODEWAVE_PKG_DIR%;%PROCODEWAVE_HOME%;%PYTHONPATH%"
) else (
    set "PYTHONPATH=%PROCODEWAVE_PKG_DIR%;%PROCODEWAVE_HOME%"
)

set "PY_BIN=%PROCODEWAVE_HOME%\venv\Scripts\python.exe"
if not exist "%PY_BIN%" set "PY_BIN=python"

"%PY_BIN%" "%PROCODEWAVE_PKG_DIR%\procodewave\launch.py" %*
exit /b %ERRORLEVEL%
