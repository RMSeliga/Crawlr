@echo off
REM Makes a demo crawl that is already live, and prints links to open it.
REM Run run-crawlr.bat once first, so the Python environment exists.
cd /d "%~dp0"
set "VENV=%USERPROFILE%\.crawlr\venv"
if not exist "%VENV%\Scripts\python.exe" (
    echo Run run-crawlr.bat once first, so Crawlr's Python environment exists.
    pause
    exit /b 1
)
"%VENV%\Scripts\python.exe" scripts\seed_demo_crawl.py %*
echo.
pause
