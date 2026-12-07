@echo off
chcp 65001 >nul
setlocal
title MASupport - cargar la demostracion

rem Carga o recarga la demostracion en el servidor (0.21.0). Pregunta, por orden:
rem   1. La empresa: una de las que ya hay (se carga la demo de su tipo, multiempresa o IT interno) o una NUEVA (nombre,
rem      direccion de acceso de una palabra y tipo). La nueva entra al momento por palabra.masupport.es (0.22.1).
rem   2. Si se borran tambien las cuentas de acceso. Por defecto NO: siguen con su contrasena y su doble factor.
rem   3. El nombre de la empresa para confirmar.
rem Borra los datos de esa empresa (conserva ajustes, logotipo, numeracion, dominios, buzones y Microsoft) y la llena con la
rem demo completa y diez dias de actividad. Antes hace la copia cifrada. Las contrasenas nuevas salen al final.
rem Antes: SUBIR_AL_SERVIDOR.bat con la version 0.21.0 o posterior.

set "IP="
set /p IP=IP publica del VPS [%IP%]: 
echo.
echo Conectando (pedira la contrasena de root)...
ssh -t -o StrictHostKeyChecking=accept-new root@%IP% "bash /opt/masupport/despliegue/cargar_demo.sh"
echo.
echo Copia las contrasenas de arriba antes de cerrar esta ventana.
pause
