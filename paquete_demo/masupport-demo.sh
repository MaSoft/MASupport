#!/usr/bin/env bash
# MASupport — Demostración. Añadido APARTE: no forma parte de la instalación y no se instala con ella.
# Carga (o recarga) una empresa de demostración, con su equipo, clientes, tickets y diez días de actividad, en un
# MASupport YA INSTALADO con masupport.sh (Linux, o Windows con CARGAR_DEMO_EN_WINDOWS.bat).
#
#   sudo ./masupport-demo.sh cargar
#
# Pregunta, por orden:
#   1. Dominio de los correos de las personas de la demo (pruebaN@dominio). Por defecto example.com, que no existe:
#      no sale ningún correo hacia nadie. Pon el tuyo si tienes buzones prueba0..16 para ver llegar los avisos.
#   2. La empresa: una de las que ya hay o una NUEVA (nombre, dirección de acceso de una palabra y tipo:
#      multiempresa o IT interno).
#   3. Si se borran también las cuentas de acceso de esa empresa (por defecto NO).
#   4. El nombre de la empresa para confirmar (en una nueva no hace falta).
# Antes de tocar nada hace la copia de seguridad completa (masupport.sh copia). Las contraseñas salen al final.
# La demo NO se queda instalada: los scripts se usan desde esta carpeta solo mientras se carga.
# Para quitarla después: borrar esa empresa desde /plataforma.
#
# MASupport es un programa de Masoft.es (https://masoft.es).
set -euo pipefail

DESTINO=/opt/masupport
PROYECTO=masupport
DIR="$(cd "$(dirname "$0")" && pwd)"
VERSION="$(cat "$DIR/VERSION")"

ok()    { printf '\033[1;32m%s\033[0m\n' "$*"; }
error() { printf '\033[1;31m[ERROR] %s\033[0m\n' "$*" >&2; exit 1; }
uso()   { sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'; }

dc() {
  local ficheros=(-f "$DESTINO/docker-compose.yml")
  [ -f "$DESTINO/docker-compose.override.yml" ] && ficheros+=(-f "$DESTINO/docker-compose.override.yml")
  docker compose -p "$PROYECTO" --project-directory "$DESTINO" "${ficheros[@]}" "$@"
}

cargar() {
  [ "$(id -u)" -eq 0 ] || error "Ejecútalo como root: sudo ./masupport-demo.sh cargar"
  [ -f "$DESTINO/.env" ] && [ -x "$DESTINO/masupport.sh" ] \
    || error "MASupport no está instalado en $DESTINO. Primero la instalación (masupport.sh instalar)."
  local instalada; instalada="$(cat "$DESTINO/VERSION" 2>/dev/null || true)"
  # La demo escribe directamente en la base de datos: tiene que ser de la MISMA versión que lo instalado.
  [ "$instalada" = "$VERSION" ] \
    || error "Esta demo es de la versión $VERSION y la instalada es la ${instalada:-desconocida}. Usa masupport-demo-${instalada:-X}.tar.gz."
  (cd "$DIR/scripts" && sha256sum -c --quiet ../SHA256SUMS) || error "Los ficheros de la demo están dañados (SHA256SUMS)."

  local dominio
  # Sin entrada (fin de fichero) read falla: se avisa en vez de terminar en silencio por «set -e».
  read -r -p "Dominio de los correos de las personas de la demo (pruebaN@dominio) [example.com]: " dominio \
    || error "No se ha recibido ninguna respuesta: cancelado, no se ha tocado nada."
  dominio="${dominio%$'\r'}"   # respuestas escritas en Windows (CRLF)
  dominio="${dominio:-example.com}"
  [[ "$dominio" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,}$ ]] || error "Dominio no válido: $dominio"

  echo
  echo "Copia de seguridad completa antes de cargar la demo..."
  # </dev/null: la copia (docker compose exec/run) no debe comerse lo que se escriba para las preguntas de después.
  "$DESTINO/masupport.sh" copia </dev/null || error "No se ha podido hacer la copia de seguridad: no se ha tocado nada."

  # Los scripts de la demo se montan solo para esta ejecución en el servicio «migrar» (el único con la conexión del
  # propietario de las tablas), con el almacén de archivos. La imagen instalada no cambia.
  local montajes=() f
  for f in "$DIR"/scripts/*.py; do montajes+=(-v "$f:/app/scripts/$(basename "$f"):ro"); done
  local tty=(); [ -t 0 ] || tty=(-T)
  echo
  dc run --rm "${tty[@]}" -e "DEMO_DOMINIO_CORREO=$dominio" -v "${PROYECTO}_almacen:/app/almacen" "${montajes[@]}" \
    migrar python -m scripts.cargar_demo
  echo
  ok "Demo cargada. Copia las contraseñas de arriba antes de cerrar."
}

case "${1:-}" in
  cargar) cargar ;;
  *) uso; exit 1 ;;
esac
