@echo off
chcp 65001 >nul
setlocal
title MASupport - cargar la base de conocimiento

rem Carga la base de conocimiento inicial (errores habituales de IT) en la empresa de soporte.masoft.es y enlaza sus
rem tickets con los articulos parecidos. Si es la demo de pruebas (CARGAR_DEMO.bat), la completa como una demo nueva.
rem Se puede repetir sin duplicar nada. Antes: SUBIR_AL_SERVIDOR.bat con la version 0.3.0 o mas.

set "DOMINIO=soporte.masoft.es"
set "IP="
set /p IP=IP publica del VPS [%IP%]: 
echo.
echo Conectando (pedira la contrasena de root)...
ssh -t -o StrictHostKeyChecking=accept-new root@%IP% "cd /opt/masupport/despliegue && docker compose -p masupport exec app python -m scripts.cargar_conocimiento %DOMINIO%"
echo.
pause
