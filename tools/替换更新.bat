@echo off
title AIHelper Update
setlocal
echo ==========================================
echo   AIHelper file updater (v0.3.9 chat fix)
echo ==========================================
set /p TARGET=AIHelper folder (contains main.py): 
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0replace_files.ps1" -Target "%TARGET%"
endlocal
