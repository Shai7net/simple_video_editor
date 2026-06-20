@echo off
setlocal EnableExtensions

set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"
cd /d "%APP_DIR%"

set "PYTHON_EXE=python"
if exist "%APP_DIR%\.venv\Scripts\python.exe" set "PYTHON_EXE=%APP_DIR%\.venv\Scripts\python.exe"

"%PYTHON_EXE%" -c "import PySide6" >nul 2>&1
if errorlevel 1 (
  echo Missing dependency: PySide6
  echo Run: python -m pip install -r requirements.txt
  pause
  exit /b 1
)

start "" /b "%PYTHON_EXE%" "simple_video_editor.py"
endlocal
exit /b 0
