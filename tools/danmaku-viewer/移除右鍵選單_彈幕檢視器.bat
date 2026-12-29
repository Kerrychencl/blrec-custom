@chcp 65001 >nul
@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "if (Test-Path 'HKCU:\Software\Classes\SystemFileAssociations\.xml\shell\OpenWithDanmakuViewer') { Remove-Item 'HKCU:\Software\Classes\SystemFileAssociations\.xml\shell\OpenWithDanmakuViewer' -Recurse -Force }; Write-Host '[OK] 已移除 .xml 右鍵選單。'"
echo.
pause
