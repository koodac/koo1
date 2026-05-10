@echo off

setlocal

cd /d "%~dp0"



set "LAUNCHER_SCRIPT="
for /f "usebackq delims=" %%F in (`powershell -NoProfile -Command "(Get-ChildItem -Path . -Filter launcher_server.py -Recurse | Select-Object -First 1 -ExpandProperty FullName)"`) do set "LAUNCHER_SCRIPT=%%F"
set "APP_DIR="
if not "%LAUNCHER_SCRIPT%"=="" for %%D in ("%LAUNCHER_SCRIPT%\..\..") do set "APP_DIR=%%~fD"
if "%APP_DIR%"=="" (

  echo [ERROR] launcher_server.py not found.

  pause

  exit /b 1

)

if not exist "%APP_DIR%\scripts\run_cycle.py" (

  echo [ERROR] run_cycle.py not found.

  pause

  exit /b 1

)



echo [INFO] Starting launcher server window...

start "AI10in Launcher" cmd /k "cd /d ""%APP_DIR%"" && (where py >nul 2>nul && py ""scripts\launcher_server.py"" || python ""scripts\launcher_server.py"")"



echo [INFO] Starting cycle worker window...

start "AI10in Cycle" cmd /k "cd /d ""%APP_DIR%"" && (where py >nul 2>nul && py ""scripts\run_cycle.py"" || python ""scripts\run_cycle.py"")"



timeout /t 2 /nobreak >nul

start "" "http://127.0.0.1:5600"



echo [DONE] Web UI opened. Keep both command windows running.

endlocal

