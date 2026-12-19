@echo off
setlocal DisableDelayedExpansion
set "STUDIO_PY_ARG="
set "STUDIO_MODE="
if /i "%~1"=="--setup-only" set "STUDIO_MODE=--setup-only"
title Blue Archive Timeline - Windows setup
cd /d "%~dp0" || goto :failed
if not exist "app\bootstrap_windows.py" goto :extract
set "PYTEST=import sys, struct, _tkinter, venv; sys.exit(not ((3, 11) <= sys.version_info[:2] <= (3, 14) and struct.calcsize('P') == 8))"

rem Prefer to reuse the app environment or a suitable installed Python.
for %%P in ("%LOCALAPPDATA%\BlueArchiveTimeline\runtime-v1\Scripts\python.exe" "%~dp0.venv\Scripts\python.exe" "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" "%ProgramFiles%\Python313\python.exe") do (
    if exist "%%~fP" (
        "%%~fP" -I -c "%PYTEST%" >nul 2>nul
        if not errorlevel 1 (
            set "STUDIO_PY=%%~fP"
            goto :run
        )
    )
)
for /f "delims=" %%P in ('where.exe $PATH:python.exe 2^>nul') do (
    if /i not "%%~dpP"=="%LOCALAPPDATA%\Microsoft\WindowsApps\" (
        "%%P" -I -c "%PYTEST%" >nul 2>nul
        if not errorlevel 1 (
            set "STUDIO_PY=%%P"
            goto :run
        )
    )
)
for %%P in ("%SystemRoot%\py.exe" "%LOCALAPPDATA%\Programs\Python\Launcher\py.exe") do (
    if exist "%%~fP" (
        "%%~fP" -3 -I -c "%PYTEST%" >nul 2>nul
        if not errorlevel 1 (
            set "STUDIO_PY=%%~fP"
            set "STUDIO_PY_ARG=-3"
            goto :run
        )
    )
)

rem Use the official WinGet repository and its installer verification.
set "WINGET_EXE=%LOCALAPPDATA%\Microsoft\WindowsApps\winget.exe"
if exist "%WINGET_EXE%" goto :install_python
set "WINGET_EXE="
for /f "delims=" %%W in ('where.exe $PATH:winget.exe 2^>nul') do if not defined WINGET_EXE set "WINGET_EXE=%%W"
if not defined WINGET_EXE goto :winget_missing
:install_python
"%WINGET_EXE%" --version >nul 2>nul
if errorlevel 1 goto :winget_missing
echo [Setup] Installing missing Python 3.13 via Windows Package Manager...
"%WINGET_EXE%" install --id Python.Python.3.13 --exact --source winget --scope user --silent --accept-source-agreements --accept-package-agreements --disable-interactivity --no-upgrade
set "STUDIO_PY=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if exist "%STUDIO_PY%" (
    "%STUDIO_PY%" -I -c "%PYTEST%" >nul 2>nul
    if not errorlevel 1 goto :run
)
for %%P in ("%SystemRoot%\py.exe" "%LOCALAPPDATA%\Programs\Python\Launcher\py.exe") do (
    if exist "%%~fP" (
        "%%~fP" -3.13 -I -c "%PYTEST%" >nul 2>nul
        if not errorlevel 1 (
            set "STUDIO_PY=%%~fP"
            set "STUDIO_PY_ARG=-3.13"
            goto :run
        )
    )
)
goto :python_failed

:run
"%STUDIO_PY%" %STUDIO_PY_ARG% -E -s "%~dp0app\bootstrap_windows.py" %STUDIO_MODE%
if not errorlevel 1 exit /b 0
goto :failed
:extract
echo Extract all files from the ZIP into a folder before opening this launcher.
goto :failed
:python_failed
echo Python setup could not be verified. Check the WinGet message above.
echo You can install 64-bit Python 3.11 to 3.14 including Tcl/Tk from python.org.
goto :failed
:winget_missing
echo Windows Package Manager ^(winget^) is missing or could not start.
echo Install or update Microsoft App Installer and then run this launcher again.
echo See the README for the official link and a manual fallback.
:failed
echo.
echo Setup did not finish. See the message above or the README for help.
pause
exit /b 1
