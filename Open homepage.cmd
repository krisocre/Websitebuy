@echo off
setlocal
cd /d "%~dp0" || exit /b 1
where py >nul 2>&1
if errorlevel 1 goto use_python
py -3 "server.py" --open
goto done
:use_python
python "server.py" --open
:done
if not errorlevel 1 exit /b 0
echo.
echo Starting the local homepage requires Python 3.9 or newer and a free port 8765.
pause
exit /b 1
