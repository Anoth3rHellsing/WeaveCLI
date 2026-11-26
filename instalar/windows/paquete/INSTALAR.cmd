@echo off
rem Doble clic: instalar Weave desde este paquete. Los argumentos pasan al .ps1 (-Simular, -Si, -Destino).
if not exist "%~dp0instalar-paquete.ps1" (
  echo Descomprime el ZIP entero antes de instalar: clic derecho sobre el ZIP, "Extraer todo",
  echo y abre INSTALAR.cmd desde la carpeta descomprimida.
  echo.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0instalar-paquete.ps1" %*
set "e=%errorlevel%"
echo.
pause
exit /b %e%
