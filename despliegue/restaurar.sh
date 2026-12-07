#!/usr/bin/env bash
# Restaurar una copia cifrada. Necesita la clave PRIVADA de age (el archivo que se guarda fuera del servidor):
#
#     bash restaurar.sh /ruta/clave_privada_age.txt 20261016_0330
#
# SUSTITUYE la base de datos y los archivos actuales por los de la copia. Pide confirmación escrita.
set -euo pipefail
CLAVE="${1:-}"
FECHA="${2:-}"
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
ORIGEN=/var/backups/masupport
[ -f "$CLAVE" ] || { echo "Indica el archivo de la clave privada de age"; exit 1; }
[ -f "$ORIGEN/masupport_bd_$FECHA.dump.age" ] || { echo "No existe la copia $FECHA en $ORIGEN"; ls "$ORIGEN" | sed -n '1,40p'; exit 1; }
echo "Se van a SUSTITUIR los datos actuales de MASupport por la copia $FECHA."
read -r -p "Escribe RESTAURAR para continuar: " R
[ "$R" = "RESTAURAR" ] || exit 1
docker compose -p masupport stop app trabajos
age -d -i "$CLAVE" "$ORIGEN/masupport_bd_$FECHA.dump.age" | docker compose -p masupport exec -T db pg_restore -U postgres -d masupport --clean --if-exists --no-owner --role=masupport_owner
docker compose -p masupport exec -T db psql -U postgres -d masupport -c "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO masupport_app; GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO masupport_app;"
age -d -i "$CLAVE" "$ORIGEN/masupport_archivos_$FECHA.tar.gz.age" | docker run --rm -i -v masupport_almacen:/almacen alpine:3.20 sh -c "rm -rf /almacen/* && tar -C /almacen -xzf -"
docker compose -p masupport up -d
echo "Copia $FECHA restaurada."
