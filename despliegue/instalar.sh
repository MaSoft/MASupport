#!/usr/bin/env bash
# Instalación o actualización de MASupport en un VPS Ubuntu. Como root, en el servidor:
#
#     bash /opt/masupport/despliegue/instalar.sh masupport.es correo@masoft.es
#
# Es repetible: al relanzarlo actualiza la aplicación y conserva .env (claves), la base de datos y los archivos.
set -euo pipefail

PLATAFORMA="${1:-}"
ACME="${2:-}"
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

paso() { printf '\n\033[1;34m== %s\033[0m\n' "$*"; }
aviso() { printf '\033[1;33m[AVISO] %s\033[0m\n' "$*"; }
error() { printf '\033[1;31m[ERROR] %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || error "Ejecútalo como root (o con sudo)."
[[ "$PLATAFORMA" =~ ^[a-z0-9.-]+\.[a-z]{2,}$ ]] || error "Indica el dominio base del servicio: bash instalar.sh masupport.es correo@masoft.es"
[[ "$ACME" =~ ^[^@[:space:]]+@[^@[:space:]]+$ ]] || error "Indica un correo para los avisos de certificados HTTPS (Let's Encrypt)."

paso "1/7 Paquetes del sistema (Docker, cortafuegos, cifrado de copias)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq ufw curl ca-certificates age unattended-upgrades >/dev/null
# Docker solo si falta: en el VPS ya lo puso MADeCa, y docker.io choca con docker-ce si viene del repositorio oficial.
if docker compose version >/dev/null 2>&1; then
  echo "Docker ya instalado: $(docker --version)"
else
  apt-get install -y -qq docker.io docker-compose-v2 >/dev/null
fi
systemctl enable --now docker >/dev/null
# Parches de seguridad del sistema automáticos (RGPD art. 32: mantener el sistema al día).
dpkg-reconfigure -f noninteractive unattended-upgrades >/dev/null 2>&1 || true

paso "2/7 Memoria de intercambio (2 GB)"
if ! swapon --show | grep -q .; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

paso "3/7 Cortafuegos: solo SSH y web (80/443)"
# SSH abierto antes de activar el cortafuegos, en el puerto donde escucha de verdad (si no, te quedas fuera).
ufw allow OpenSSH >/dev/null 2>&1 || ufw allow 22/tcp >/dev/null
for p in $(ss -ltnpH 2>/dev/null | awk '/"sshd"/ {n=split($4,a,":"); print a[n]}' | sort -u); do
  ufw allow "$p/tcp" >/dev/null
done
ufw allow 80/tcp >/dev/null
ufw allow 443/tcp >/dev/null
ufw --force enable >/dev/null
ufw status | sed -n '1,10p'

paso "4/7 Comprobación del dominio de la plataforma"
# Sin «|| true», un dominio que aún no existe cortaba aquí el instalador sin decir nada (set -e + pipefail).
IP_DOMINIO="$(getent ahostsv4 "$PLATAFORMA" | awk 'NR==1{print $1}' || true)"
IP_SERVIDOR="$(curl -4 -s --max-time 8 https://api.ipify.org || true)"
echo "$PLATAFORMA apunta a: ${IP_DOMINIO:-(sin resolver)} · IP de este servidor: ${IP_SERVIDOR:-(desconocida)}"
if [ -z "$IP_DOMINIO" ] || { [ -n "$IP_SERVIDOR" ] && [ "$IP_DOMINIO" != "$IP_SERVIDOR" ]; }; then
  aviso "El registro A de $PLATAFORMA aún no apunta aquí: sin eso no habrá certificado HTTPS."
  read -r -p "¿Continuar de todos modos? (s/N) " R
  [[ "$R" =~ ^[sS]$ ]] || exit 1
fi

paso "5/7 Claves (.env)"
nueva() { python3 -c "import secrets; print(secrets.token_urlsafe(48))" 2>/dev/null || openssl rand -base64 48 | tr -d '/+=\n'; }
if [ ! -f .env ]; then
  umask 077
  cat > .env <<EOF
# MASupport — claves del servidor. NO compartir ni subir a ningún sitio. Copia de seguridad: en lugar seguro, fuera del servidor.
PLATAFORMA_HOST=$PLATAFORMA
ACME_EMAIL=$ACME
POSTGRES_PASSWORD=$(nueva)
MASUPPORT_OWNER_PASSWORD=$(nueva)
MASUPPORT_APP_PASSWORD=$(nueva)
APP_SECRET_KEY=$(nueva)
JWT_SECRET_KEY=$(nueva)
# Correo de la plataforma (invitaciones de empresas sin buzón propio). Opcional.
SMTP_HOST=
SMTP_PUERTO=587
SMTP_USUARIO=
SMTP_CLAVE=
SMTP_REMITENTE=
SMTP_SEGURIDAD=starttls
# Clave PÚBLICA de age para cifrar las copias (la privada se guarda FUERA del servidor). Ver GUIA_SERVIDOR.html.
COPIAS_CLAVE_PUBLICA=
EOF
  echo "Creado .env con claves aleatorias nuevas."
  aviso "APP_SECRET_KEY descifra las contraseñas de buzones guardadas: si se pierde, hay que volver a escribirlas. Guarda una copia de .env en lugar seguro."
else
  sed -i "s|^PLATAFORMA_HOST=.*|PLATAFORMA_HOST=$PLATAFORMA|; s|^ACME_EMAIL=.*|ACME_EMAIL=$ACME|" .env
  echo "Se conserva el .env existente."
fi
chmod 600 .env
chmod +x postgres-init/*.sh copias.sh restaurar.sh 2>/dev/null || true

paso "6/7 Construir y arrancar"
# Red compartida con MADeCa (ver arrancar_madeca.sh). Sin salida a internet.
docker network inspect masoft_proxy >/dev/null 2>&1 || docker network create --internal masoft_proxy >/dev/null
mkdir -p sitios
docker compose -p masupport build --pull
docker compose -p masupport up -d
echo "Esperando a que arranque..."
for i in $(seq 1 60); do
  if docker compose -p masupport exec -T app python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/salud', timeout=3)" >/dev/null 2>&1; then
    echo "MASupport en marcha."; break
  fi
  sleep 3
done
docker compose -p masupport ps

paso "7/7 Copias de seguridad diarias (03:30)"
cat > /etc/cron.d/masupport-copias <<EOF
30 3 * * * root bash $DIR/copias.sh >> /var/log/masupport-copias.log 2>&1
EOF
chmod 644 /etc/cron.d/masupport-copias
grep -q '^COPIAS_CLAVE_PUBLICA=age1' .env || aviso "Falta COPIAS_CLAVE_PUBLICA en .env: sin ella las copias NO se hacen (no se guardan sin cifrar). Lanza CLAVE_COPIAS.bat en tu PC."

echo
echo "Listo. Plataforma: https://$PLATAFORMA/plataforma/login"
if ! docker compose -p masupport exec -T app python -c "
from sqlalchemy import select, func
from app.bd import nueva_sesion
from app.modelos import SuperAdmin
import sys
with nueva_sesion() as db: sys.exit(0 if db.execute(select(func.count()).select_from(SuperAdmin)).scalar() else 1)" >/dev/null 2>&1; then
  echo
  echo "Crea ahora el superadministrador (correo, nombre y contraseña; mostrará la clave del doble factor):"
  docker compose -p masupport exec app python -m scripts.crear_superadmin
else
  echo "Ya hay superadministrador. Si perdiste su clave del doble factor: CREAR_SUPERADMIN.bat (desde el PC)."
fi
