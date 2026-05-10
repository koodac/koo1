@echo off
setlocal

cd /d "%~dp0"

set "RUNNER="
for /f "usebackq delims=" %%F in (`powershell -NoProfile -Command "(Get-ChildItem -Path . -Filter run_test.bat -Recurse | Select-Object -First 1 -ExpandProperty FullName)"`) do set "RUNNER=%%F"

if "%RUNNER%"=="" (
  echo [ERROR] run_test.bat not found under subfolders.
  exit /b 1
)

call "%RUNNER%" %*
endlocal
