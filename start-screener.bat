@echo off
rem Double-click to run the site locally, without Claude.
rem Then open http://localhost:8010 in any browser. Close this window to stop it.
title us-screener  -  http://localhost:8010
cd /d "%~dp0"

set "PY=%LOCALAPPDATA%\Python\pythoncore-3.14-64\python.exe"
if not exist "%PY%" set "PY=python"

echo.
echo   us-screener is starting...
echo   Open  http://localhost:8010  in your browser.
echo   Close this window to stop the server.
echo.
"%PY%" -m uvicorn web.app:app --host 127.0.0.1 --port 8010

echo.
echo   The server stopped. If it says the address is in use, the site is
echo   probably already running (for example from Claude's preview).
pause
