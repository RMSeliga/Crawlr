@echo off
setlocal
cd /d "%~dp0"
echo Starting Crawlr...
echo.

REM Find a real Python (same trick as portfolio_tracker\run-tracker.bat):
REM run "--version" so the fake Microsoft Store "python" alias is skipped.
set "PYEXE="
for %%C in (py python python3) do (
    if not defined PYEXE (
        %%C --version >nul 2>nul && set "PYEXE=%%C"
    )
)
if not defined PYEXE (
    echo Python 3 was not found. Install it from https://www.python.org/downloads/
    echo and tick "Add python.exe to PATH" on the first screen.
    pause
    exit /b 1
)

REM The virtual environment lives outside OneDrive, in your user folder.
set "VENV=%USERPROFILE%\.crawlr\venv"
if not exist "%VENV%\Scripts\python.exe" (
    echo Creating the Crawlr environment in %VENV% ...
    %PYEXE% -m venv "%VENV%" || goto :fail
)

REM Install or update packages only when requirements.txt changed.
fc /b requirements.txt "%VENV%\requirements.installed" >nul 2>nul
if errorlevel 1 (
    echo Installing packages...
    "%VENV%\Scripts\python.exe" -m pip install --upgrade pip -q
    "%VENV%\Scripts\python.exe" -m pip install -r requirements.txt -q || goto :fail
    copy /y requirements.txt "%VENV%\requirements.installed" >nul
)

set "PORT=8017"
echo.
echo Crawlr is running at http://localhost:%PORT%
echo Close this window (or press Ctrl+C) to stop it.
echo.
start "" "http://localhost:%PORT%"
"%VENV%\Scripts\python.exe" -m uvicorn crawlr.app:app --app-dir backend --host 127.0.0.1 --port %PORT% --reload --reload-dir backend
goto :end

:fail
echo.
echo Something went wrong setting up Crawlr. The message above says what.

:end
echo.
pause
