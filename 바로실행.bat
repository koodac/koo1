@echo off

setlocal

cd /d "%~dp0"



if exist "START_WEB.bat" (

  call "START_WEB.bat"

) else (

  echo [ERROR] START_WEB.bat not found.

  pause

  exit /b 1

)

endlocal

