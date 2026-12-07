@echo off
rem One-time setup: creates the Python environment and installs what SmartRecord needs.
cd /d "%~dp0"
where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")
if not exist .venv\Scripts\python.exe (
    echo Creating the Python environment...
    %PY% -m venv .venv || goto :error
)
.venv\Scripts\python.exe -m pip install --quiet --upgrade pip
.venv\Scripts\python.exe -m pip install --quiet -r requirements.txt || goto :error
echo.
.venv\Scripts\python.exe -m smartrecord doctor
echo.
echo Setup finished. Start SmartRecord by double-clicking SmartRecord.bat
pause
exit /b 0
:error
echo Setup failed, see the messages above. Python 3.10 or newer is required (python.org).
pause
exit /b 1
