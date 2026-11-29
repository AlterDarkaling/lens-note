@echo off
chcp 65001 >nul
title lens-note - Photography Data Retrospective
setlocal enabledelayedexpansion

where python >nul 2>nul
if errorlevel 1 (
    where py >nul 2>nul
    if errorlevel 1 (
        echo [ERROR] Python 3 not found in PATH. Please install Python 3.9+ first.
        pause
        exit /b 1
    )
    set "PY_CMD=py -3"
    set "PYW_CMD=pyw -3"
    set "PYW_BIN=pyw"
) else (
    set "PY_CMD=python"
    set "PYW_CMD=pythonw"
    set "PYW_BIN=pythonw"
)

if "%~1"=="" (
    %PY_CMD% -c "import PySide6" >nul 2>nul
    if not errorlevel 1 (
        where %PYW_BIN% >nul 2>nul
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
