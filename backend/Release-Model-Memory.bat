@echo off
"%~dp0.venv\Scripts\python.exe" "%~dp0scripts\release_model_memory.py"
if errorlevel 1 pause
