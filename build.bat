@echo off
rem Builds dist\SmartRecord-Setup-<version>.exe: the installer to give to other PCs.
rem Needs setup.bat to have run once. For the installer itself: winget install JRSoftware.InnoSetup
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    echo Run setup.bat first.
    pause
    exit /b 1
)
.venv\Scripts\python.exe -m pip install --quiet -r requirements-build.txt || goto :error
.venv\Scripts\python.exe packaging\build.py || goto :error
echo.
pause
exit /b 0
:error
echo.
echo The build failed, see the messages above.
pause
exit /b 1
