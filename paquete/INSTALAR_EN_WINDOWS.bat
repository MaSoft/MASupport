@echo off
chcp 65001 >nul
setlocal
title MASupport - instalacion en Windows (WSL2)
rem Instala o gestiona MASupport en Windows 10/11 o Windows Server sobre WSL2, sin Docker Desktop.
rem   INSTALAR_EN_WINDOWS.bat                    instalar
rem   INSTALAR_EN_WINDOWS.bat estado ^| copia ^| parar ^| arrancar ^| registros ^| desinstalar
rem   INSTALAR_EN_WINDOWS.bat instalar --acceso prueba --dominio soporte.local   (opciones de masupport.sh)
rem Despliegue desatendido: todas las opciones de masupport.sh, incluida --acepto-condiciones.
net session >nul 2>&1
if errorlevel 1 (
  echo Pidiendo permisos de administrador...
  powershell -NoProfile -Command "Start-Process -Verb RunAs -FilePath '%~f0' -ArgumentList '%*'"
  exit /b
)
set "MASUPPORT_ARGS=%*"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows\masupport_windows.ps1"
set "RC=%ERRORLEVEL%"
echo.
pause
exit /b %RC%
