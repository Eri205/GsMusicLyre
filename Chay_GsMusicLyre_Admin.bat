@echo off
chcp 65001 >nul
title GsMusicLyre Pro Studio (Admin for Genshin Impact)
cd /d "%~dp0"

net session >nul 2>&1
if %errorlevel% neq 0 (
    echo Dang yeu cau quyen Administrator de nhan phim 1 va go phim vao Genshin Impact...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

cls
echo =====================================================================
echo   Dang khoi dong GsMusicLyre Pro Studio (Quyen Administrator)...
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
