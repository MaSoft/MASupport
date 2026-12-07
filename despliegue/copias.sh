#!/usr/bin/env bash
# Copia diaria CIFRADA de MASupport (base de datos + archivos). RGPD art. 32.1.c: poder restaurar rápido.
# Se cifra con la clave PÚBLICA de age (COPIAS_CLAVE_PUBLICA en .env); la privada está fuera del servidor, así que
# quien entre en el servidor no puede leer las copias. Se guardan 14 días en /var/backups/masupport.
# Copia fuera del servidor (recomendado): COPIAS_RCLONE_DESTINO en .env (p. ej. «onedrive:MASupport»), si rclone está configurado.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
# shellcheck disable=SC1091
set -a; . ./.env; set +a
DESTINO=/var/backups/masupport
DIAS=14
[[ "${COPIAS_CLAVE_PUBLICA:-}" == age1* ]] || { echo "$(date '+%F %T') Sin COPIAS_CLAVE_PUBLICA: no se hace la copia (nunca sin cifrar)."; exit 1; }
mkdir -p "$DESTINO"
chmod 700 "$DESTINO"
FECHA="$(date +%Y%m%d_%H%M)"
umask 077
docker compose -p masupport exec -T db pg_dump -U postgres -d masupport -Fc | age -r "$COPIAS_CLAVE_PUBLICA" > "$DESTINO/masupport_bd_$FECHA.dump.age"
docker run --rm -v masupport_almacen:/almacen:ro alpine:3.20 tar -C /almacen -czf - . | age -r "$COPIAS_CLAVE_PUBLICA" > "$DESTINO/masupport_archivos_$FECHA.tar.gz.age"
cp .env "$DESTINO/.env_$FECHA.tmp" && age -r "$COPIAS_CLAVE_PUBLICA" -o "$DESTINO/masupport_env_$FECHA.age" "$DESTINO/.env_$FECHA.tmp" && rm -f "$DESTINO/.env_$FECHA.tmp"
# Comprobación: la copia de la base de datos no está vacía.
[ "$(stat -c %s "$DESTINO/masupport_bd_$FECHA.dump.age")" -gt 1000 ] || { echo "$(date '+%F %T') ERROR: copia de base de datos demasiado pequeña"; exit 1; }
find "$DESTINO" -name 'masupport_*' -mtime +"$DIAS" -delete
if [ -n "${COPIAS_RCLONE_DESTINO:-}" ] && command -v rclone >/dev/null; then
  rclone copy "$DESTINO" "$COPIAS_RCLONE_DESTINO" --include "masupport_*_$FECHA*" || echo "$(date '+%F %T') AVISO: no se pudo subir la copia fuera del servidor"
fi
echo "$(date '+%F %T') Copia correcta: $FECHA"
