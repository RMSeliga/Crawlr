@echo off
REM Starts Crawlr plus a free Cloudflare tunnel so friends can open your share links.
REM Run run-crawlr.bat once first (it sets up Python packages).
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\run-public.ps1"
echo.
pause
