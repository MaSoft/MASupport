@echo off
rem <nul: chcp vacia la entrada si llega redirigida (respuestas desde un fichero o desde otro programa).
chcp 65001 <nul >nul
setlocal
title MASupport - cargar la demostracion (Windows)
rem Carga o recarga una empresa de demostracion en el MASupport instalado en ESTE equipo con INSTALAR_EN_WINDOWS.bat.
rem Es un anadido aparte: no forma parte de la instalacion. Hace antes la copia de seguridad completa.
rem Pide permisos de administrador como la instalacion (la distribucion MASupport es de esa cuenta).
net session >nul 2>&1
if errorlevel 1 (
  echo Pidiendo permisos de administrador...
  powershell -NoProfile -Command "Start-Process -Verb RunAs -FilePath '%~f0'"
  exit /b
)
rem <nul: wsl.exe pasa la entrada al Linux y se comeria las respuestas de las preguntas de despues.
wsl.exe -d MASupport -u root -- true <nul >nul 2>&1
if errorlevel 1 (
  echo [ERROR] MASupport no esta instalado en este equipo: primero INSTALAR_EN_WINDOWS.bat
  pause
  exit /b 1
)
wsl.exe -d MASupport -u root --cd "%~dp0windows" -- bash ./cargar_demo_wsl.sh
set "RC=%ERRORLEVEL%"
echo.
pause
exit /b %RC%
