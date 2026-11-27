@echo off
rem ===========================================================
rem  YiStarLine File Type Converter - GUI launcher
rem  Double click to start. You can also drag files onto this
rem  icon to open them directly in the converter.
rem ===========================================================
setlocal enabledelayedexpansion
cd /d "%~dp0"

set "LAUNCH="
call :probe py pyw
if not defined LAUNCH call :probe python pythonw
if not defined LAUNCH if defined YSL_PYTHON call :probe "%YSL_PYTHON%" ""
if not defined LAUNCH call :probe "%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" "%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\pythonw.exe"

if not defined LAUNCH (
    echo.
    echo [ERROR] No Python with required packages was found.
    echo Please install Python 3.10+ then run:
    echo     pip install -r requirements.txt
    echo.
    pause
    exit /b 1
)

start "" "%LAUNCH%" "%~dp0main.py" gui %*
exit /b 0

:probe
"%~1" -c "import PIL, docx, openpyxl, pptx, lxml" >nul 2>nul
if errorlevel 1 exit /b 0
set "LAUNCH=%~2"
if not defined LAUNCH set "LAUNCH=%~1"
exit /b 0
