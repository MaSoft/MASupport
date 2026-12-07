@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title MASupport - subir e instalar en el servidor

rem Empaqueta MASupport (servidor + despliegue), lo sube al VPS por SSH y lanza la instalacion (o la actualizacion).
rem Usa ssh, scp y tar, que ya trae Windows. La contrasena de root se escribe en esta ventana.
rem Si el VPS tiene MADeCa, lo PARA con copia previa de su base de datos (no borra nada): MASupport se queda los
rem puertos 80/443/8443 y MADeCa se vuelve a arrancar detras de su Caddy con despliegue/arrancar_madeca.sh.

rem Dominio BASE del servicio (no de ninguna empresa): ahi esta /plataforma, cada empresa entra por nombre.masupport.es
rem y a el apuntan los CNAME de sus dominios propios. Necesita en su DNS: A masupport.es y A *.masupport.es -> IP del VPS.
set "PLATAFORMA=masupport.es"
echo.
echo === Subir MASupport al servidor (%PLATAFORMA%) ===
echo.
set "IP="
set /p IP=IP publica del VPS [%IP%]: 
set "SEGUIR=s"
nslookup %PLATAFORMA% 8.8.8.8 2>nul | findstr /c:"%IP%" >nul || set "SEGUIR=?"
nslookup comprobar-comodin.%PLATAFORMA% 8.8.8.8 2>nul | findstr /c:"%IP%" >nul || set "SEGUIR=?"
if "%SEGUIR%"=="?" (
  echo.
  echo [AVISO] El DNS de %PLATAFORMA% todavia no apunta a %IP%. En su zona DNS crea dos registros A:
  echo         %PLATAFORMA%      -^>  %IP%
  echo         *.%PLATAFORMA%    -^>  %IP%   ^(comodin: las direcciones de todas las empresas^)
  echo         Sin ellos no podras entrar en /plataforma ni las empresas por su direccion.
  set /p SEGUIR=Continuar de todos modos? [s/N]: 
)
if /i not "%SEGUIR%"=="s" ( echo Cancelado. & pause & exit /b 1 )
set /p CORREO=Correo para los avisos de certificados HTTPS:
if "%CORREO%"=="" ( echo Sin correo. Cancelado. & pause & exit /b 1 )

set "STG=%TEMP%\masupport_paquete"
set "PAQ=%TEMP%\masupport_servidor.tgz"
if exist "%STG%" rd /s /q "%STG%"
mkdir "%STG%"
echo Preparando el paquete...
robocopy "servidor" "%STG%\servidor" /E /NFL /NDL /NJH /NJS /XD __pycache__ .pytest_cache tests almacen /XF *.bak .env >nul
robocopy "despliegue" "%STG%\despliegue" /E /NFL /NDL /NJH /NJS /XF *.bak .env >nul
if exist "%PAQ%" del /q "%PAQ%"
tar -czf "%PAQ%" -C "%STG%" . || ( echo [ERROR] No se pudo crear el paquete. & pause & exit /b 1 )

echo.
echo Subiendo (pedira la contrasena de root)...
scp -o StrictHostKeyChecking=accept-new "%PAQ%" root@%IP%:/root/masupport_servidor.tgz || ( echo [ERROR] No se pudo subir. & pause & exit /b 1 )

echo.
echo Instalando (vuelve a pedir la contrasena; la primera vez tarda unos minutos)...
ssh -t -o StrictHostKeyChecking=accept-new root@%IP% "mkdir -p /opt/masupport && tar --warning=no-unknown-keyword -xzf /root/masupport_servidor.tgz -C /opt/masupport && rm -f /root/masupport_servidor.tgz && find /opt/masupport -name '*.sh' -exec sed -i 's/\r$//' {} + && bash /opt/masupport/despliegue/parar_madeca.sh && bash /opt/masupport/despliegue/instalar.sh %PLATAFORMA% %CORREO%"

rd /s /q "%STG%" 2>nul
del /q "%PAQ%" 2>nul
echo.
echo Plataforma: https://%PLATAFORMA%/plataforma/login
pause
