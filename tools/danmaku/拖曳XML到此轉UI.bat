@echo off
chcp 65001 >nul
setlocal
title 拖曳 XML 轉 UI 工具

if "%~1"=="" goto :usage

where python >nul 2>nul
if errorlevel 1 goto :no_python

set "TOOL_PY=%~dp0danmaku_tool.py"
if not exist "%TOOL_PY%" set "TOOL_PY=%~dp0Tool\danmaku_tool.py"
if not exist "%TOOL_PY%" set "TOOL_PY=%~dp0..\danmaku_tool.py"

if not exist "%TOOL_PY%" goto :no_tool

python "%TOOL_PY%" style %*

echo.
pause
exit /b 0

:usage
echo 請將需要轉 UI 的 XML 檔案或資料夾直接拖曳到此批次檔圖示上！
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
