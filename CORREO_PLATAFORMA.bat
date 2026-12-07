@echo off
chcp 65001 >nul
setlocal
title MASupport - correo de la plataforma

rem Configura en el servidor el correo de la plataforma (SMTP_* de .env, 0.22.1): con el salen las invitaciones y avisos
rem de las empresas que aun no tienen buzon propio (una empresa recien creada no lo tiene). Pregunta en el servidor el
rem servidor SMTP, la seguridad, el puerto, el usuario, la contrasena (no se ve al escribir) y el remitente, reinicia la
rem aplicacion y envia un correo de prueba. Si la prueba falla, deja todo como estaba.
rem Antes: SUBIR_AL_SERVIDOR.bat con la version 0.22.1 o posterior.

set "IP="
set /p IP=IP publica del VPS [%IP%]:
echo.
echo Conectando (pedira la contrasena de root)...
ssh -t -o StrictHostKeyChecking=accept-new root@%IP% "test -f /opt/masupport/despliegue/correo_plataforma.sh || { echo 'Falta correo_plataforma.sh: sube antes la 0.22.1 con SUBIR_AL_SERVIDOR.bat'; exit 1; }; sed -i 's/\r$//' /opt/masupport/despliegue/correo_plataforma.sh && bash /opt/masupport/despliegue/correo_plataforma.sh"
echo.
pause
