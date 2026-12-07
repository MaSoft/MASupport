@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title MASupport - clave de las copias cifradas

rem Crea en ESTE PC el par de claves de age de las copias (0.21.3): la PRIVADA se queda en el archivo que elijas y no
rem sale de aqui; la PUBLICA se pone en el servidor (COPIAS_CLAVE_PUBLICA) y se hace una copia de prueba.
rem Sin la clave privada no se puede restaurar ninguna copia: guardala en sitio seguro y una segunda copia fuera de este PC.
rem Necesita Python en este PC y MASupport 0.21.3 o posterior ya subido (SUBIR_AL_SERVIDOR.bat).

set "PY="
where py >nul 2>&1 && set "PY=py -3"
if not defined PY ( where python >nul 2>&1 && set "PY=python" )
if not defined PY ( echo [ERROR] No se encuentra Python en este PC. & pause & exit /b 1 )
%PY% "herramientas\clave_copias.py" --comprobar >nul || ( echo [ERROR] La comprobacion de la clave ha fallado. & pause & exit /b 1 )

echo.
echo === Clave de las copias cifradas de MASupport ===
echo.
set "CLAVE=%USERPROFILE%\Documents\MASupport_clave_copias_PRIVADA.txt"
set /p CLAVE=Archivo donde guardar la clave PRIVADA [%CLAVE%]:
if exist "%CLAVE%" (
    echo.
    echo [AVISO] Ya existe "%CLAVE%". No se sobrescribe: puede ser la clave de copias anteriores.
    echo Elige otro nombre o mueve ese archivo antes.
    pause & exit /b 1
)
set "PUB="
for /f "usebackq delims=" %%k in (`%PY% "herramientas\clave_copias.py" "%CLAVE%"`) do set "PUB=%%k"
if not defined PUB ( echo [ERROR] No se pudo crear la clave. & pause & exit /b 1 )
echo.
echo Clave PRIVADA guardada en: %CLAVE%
echo Clave PUBLICA: %PUB%
echo.
echo IMPORTANTE: guarda una segunda copia del archivo de la clave privada fuera de este PC (USB, gestor de contrasenas...).
echo.

set "IP="
set /p IP=IP publica del VPS [%IP%]:
echo.
echo Conectando (pedira la contrasena de root)...
ssh -t -o StrictHostKeyChecking=accept-new root@%IP% "test -f /opt/masupport/despliegue/poner_clave_copias.sh || { echo 'Falta poner_clave_copias.sh: sube antes la 0.21.3 con SUBIR_AL_SERVIDOR.bat'; exit 1; }; sed -i 's/\r$//' /opt/masupport/despliegue/poner_clave_copias.sh && bash /opt/masupport/despliegue/poner_clave_copias.sh %PUB%"
if errorlevel 1 (
    echo.
    echo [AVISO] No se ha terminado en el servidor. La clave privada sigue en "%CLAVE%":
    echo vuelve a lanzar este .bat con OTRO nombre de archivo, o pon a mano en el servidor COPIAS_CLAVE_PUBLICA=%PUB%
)
echo.
pause
