@echo off
setlocal
cd /d "%~dp0"

echo ============================================
echo  Compensator Design - one-time environment setup
echo ============================================
echo.

where py >nul 2>nul
if %ERRORLEVEL%==0 (
    set "PYCMD=py -3"
) else (
    where python >nul 2>nul
    if %ERRORLEVEL%==0 (
        set "PYCMD=python"
    ) else (
        echo Could not find Python on this machine ^(no "py" or "python" on PATH^).
        echo Install Python 3 from https://www.python.org/downloads/ and re-run this file.
        pause
        exit /b 1
    )
)

echo Using: %PYCMD%
echo.
echo Creating virtual environment in .venv ...
%PYCMD% -m venv .venv
if errorlevel 1 (
    echo Failed to create the virtual environment.
    pause
    exit /b 1
)

echo.
echo Installing dependencies from requirements.txt ...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo Dependency install failed - see errors above.
    pause
    exit /b 1
)

echo.
echo Done. The desktop shortcut will now use this environment automatically.
pause
