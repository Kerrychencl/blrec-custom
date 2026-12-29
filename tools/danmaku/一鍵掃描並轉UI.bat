@echo off
chcp 65001 >nul
setlocal
title 批量彈幕轉UI工具

echo ========================================================
echo   Bilibili 彈幕 XML 批量 UI 注入工具
echo ========================================================
echo.

where python >nul 2>nul
if errorlevel 1 goto :no_python

set "TOOL_PY=%~dp0danmaku_tool.py"
if not exist "%TOOL_PY%" set "TOOL_PY=%~dp0Tool\danmaku_tool.py"
if not exist "%TOOL_PY%" set "TOOL_PY=%~dp0..\danmaku_tool.py"

if not exist "%TOOL_PY%" goto :no_tool

set "TARGET_DIR=%~dp0."
for %%I in ("%~dp0.") do (
    if /i "%%~nxI"=="Tool" set "TARGET_DIR=%~dp0.."
)

echo 正在遞迴掃描錄播目錄: "%TARGET_DIR%"
echo (已具備 UI 樣式的檔案會自動跳過，不會重複處理)
echo.

python "%TOOL_PY%" style "%TARGET_DIR%" -r

echo.
echo ========================================================
echo   掃描與轉換已完成！
echo ========================================================
echo.
pause
exit /b 0

:no_python
echo [錯誤] 找不到 Python 指令！
echo 請先安裝 Python (建議 3.8 以上版本)，並確認已勾選 "Add Python to PATH"。
echo.
pause
exit /b 1

:no_tool
echo [錯誤] 找不到 danmaku_tool.py！
echo 請確認 danmaku_tool.py 位於當前目錄、Tool 子目錄或上一層目錄中。
echo.
pause
exit /b 1
