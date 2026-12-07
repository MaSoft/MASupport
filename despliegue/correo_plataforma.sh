#!/usr/bin/env bash
# Configura el correo de la plataforma (SMTP_* de .env): con él salen las invitaciones y avisos de las empresas que aún no
# tienen buzón propio (una empresa recién creada no lo tiene). Pregunta los datos, guarda una copia del .env anterior,
# reinicia la aplicación y envía un correo de prueba; si la prueba falla, deja el .env como estaba.
#
#     bash correo_plataforma.sh        (desde Windows: CORREO_PLATAFORMA.bat)
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
[ -f .env ] || { echo "No hay .env en $DIR: instala primero MASupport (SUBIR_AL_SERVIDOR.bat)"; exit 1; }

actual() { grep -E "^$1=" .env | head -1 | cut -d= -f2- | sed "s/^'\(.*\)'$/\1/" || true; }
preguntar() {  # preguntar VARIABLE "texto" defecto
    local r
    read -r -p "$2 [$3]: " r
    printf -v "$1" '%s' "${r:-$3}"
}

echo "=== Correo de la plataforma MASupport ==="
echo "Datos del buzón con el que saldrán las invitaciones (servidor SMTP de su proveedor de correo, puerto y seguridad)."
echo
ANTES_HOST="$(actual SMTP_HOST)"
preguntar HOST "Servidor SMTP" "${ANTES_HOST:-}"
# Sin correo configurado, el .env de instalar.sh trae «starttls» de serie: la propuesta es ssl/465 (lo más habitual en los buzones de hosting).
DEF_SEG=ssl; [ -n "$ANTES_HOST" ] && DEF_SEG="$(actual SMTP_SEGURIDAD | grep -E '^(ssl|starttls)$' || echo ssl)"
preguntar SEGURIDAD "Seguridad: ssl (puerto 465) o starttls (puerto 587)" "$DEF_SEG"
DEF_PUERTO=465; [ "$SEGURIDAD" = "starttls" ] && DEF_PUERTO=587
[ -n "$ANTES_HOST" ] && [ "$SEGURIDAD" = "$(actual SMTP_SEGURIDAD)" ] && DEF_PUERTO="$(actual SMTP_PUERTO)"
preguntar PUERTO "Puerto" "${DEF_PUERTO:-465}"
preguntar USUARIO "Usuario (normalmente la dirección completa del buzón)" "$(actual SMTP_USUARIO)"
read -r -s -p "Contraseña del buzón (no se ve al escribir; Intro = la que ya había): " CLAVE; echo
[ -n "$CLAVE" ] || CLAVE="$(actual SMTP_CLAVE)"
preguntar REMITENTE "Remitente (dirección que verán; normalmente la misma del usuario)" "${USUARIO}"
preguntar PRUEBA "Enviar la prueba a" "$REMITENTE"

[[ "$HOST" =~ ^[A-Za-z0-9.-]+$ ]] || { echo "Servidor no válido: no se ha cambiado nada."; exit 1; }
[[ "$SEGURIDAD" =~ ^(ssl|starttls)$ ]] || { echo "Seguridad no válida (ssl o starttls): no se ha cambiado nada."; exit 1; }
[[ "$PUERTO" =~ ^[0-9]{2,5}$ ]] || { echo "Puerto no válido: no se ha cambiado nada."; exit 1; }
[[ "$REMITENTE" =~ ^[^@[:space:]]+@[^@[:space:]]+\.[A-Za-z]{2,24}$ ]] || { echo "Remitente no válido: no se ha cambiado nada."; exit 1; }
for v in "$USUARIO" "$CLAVE"; do
    [[ "$v" != *"'"* && "$v" != *$'\n'* ]] || { echo "El usuario y la contraseña no pueden llevar comillas simples ('): no se ha cambiado nada."; exit 1; }
done

COPIA=".env.antes_correo_$(date +%Y%m%d_%H%M%S)"
cp .env "$COPIA"
chmod 600 "$COPIA"
# Se reescriben las líneas SMTP_* sin sed (la contraseña puede llevar | / & \ …); comillas simples = valor literal para Docker.
grep -vE '^SMTP_(HOST|PUERTO|USUARIO|CLAVE|REMITENTE|SEGURIDAD)=' "$COPIA" > .env
{
    echo "SMTP_HOST=$HOST"
    echo "SMTP_PUERTO=$PUERTO"
    echo "SMTP_USUARIO='$USUARIO'"
    echo "SMTP_CLAVE='$CLAVE'"
    echo "SMTP_REMITENTE=$REMITENTE"
    echo "SMTP_SEGURIDAD=$SEGURIDAD"
} >> .env
chmod 600 .env

recrear() {
    docker compose -p masupport up -d app trabajos >/dev/null
    for _ in $(seq 1 30); do
        docker compose -p masupport exec -T app python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/salud', timeout=3)" >/dev/null 2>&1 && return 0
        sleep 2
    done
    echo "La aplicación tarda en arrancar: revisa con «docker compose -p masupport ps»."
}
echo
echo "Reiniciando la aplicación con el correo nuevo..."
recrear
echo "Enviando el correo de prueba..."
if docker compose -p masupport exec -T app python -m scripts.probar_correo "$PRUEBA"; then
    echo
    echo "Correo de la plataforma configurado. Copia del .env anterior: $DIR/$COPIA"
else
    echo
    echo "La prueba ha fallado: se deja el .env como estaba. Revisa los datos y vuelve a lanzarlo."
    cp "$COPIA" .env
    chmod 600 .env
    recrear
    exit 1
fi
