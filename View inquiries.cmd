@echo off
setlocal
cd /d "%~dp0" || exit /b 1
where py >nul 2>&1
if errorlevel 1 goto use_python
py -3 "server.py" --inbox
goto done
:use_python
python "server.py" --inbox
:done
pause
