#!/usr/bin/env bash
# Pone la clave PÚBLICA de age de las copias en .env (COPIAS_CLAVE_PUBLICA) y hace una copia de prueba (CLAVE_COPIAS.bat).
# La privada se ha creado en el PC de quien lo lanza y no llega nunca al servidor.
#
#     bash poner_clave_copias.sh age1...
set -euo pipefail
PUB="${1:-}"
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
[[ "$PUB" =~ ^age1[02-9ac-hj-np-z]{58}$ ]] || { echo "Clave pública no válida: $PUB"; exit 1; }
[ -f .env ] || { echo "No hay .env en $DIR: instala primero MASupport (SUBIR_AL_SERVIDOR.bat)"; exit 1; }
ACTUAL="$(grep -E '^COPIAS_CLAVE_PUBLICA=' .env | head -1 | cut -d= -f2- || true)"
if [[ "$ACTUAL" == age1* && "$ACTUAL" != "$PUB" ]]; then
    echo "El servidor ya tenía otra clave: $ACTUAL"
    echo "Las copias hechas hasta hoy solo se pueden abrir con la clave privada ANTIGUA (guárdala hasta que caduquen, 14 días)."
    read -r -p "Escribe CAMBIAR para usar la nueva: " RESP
    [ "$RESP" = "CAMBIAR" ] || { echo "Cancelado: no se ha cambiado nada."; exit 1; }
fi
cp .env ".env.antes_clave_$(date +%Y%m%d_%H%M%S)"
chmod 600 .env.antes_clave_* 2>/dev/null || true
if grep -qE '^COPIAS_CLAVE_PUBLICA=' .env; then
    sed -i "s|^COPIAS_CLAVE_PUBLICA=.*|COPIAS_CLAVE_PUBLICA=$PUB|" .env
else
    printf '\nCOPIAS_CLAVE_PUBLICA=%s\n' "$PUB" >> .env
fi
echo "Clave pública guardada en $DIR/.env"
echo
echo "Copia de prueba (la de cada noche a las 3:30)..."
if bash "$DIR/copias.sh"; then
    echo
    ls -lh /var/backups/masupport | tail -n 4
    echo
    echo "Copias cifradas funcionando."
else
    echo "La copia de prueba ha fallado: mira el mensaje de arriba."
    exit 1
fi
