@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" python -m venv .venv
if errorlevel 1 goto failed
if not exist "work\temp" mkdir "work\temp"
set "TEMP=%CD%\work\temp"
set "TMP=%TEMP%"
set "PIP_NO_CACHE_DIR=1"
set "PIP_DISABLE_PIP_VERSION_CHECK=1"
".venv\Scripts\python.exe" -m pip install -r requirements.lock.txt
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install --no-deps -e .
if errorlevel 1 goto failed
if not exist ".env" copy /y ".env.example" ".env" >nul
echo Setup complete. Add your local credentials to .env and run Start.cmd.
pause
exit /b 0
:failed
echo Setup did not finish. Check the error above.
pause
exit /b 1
