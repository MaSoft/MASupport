#!/usr/bin/env bash
# Carga (o recarga) la demostración de MASupport: pregunta la empresa (una existente o una nueva, multiempresa o IT interno)
# y si se borran también las cuentas de acceso (por defecto NO). Uso: bash cargar_demo.sh   (desde Windows: CARGAR_DEMO.bat)
# Antes de tocar nada hace la copia cifrada de siempre (copias.sh). Se ejecuta en el servicio «migrar», el único con la
# conexión del propietario de las tablas, con el almacén de archivos montado.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

echo "Copia de seguridad cifrada antes de cargar la demo..."
if ! bash ./copias.sh; then
  echo
  echo "No se ha podido hacer la copia cifrada (¿falta COPIAS_CLAVE_PUBLICA en .env?)."
  read -r -p "Escribe SIN COPIA para seguir igualmente (cualquier otra cosa cancela): " r
  [ "$r" = "SIN COPIA" ] || { echo "Cancelado: no se ha tocado nada."; exit 1; }
fi

docker compose -p masupport run --rm -v masupport_almacen:/app/almacen migrar python -m scripts.cargar_demo
