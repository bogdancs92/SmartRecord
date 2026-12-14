@echo off
rem Builds dist\SmartRecord-Update-<version>.exe: a small installer with only SmartRecord.exe and
rem SmartRecord-cli.exe, to update a PC that already has SmartRecord installed with the full setup.
rem Use it when nothing but the program changed since that setup: no new library with DLLs, no other
rem Python or PyInstaller version, no new ffmpeg. Otherwise run build.bat and install the full setup.
rem Needs setup.bat to have run once, and Inno Setup: winget install JRSoftware.InnoSetup
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    echo Run setup.bat first.
    pause
    exit /b 1
)
.venv\Scripts\python.exe -m pip install --quiet -r requirements-build.txt || goto :error
.venv\Scripts\python.exe packaging\build.py --update || goto :error
echo.
pause
exit /b 0
:error
echo.
echo The build failed, see the messages above.
pause
exit /b 1
