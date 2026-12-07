#!/usr/bin/env bash
# Reinicia el entorno de pruebas de una empresa (borra sus datos, conserva su configuración y la vuelve a llenar).
# Uso: bash reiniciar_demo.sh soporte.masoft.es   (desde Windows: REINICIAR_DEMO.bat)
# Antes de borrar hace la copia cifrada de siempre (copias.sh). Se ejecuta en el servicio «migrar», el único con la
# conexión del propietario de las tablas, con el almacén de archivos montado.
set -euo pipefail
DOMINIO="${1:?Uso: reiniciar_demo.sh DOMINIO}"
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

echo "Copia de seguridad cifrada antes de borrar..."
if ! bash ./copias.sh; then
  echo
  echo "No se ha podido hacer la copia cifrada (¿falta COPIAS_CLAVE_PUBLICA en .env?)."
  read -r -p "Escribe SIN COPIA para seguir igualmente (cualquier otra cosa cancela): " r
  [ "$r" = "SIN COPIA" ] || { echo "Cancelado: no se ha borrado nada."; exit 1; }
fi

docker compose -p masupport run --rm -v masupport_almacen:/app/almacen migrar python -m scripts.reiniciar_demo "$DOMINIO"
