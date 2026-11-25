@echo off
rem Doble clic: instalar Weave. Los argumentos pasan al .ps1 (por ejemplo -Si o -Simular).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0instalar.ps1" %*
set "e=%errorlevel%"
echo.
pause
exit /b %e%
