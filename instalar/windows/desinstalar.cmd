@echo off
rem Doble clic: desinstalar Weave. Los argumentos pasan al .ps1 (por ejemplo -Si o -Simular).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0desinstalar.ps1" %*
set "e=%errorlevel%"
echo.
pause
exit /b %e%
