@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Project Python is missing. Install the project dependencies first.
  pause
  exit /b 1
)
echo Preserving currently retained live recordings. Kite may stay connected.
".venv\Scripts\python.exe" -m fo_intelligence archive-recordings --action snapshot
if errorlevel 1 (
  echo Archive failed. Source recordings were not changed.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m fo_intelligence archive-recordings --action verify
if errorlevel 1 (
  echo Verification needs attention. Keep the source data.
  pause
  exit /b 1
)
echo Recording archive verified. Copy the full data folder to another drive for disk-loss protection.
pause
