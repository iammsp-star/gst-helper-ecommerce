@echo off
rem GST Helper for E-Commerce — local runner (PowerShell 5.1 commands)
rem Run: .\run.bat   then open http://127.0.0.1:5000
cd /d "%~dp0web_app"
powershell -NoProfile -ExecutionPolicy Bypass -Command "pip install -r ..\requirements.txt; if (-not $?) { exit 1 }"
powershell -NoProfile -ExecutionPolicy Bypass -Command "waitress-serve --host 127.0.0.1 --port 5000 web_app:APP"
