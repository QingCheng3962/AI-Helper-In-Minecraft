@echo off
chcp 65001 >nul
title AIHelper 更新替换
setlocal
echo ==========================================
echo   AIHelper 改动文件自动替换
echo ==========================================
set /p TARGET=请输入 AIHelper 目录（含 main.py，可直接拖文件夹进来）: 
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0替换更新.ps1" -Target "%TARGET%"
endlocal
