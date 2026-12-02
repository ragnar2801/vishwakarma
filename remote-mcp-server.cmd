@echo off
setlocal
set "ROOT=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%start-remote-mcp.ps1" %*
exit /b %ERRORLEVEL%
