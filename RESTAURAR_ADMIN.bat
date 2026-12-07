@echo off
chcp 65001 >nul
setlocal
title MASupport - restaurar un administrador

rem Devuelve el rol de administrador a una persona del equipo de una empresa (por ejemplo, si se quito el rol a si
rem misma). Se conecta al VPS por SSH; la contrasena de root se escribe en esta ventana. Requiere MASupport 0.10.2 o
rem posterior desplegado (SUBIR_AL_SERVIDOR.bat). Queda en la auditoria de la empresa.

set "IP="
set /p IP=IP publica del VPS [%IP%]: 
echo.
echo Conectando (pedira la contrasena de root)...
ssh -t -o StrictHostKeyChecking=accept-new root@%IP% "cd /opt/masupport/despliegue && docker compose -p masupport exec app python -m scripts.restaurar_admin"
echo.
pause
