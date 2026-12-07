@echo off
chcp 65001 >nul
setlocal
title MASupport - superadministrador y clave del doble factor

rem Crea el superadministrador de la plataforma o, si ya existe, le pone contraseña y doble factor nuevos (si se
rem perdió la clave). Se conecta al VPS por SSH; la contraseña de root se escribe en esta ventana.

set "IP="
set /p IP=IP publica del VPS [%IP%]: 
echo.
echo Conectando (pedira la contrasena de root)...
ssh -t -o StrictHostKeyChecking=accept-new root@%IP% "cd /opt/masupport/despliegue && docker compose -p masupport exec app python -m scripts.crear_superadmin"
echo.
pause
