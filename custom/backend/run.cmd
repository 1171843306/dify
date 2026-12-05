@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" goto novenv

".venv\Scripts\python.exe" -m app
goto :eof

:novenv
echo [ERROR] .venv not found. Run:
echo   python -m venv .venv
echo   .venv\Scripts\python -m pip install -r requirements.txt
exit /b 1
