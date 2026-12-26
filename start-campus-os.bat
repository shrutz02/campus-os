@echo off
title Campus OS Server
cd /d "%~dp0"
echo Starting Campus OS...
echo Keep this window open while using the app in your browser.
echo.
if exist "C:\Users\Shruti\AppData\Local\Python\bin\python.exe" (
    "C:\Users\Shruti\AppData\Local\Python\bin\python.exe" server.py
) else (
    python server.py
)
pause
