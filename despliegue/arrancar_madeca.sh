#!/usr/bin/env bash
# Arranca MADeCa (/opt/madeca) DETRÁS del Caddy de MASupport, sin chocar con él:
#   https://DOMINIO        → web de MADeCa
#   https://DOMINIO:8443   → simulador TransCanarias (con su usuario y contraseña)
# Como root:  bash /opt/masupport/despliegue/arrancar_madeca.sh
# Para pararlo otra vez (con copia y sin borrar nada):  bash /opt/masupport/despliegue/parar_madeca.sh
#
# Qué hace:
#   1. Escribe /opt/madeca/docker-compose.override.yml (Compose lo junta solo con el docker-compose.yml): el Caddy
#      propio de MADeCa no arranca y su web y su simulador entran en la red «masoft_proxy» con nombres únicos.
#      No toca ningún otro fichero de MADeCa.
#   2. Escribe despliegue/sitios/madeca.caddy (dominio y contraseña del simulador, leídos de /opt/madeca) y
#      recarga el Caddy de MASupport.
#   3. Arranca MADeCa (sin reconstruir nada).
# Con --solo-preparar hace 1 y 2 y no arranca MADeCa (lo usa parar_madeca.sh).
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Ejecútalo como root"; exit 1; }

DIR_MADECA=/opt/madeca
DIR="$(cd "$(dirname "$0")" && pwd)"
RED=masoft_proxy
SOLO_PREPARAR=0
[ "${1:-}" = "--solo-preparar" ] && SOLO_PREPARAR=1

[ -f "$DIR_MADECA/docker-compose.yml" ] || { echo "[ERROR] No está MADeCa en $DIR_MADECA."; exit 1; }
[ -f "$DIR_MADECA/.env" ] || { echo "[ERROR] Falta $DIR_MADECA/.env (MADeCa sin instalar)."; exit 1; }
DOMINIO="$(sed -n 's/^DOMINIO=//p' "$DIR_MADECA/.env" | tail -1 | tr -d "\"' \r")"
[[ "$DOMINIO" =~ ^[a-z0-9.-]+\.[a-z]{2,}$ ]] || { echo "[ERROR] DOMINIO no válido en $DIR_MADECA/.env: «$DOMINIO»."; exit 1; }

# MADeCa Mini usa también el dominio y no pasa por este Caddy: si está en marcha, no se puede arrancar la completa.
if [ "$SOLO_PREPARAR" = 0 ] && [ -n "$(docker ps -q --filter label=com.docker.compose.project=madeca-mini)" ]; then
  echo "[ERROR] MADeCa Mini está en marcha. Párala antes: bash $DIR/parar_madeca.sh"; exit 1
fi

docker network inspect "$RED" >/dev/null 2>&1 || docker network create --internal "$RED" >/dev/null

cat > "$DIR_MADECA/docker-compose.override.yml" <<'EOF'
# Generado por MASupport (arrancar_madeca.sh). MADeCa convive con MASupport en este VPS: el Caddy de MASupport
# es el único que usa los puertos 80/443/8443 y llega a MADeCa por la red «masoft_proxy». No editar a mano.
services:
  caddy:
    # Solo arranca si se pide expresamente (--profile caddy-propio): en este VPS el Caddy es el de MASupport.
    profiles: ["caddy-propio"]
  app:
    networks:
      default: {}
      masoft_proxy:
        aliases: [madeca-app]
  simulador:
    networks:
      default: {}
      masoft_proxy:
        aliases: [madeca-simulador]
networks:
  masoft_proxy:
    external: true
EOF

mkdir -p "$DIR/sitios"
SITIO="$DIR/sitios/madeca.caddy"
TMP="$(mktemp)"
{
  cat <<EOF
# Generado por arrancar_madeca.sh desde $DIR_MADECA/.env. No editar a mano.
# MADeCa exige HTTPS con TLS 1.2+ (Apartado Tercero.1 de la Resolución BOE-A-2026-12784); Caddy no admite menos.
$DOMINIO {
	encode gzip
	header Strict-Transport-Security "max-age=31536000"
	reverse_proxy madeca-app:8000
	handle_errors {
		@parada expression {err.status_code} in [502, 503, 504]
		respond @parada "MADeCa está parada en este momento. Vuelve a intentarlo más tarde." 503
	}
}
EOF
  if [ -s "$DIR_MADECA/estado/simulador_acceso.caddy" ]; then
    cat <<EOF

# Simulador TransCanarias: mismo certificado, otro puerto, con usuario y contraseña.
$DOMINIO:8443 {
$(cat "$DIR_MADECA/estado/simulador_acceso.caddy")
	encode gzip
	reverse_proxy madeca-simulador:8200
	handle_errors {
		@parada expression {err.status_code} in [502, 503, 504]
		respond @parada "El simulador está parado en este momento." 503
	}
}
EOF
  fi
} > "$TMP"
install -m 644 "$TMP" "$SITIO"
rm -f "$TMP"

# Recargar el Caddy de MASupport si está en marcha (si no, lo leerá al arrancar).
if [ -n "$(docker ps -q --filter label=com.docker.compose.project=masupport --filter label=com.docker.compose.service=caddy)" ]; then
  (cd "$DIR" && docker compose -p masupport exec -T caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile) \
    || { echo "[ERROR] El Caddy de MASupport no acepta la configuración nueva. Revisa $SITIO."; exit 1; }
  CADDY_MASUPPORT=1
else
  CADDY_MASUPPORT=0
fi

[ "$SOLO_PREPARAR" = 1 ] && { echo "MADeCa preparado para ir detrás del Caddy de MASupport (sin arrancarlo)."; exit 0; }

[ "$CADDY_MASUPPORT" = 1 ] || echo "[AVISO] El Caddy de MASupport no está en marcha: MADeCa arrancará pero no se verá desde fuera."
# El Caddy antiguo de MADeCa (si quedó creado) se queda parado.
docker ps -q --filter label=com.docker.compose.project=madeca --filter label=com.docker.compose.service=caddy | xargs -r docker stop >/dev/null
(cd "$DIR_MADECA" && docker compose up -d)
(cd "$DIR_MADECA" && docker compose ps)
echo "MADeCa en marcha: https://$DOMINIO"
[ -s "$DIR_MADECA/estado/simulador_acceso.caddy" ] && echo "Simulador: https://$DOMINIO:8443 (usuario y contraseña en $DIR_MADECA/estado/ACCESO_SIMULADOR.txt)"
