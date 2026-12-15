@echo off
chcp 65001 >nul
title GsMusicLyre Pro Studio
cd /d "%~dp0"
cls
echo =====================================================================
echo   Dang khoi dong GsMusicLyre Pro Studio...
echo =====================================================================

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" main.py
) else (
    python main.py
)

if %errorlevel% neq 0 (
    echo.
    echo [!] Ung dung da dong voi ma loi: %errorlevel%
    pause
)
