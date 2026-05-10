@echo off
setlocal
title ai_10in test runner

cd /d "%~dp0"

where py >nul 2>nul
if %errorlevel%==0 (
  set "PY_CMD=py"
) else (
  where python >nul 2>nul
  if %errorlevel%==0 (
    set "PY_CMD=python"
  ) else (
    echo [ERROR] Python not found. Install Python or add to PATH.
    pause
    exit /b 1
  )
)

if /i "%~1"=="pipeline" goto run_pipeline
if /i "%~1"=="review" goto run_review
if /i "%~1"=="cycle" goto run_cycle
if /i "%~1"=="menu" goto menu

:menu
cls
echo =====================================
echo   ai_10in local ops test launcher
echo =====================================
echo [1] run pipeline (one-time)
echo [2] run review   (one-time)
echo [3] run full cycle (loop)
echo [4] exit
echo.
set /p CHOICE=Select number:

if "%CHOICE%"=="1" goto run_pipeline
if "%CHOICE%"=="2" goto run_review
if "%CHOICE%"=="3" goto run_cycle
if "%CHOICE%"=="4" goto end
goto menu

:run_pipeline
echo.
echo Running: scripts/run_pipeline.py
%PY_CMD% "scripts\run_pipeline.py"
if not "%~1"=="" goto end
echo.
pause
goto menu

:run_review
echo.
echo Running: scripts/run_review.py
%PY_CMD% "scripts\run_review.py"
if not "%~1"=="" goto end
echo.
pause
goto menu

:run_cycle
echo.
echo Running: scripts/run_cycle.py
echo Press Ctrl+C to stop cycle loop.
%PY_CMD% "scripts\run_cycle.py"
if not "%~1"=="" goto end
echo.
pause
goto menu

:end
endlocal
exit /b 0
