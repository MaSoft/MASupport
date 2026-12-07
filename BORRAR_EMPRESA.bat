@echo off
chcp 65001 >nul
setlocal
title MASupport - borrar una empresa

rem Borra una empresa con TODOS sus datos, cuentas, dominios y archivos (0.21.1). Una empresa VACIA se borra tambien
rem desde /plataforma. Antes hace la copia cifrada; si la empresa tiene registro de jornada lo guarda aparte, porque
rem hay que conservarlo 4 anos (art. 34.9 del Estatuto de los Trabajadores). Pide escribir el nombre de la empresa.

set "IP="
set /p IP=IP publica del VPS [%IP%]: 
echo.
echo Conectando (pedira la contrasena de root)...
ssh -t -o StrictHostKeyChecking=accept-new root@%IP% "bash /opt/masupport/despliegue/borrar_empresa.sh"
echo.
pause
