@chcp 65001 >nul
@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1"
