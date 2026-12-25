@echo off
chcp 65001 >nul
title lens-note - Photography Data Retrospective
setlocal

set "PY_CMD="
set "PYW_CMD="

rem 1. Prefer official Windows py launcher (fast native .exe, avoids slow .bat shims like pyenv-win)
where py >nul 2>nul
if not errorlevel 1 (
    py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
    if not errorlevel 1 (
        set "PY_CMD=py -3"
        where pyw >nul 2>nul
        if not errorlevel 1 set "PYW_CMD=pyw -3"
    )
)

rem 2. Fallback to real python.exe / pythonw.exe (skip WindowsApps Store stub & .bat shims)
if not defined PY_CMD (
    for /f "delims=" %%P in ('where python.exe 2^>nul') do (
        echo %%P | findstr /I "WindowsApps" >nul
        if errorlevel 1 if not defined PY_CMD (
            set PY_CMD="%%P"
            if exist "%%~dpPpythonw.exe" set PYW_CMD="%%~dpPpythonw.exe"
        )
    )
)

if not defined PY_CMD (
    for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
        if exist "%%D\python.exe" if not defined PY_CMD (
            set PY_CMD="%%D\python.exe"
            if exist "%%D\pythonw.exe" set PYW_CMD="%%D\pythonw.exe"
        )
    )
)

rem 3. Final fallback to any python in PATH (including shims)
if not defined PY_CMD (
    where python >nul 2>nul
    if errorlevel 1 (
        echo [ERROR] Python 3 not found in PATH. Please install Python 3.9+ first.
        pause
        exit /b 1
    )
    set "PY_CMD=python"
)

if "%~1"=="" (
    if defined PYW_CMD (
        %PY_CMD% -c "import PySide6" >nul 2>nul
        if not errorlevel 1 (
            start "" %PYW_CMD% "%~dp0lens_note.py" --gui
            exit /b 0
        )
    )
    %PY_CMD% "%~dp0lens_note.py"
) else (
    %PY_CMD% "%~dp0lens_note.py" %*
)
if errorlevel 1 pause
