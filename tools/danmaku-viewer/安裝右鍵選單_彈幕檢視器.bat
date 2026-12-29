@chcp 65001 >nul
@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0_install_context_menu.ps1"
echo.
pause
