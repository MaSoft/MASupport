#!/usr/bin/env bash
# Retira MADeCa (entorno de PRUEBAS) del VPS para dejar sitio a MASupport. Decisión del usuario (16/10/2026):
# «El de madeca es de pruebas no de producción se borra y se usa el nuevo proyecto».
# Antes de borrar guarda una copia completa (base de datos, volúmenes y la carpeta /opt/madeca) en /root.
# Pide confirmación escrita. Si MADeCa no está instalado, no hace nada.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Ejecútalo como root"; exit 1; }
DIR_MADECA=/opt/madeca
if [ ! -d "$DIR_MADECA" ] && ! docker ps -a --format '{{.Names}}' | grep -qi madeca; then
  echo "No hay MADeCa en este servidor: nada que retirar."
  exit 0
fi
FECHA="$(date +%Y%m%d_%H%M)"
COPIA="/root/copia_madeca_$FECHA"
echo "Se guardará una copia de MADeCa en $COPIA y después se BORRARÁN sus contenedores, volúmenes y $DIR_MADECA."
read -r -p "Escribe BORRAR MADECA para continuar: " R
[ "$R" = "BORRAR MADECA" ] || exit 1
mkdir -p "$COPIA"
chmod 700 "$COPIA"
cd "$DIR_MADECA" 2>/dev/null || true
PROYECTO="$(docker compose ls --format json 2>/dev/null | python3 -c "import json,sys; d=json.load(sys.stdin); print(next((x['Name'] for x in d if 'madeca' in x['Name'].lower()), ''))" 2>/dev/null || true)"
DB="$(docker ps --format '{{.Names}}' | grep -i madeca | grep -i db | head -1 || true)"
if [ -n "$DB" ]; then
  echo "Copia de la base de datos ($DB)..."
  docker exec "$DB" sh -c 'pg_dumpall -U "${POSTGRES_USER:-postgres}"' > "$COPIA/madeca_bd.sql" || echo "AVISO: no se pudo copiar la base de datos"
fi
for v in $(docker volume ls --format '{{.Name}}' | grep -i madeca || true); do
  echo "Copia del volumen $v..."
  docker run --rm -v "$v":/v:ro -v "$COPIA":/copia alpine:3.20 tar -C /v -czf "/copia/volumen_$v.tar.gz" .
done
[ -d "$DIR_MADECA" ] && tar -C "$(dirname "$DIR_MADECA")" -czf "$COPIA/opt_madeca.tar.gz" "$(basename "$DIR_MADECA")"
ls -lh "$COPIA"
echo "Copia hecha. Retirando MADeCa..."
if [ -n "$PROYECTO" ]; then
  docker compose -p "$PROYECTO" down -v --remove-orphans || true
elif [ -f "$DIR_MADECA/docker-compose.yml" ]; then
  (cd "$DIR_MADECA" && docker compose down -v --remove-orphans) || true
fi
for c in $(docker ps -a --format '{{.Names}}' | grep -i madeca || true); do docker rm -f "$c"; done
for v in $(docker volume ls --format '{{.Name}}' | grep -i madeca || true); do docker volume rm "$v"; done
rm -rf "$DIR_MADECA"
ufw delete allow 8443/tcp >/dev/null 2>&1 || true
rm -f /etc/cron.d/madeca* 2>/dev/null || true
echo "MADeCa retirado. Copia en $COPIA (bórrala cuando ya no la necesites)."
