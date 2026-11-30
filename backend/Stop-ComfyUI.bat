@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Stop-ComfyUI.ps1"
if errorlevel 1 pause
