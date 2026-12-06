@echo off
setlocal
cd /d "%~dp0"

set "DEPS=import fastapi, uvicorn, multipart, torch, PIL, numpy"

echo ============================================
echo   AdaIN Video Stylizer
echo ============================================
echo.

rem Pick the first interpreter that already has the dependencies.
rem Order: the py launcher, python on PATH, then a local Unsloth Studio venv.
set "PY="
set "FALLBACK="
call :probe "py -3"
call :probe "python"
call :probe "%USERPROFILE%\.unsloth\studio\unsloth_studio\Scripts\python.exe"

if defined PY goto :run

if not defined FALLBACK (
    echo [error] Python not found.
    echo Install Python 3.10+ and add it to PATH.
    echo.
    pause
    exit /b 1
)

set "PY=%FALLBACK%"
echo [warning] No Python with the required packages was found.
echo.
echo Install them now? This downloads torch with CUDA, about 2.5 GB.
choice /c yn /n /m "Install [y/n]: "
if errorlevel 2 goto :fail
echo.
%PY% -m pip install --upgrade pip
%PY% -m pip install -r requirements.txt
%PY% -m pip install -r app\requirements.txt
if errorlevel 1 goto :fail
echo.

:run
echo Using: %PY%
echo.
%PY% "app\launcher.py"
if errorlevel 1 goto :fail
exit /b 0

:fail
echo.
echo Startup failed. Copy the output above if you need help.
echo.
pause
exit /b 1

:probe
if defined PY goto :eof
%~1 -V >nul 2>nul
if errorlevel 1 goto :eof
if not defined FALLBACK set "FALLBACK=%~1"
%~1 -c "%DEPS%" >nul 2>nul
if not errorlevel 1 set "PY=%~1"
goto :eof
