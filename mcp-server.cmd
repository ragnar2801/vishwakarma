@echo off
setlocal
set "ROOT=%~dp0"
set "PYTHONNOUSERSITE=1"
set "PYTHONUTF8=1"
"%ROOT%backend\.venv\Scripts\python.exe" -m model_designer.interfaces.mcp_server %*
exit /b %ERRORLEVEL%
