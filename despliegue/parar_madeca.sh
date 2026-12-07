#!/usr/bin/env bash
# Para MADeCa (y MADeCa Mini, si está) en el VPS para que MASupport pueda usar los puertos 80/443/8443.
# NO borra nada: contenedores, volúmenes, imágenes y /opt/madeca se quedan. Se vuelve a arrancar con
# arrancar_madeca.sh (detrás del Caddy de MASupport). Decisión del usuario (16/10/2026): MADeCa convive con
# MASupport en el mismo VPS y normalmente está parada.
#
# Antes de parar guarda una copia de cada base de datos en /root/copia_madeca_FECHA (RGPD art. 32.1.c: poder
# restaurar los datos). Si la base de datos ya estaba parada, copia su volumen tal cual (parada = copia coherente).
# Si no hay MADeCa en el servidor, no hace nada.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Ejecútalo como root"; exit 1; }

# Proyectos de Docker Compose de MADeCa (madeca, madeca-mini...), en marcha o parados.
PROYECTOS="$(docker ps -a --format '{{.Label "com.docker.compose.project"}}' | grep -i madeca | sort -u || true)"
if [ -z "$PROYECTOS" ]; then
  echo "No hay MADeCa en este servidor: nada que parar."
  exit 0
fi

echo "Proyectos de MADeCa en este servidor: $(echo $PROYECTOS)"
echo "Se copiará su base de datos en /root y se pararán. No se borra nada."
read -r -p "¿Continuar? (S/n) " R
[[ "$R" =~ ^[nN]$ ]] && exit 1

FECHA="$(date +%Y%m%d_%H%M)"
COPIA="/root/copia_madeca_$FECHA"
mkdir -p "$COPIA"
chmod 700 "$COPIA"

for P in $PROYECTOS; do
  DB="$(docker ps -a --filter "label=com.docker.compose.project=$P" --filter "label=com.docker.compose.service=db" --format '{{.Names}}' | head -1)"
  if [ -n "$DB" ] && [ "$(docker inspect -f '{{.State.Running}}' "$DB")" = "true" ]; then
    echo "Copia de la base de datos de $P ($DB)..."
    docker exec "$DB" sh -c 'pg_dumpall -U "${POSTGRES_USER:-postgres}"' | gzip > "$COPIA/${P}_bd.sql.gz" \
      || { echo "[ERROR] No se pudo copiar la base de datos de $P. No se para nada."; exit 1; }
  elif [ -n "$DB" ]; then
    VOL="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}' "$DB")"
    if [ -n "$VOL" ]; then
      echo "La base de datos de $P ya estaba parada: copia de su volumen ($VOL)..."
      docker run --rm -v "$VOL":/v:ro -v "$COPIA":/copia alpine:3.20 tar -C /v -czf "/copia/${P}_volumen_bd.tar.gz" . \
        || { echo "[ERROR] No se pudo copiar el volumen de $P. No se para nada."; exit 1; }
    fi
  fi
done
ls -lh "$COPIA"

for P in $PROYECTOS; do
  EN_MARCHA="$(docker ps -q --filter "label=com.docker.compose.project=$P")"
  if [ -n "$EN_MARCHA" ]; then
    echo "Parando $P..."
    # Igual que «docker compose stop»: los contenedores se quedan y, al estar parados a mano, no vuelven a
    # arrancar solos al reiniciar el servidor (restart: unless-stopped).
    docker stop $EN_MARCHA >/dev/null
  else
    echo "$P ya estaba parado."
  fi
done

# Que un «docker compose up -d» en /opt/madeca no vuelva a levantar su propio Caddy y choque con MASupport.
if [ -f /opt/madeca/docker-compose.yml ]; then
  bash "$(cd "$(dirname "$0")" && pwd)/arrancar_madeca.sh" --solo-preparar
fi
echo "MADeCa parado, sin borrar nada. Copia en $COPIA. Para arrancarlo: bash /opt/masupport/despliegue/arrancar_madeca.sh"
