@echo off
setlocal
set "ROTA_PYTHON=%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe"
if not exist "%ROTA_PYTHON%" (
  echo Python 3.12 was not found. See DEVELOPER.md for setup.
  pause
  exit /b 2
)
start "" /D "%~dp0" "%ROTA_PYTHON%" "%~dp0main.py"
