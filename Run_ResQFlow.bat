@echo off
title ResQFlow 4.0 — Emergency Operations Center
cd /d "%~dp0"
set "PYEXE=%LOCALAPPDATA%\Python\bin\python.exe"
if not exist "%PYEXE%" set "PYEXE=python"
start "" cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:5000"
"%PYEXE%" app.py
pause