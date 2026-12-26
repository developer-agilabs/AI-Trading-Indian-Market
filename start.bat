@echo off
cd /d "%~dp0"
set PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if exist %PY% (
    %PY% run.py
) else (
    python run.py
)
pause
