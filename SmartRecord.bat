@echo off
rem SmartRecord launcher. No arguments: opens the window. With arguments: command line, e.g.
rem   SmartRecord list     SmartRecord doctor     SmartRecord add "<link>" --at "2026-12-08 14:00"
setlocal
set "HERE=%~dp0"
if not exist "%HERE%.venv\Scripts\python.exe" (
    echo SmartRecord is not set up yet: run setup.bat first.
    pause
    exit /b 1
)
if "%~1"=="" (
    start "" /D "%HERE%" "%HERE%.venv\Scripts\pythonw.exe" -m smartrecord
    exit /b 0
)
pushd "%HERE%"
"%HERE%.venv\Scripts\python.exe" -m smartrecord %*
set "CODE=%ERRORLEVEL%"
popd
exit /b %CODE%
