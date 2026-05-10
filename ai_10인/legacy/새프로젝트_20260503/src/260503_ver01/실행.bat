@echo off
cd /d "%~dp0"

REM pythonw = 콘솔 없이 GUI만 (디버깅·오류 확인은: python main_gui.py)
where pythonw >nul 2>&1
if %ERRORLEVEL% EQU 0 (
  start "" pythonw "%~dp0main_gui.py" %*
  exit /b 0
)

where pyw >nul 2>&1
if %ERRORLEVEL% EQU 0 (
  start "" pyw "%~dp0main_gui.py" %*
  exit /b 0
)

echo pythonw 를 찾지 못했습니다. 일반 python 으로 실행합니다 ^(검은 창이 보일 수 있음^).
python "%~dp0main_gui.py" %*
if errorlevel 1 pause
exit /b %ERRORLEVEL%
