#!/usr/bin/env bash
# MASupport — instalación y mantenimiento con Docker en cualquier Linux x86_64
# (Ubuntu, Debian, Rocky/Alma/RHEL, Fedora, openSUSE...), en un servidor
# propio, un VPS, una máquina virtual o Windows (WSL2, con
# INSTALAR_EN_WINDOWS.bat). Funciona también sin internet.
#
#   sudo ./masupport.sh instalar          Instala y deja MASupport en marcha (pregunta los datos)
#   sudo ./masupport.sh actualizar        Desde el paquete de una versión nueva: copia de seguridad + actualización
#   sudo ./masupport.sh estado            Versión, servicios y dirección
#   sudo ./masupport.sh superadmin        Crear el superadministrador o renovar su contraseña y doble factor
#   sudo ./masupport.sh certificado CERT CLAVE   Cambiar el certificado propio (PEM)
#   sudo ./masupport.sh copia             Copia de seguridad completa en /opt/masupport/copias (cifrada con age si hay clave)
#   sudo ./masupport.sh restaurar FICHERO [CLAVE_AGE]   Restaura una copia (sustituye los datos actuales)
#   sudo ./masupport.sh parar | arrancar | reiniciar
#   sudo ./masupport.sh registros [servicio]
#   sudo ./masupport.sh desinstalar
#
# Acceso (--acceso):
#   publico   Dominio que llega desde internet: certificados de Let's Encrypt automáticos para la plataforma y
#             para el dominio de cada empresa de soporte (por defecto)
#   propio    Certificado propio (mejor comodín: *.soporte.miempresa.es): --cert y --clave en PEM
#   proxy     Ya hay un proxy HTTPS (nginx, IIS, Traefik...): MASupport escucha en HTTP en --puerto-app
#   prueba    Certificado interno de prueba (red local)
#
# Instalación desatendida (todas las respuestas como opciones):
#   sudo ./masupport.sh instalar --acepto-condiciones --acceso publico \
#       --dominio soporte.miempresa.es --correo it@miempresa.es
# Otras opciones: --cert FICHERO --clave FICHERO (acceso propio) · --puerto-app N
#   [--ip-app IP] (acceso proxy) · --puerto-http N --puerto-https N (si 80/443
#   están ocupados) · --sin-internet (no descarga nada: todo sale del paquete) · --si
# El superadministrador se crea al final (pregunta correo, nombre y contraseña); sin consola: masupport.sh superadmin.
#
# MASupport es un programa de Masoft.es (https://masoft.es), software libre y
# gratuito con licencia MIT: ver LICENCIA.txt.
set -euo pipefail

# --------------------------------------------------------------- producto
APP="MASupport"
DESTINO=/opt/masupport
PROYECTO=masupport
IMAGEN=masupport-app
COMPROBAR_IMAGEN="from app.version import VERSION; assert VERSION == '%s'"
# -------------------------------------------------------------------------

PAQUETE="$(cd "$(dirname "$0")" && pwd)"

# En «actualizar» no se muestra la numeración de los pasos de la instalación.
# En «actualizar» no se muestra la numeración de los pasos de la instalación.
paso()  { local t="$*"; [ "${ACTUALIZANDO:-0}" = "1" ] && t="${t#[0-9]/9 }"; printf '\n\033[1;34m== %s\033[0m\n' "$t"; }

ok()    { printf '\033[1;32m%s\033[0m\n' "$*"; }

aviso() { printf '\033[1;33m[AVISO] %s\033[0m\n' "$*"; }

error() { printf '\033[1;31m[ERROR] %s\033[0m\n' "$*" >&2; exit 1; }

PROGRESO='^ ?(Image|Network|Volume|Container) [^ ]+ +(Pulling|Pulled|Creating|Created|Starting|Started|Waiting|Healthy|Running|Recreate|Recreated|Stopping|Stopped|Removing|Removed|Restarting|Exited)[[:space:]]*$|^INFO  \[alembic\.'
dc() {
  local rc=0 ficheros=(-f "$DESTINO/docker-compose.yml")
  [ -f "$DESTINO/docker-compose.override.yml" ] && ficheros+=(-f "$DESTINO/docker-compose.override.yml")
  { docker compose -p "$PROYECTO" --project-directory "$DESTINO" "${ficheros[@]}" "$@" 2>&1 1>&3 3>&- \
      | { grep -v -E "$PROGRESO" || true; } >&2 \
      || rc=$?; } 3>&1
  return "$rc"
}

requiere_root() { [ "$(id -u)" -eq 0 ] || error "Ejecútalo como root: sudo ./masupport.sh $*"; }

requiere_instalado() { [ -f "$DESTINO/.env" ] || error "$APP no está instalado en $DESTINO (sudo ./masupport.sh instalar)."; }

valor_env() { grep -m1 "^$1=" "$DESTINO/.env" | cut -d= -f2- || true; }  # vacía si falta (set -e)
poner_env() {  # poner_env CLAVE VALOR (la añade si no está)
  if grep -q "^$1=" "$DESTINO/.env"; then sed -i "s|^$1=.*|$1=$2|" "$DESTINO/.env"; else printf '%s=%s\n' "$1" "$2" >> "$DESTINO/.env"; fi
}

poner_env() {  # poner_env CLAVE VALOR (la añade si no está)
  if grep -q "^$1=" "$DESTINO/.env"; then sed -i "s|^$1=.*|$1=$2|" "$DESTINO/.env"; else printf '%s=%s\n' "$1" "$2" >> "$DESTINO/.env"; fi
}

preguntar() {  # preguntar VARIABLE "Texto" [valor por defecto]
  local var="$1" texto="$2" defecto="${3:-}" r
  if [ -n "${!var:-}" ]; then return; fi
  if [ ! -t 0 ]; then
    # Desatendido: si hay valor por defecto se usa (y se dice); si no, falta la opción.
    [ -n "$defecto" ] || error "Falta $texto (opción en modo desatendido)."
    echo "$texto: $defecto (por defecto)"
    printf -v "$var" '%s' "$defecto"; return
  fi
  if [ -n "$defecto" ]; then read -r -p "$texto [$defecto]: " r; r="${r:-$defecto}"
  else read -r -p "$texto: " r; fi
  printf -v "$var" '%s' "$r"
}

# Pide una dirección (opciones de curl: -k, --resolve dominio:puerto:IP). Sin curl (sistemas mínimos sin internet)
# lo hace el Python de la imagen de la aplicación, en la red del equipo.
pedir_url() {
  local url="$1"; shift
  if command -v curl >/dev/null; then curl -fsS --max-time 5 "$@" "$url" >/dev/null 2>&1; return; fi
  local inseguro=0 hosts=() a
  while [ $# -gt 0 ]; do
    case "$1" in -k) inseguro=1 ;; --resolve) a="$2"; hosts+=(--add-host "${a%%:*}:${a##*:}"); shift ;; esac
    shift
  done
  docker run --rm --network host "${hosts[@]}" --entrypoint python "$IMAGEN:$(cat "$DESTINO/VERSION" 2>/dev/null || cat "$PAQUETE/VERSION")" -c "
import ssl, sys, urllib.request
c = ssl._create_unverified_context() if $inseguro else ssl.create_default_context()
urllib.request.urlopen(sys.argv[1], timeout=5, context=c)" "$url" >/dev/null 2>&1
}

esperar_salud() {
  local url="$1" extra=("${@:2}")
  for _ in $(seq 1 60); do
    pedir_url "$url" "${extra[@]}" && return 0
    sleep 3
  done
  return 1
}

hay_internet() {
  [ "${SIN_INTERNET:-0}" = "1" ] && return 1
  command -v curl >/dev/null || return 1
  curl -fsS --max-time 6 -o /dev/null https://registry-1.docker.io/v2/ 2>/dev/null || \
    curl -sS --max-time 6 -o /dev/null -w '%{http_code}' https://registry-1.docker.io/v2/ 2>/dev/null | grep -q '^401$'
}

puerto_ocupado() { ss -ltnH "sport = :$1" 2>/dev/null | grep -q .; }

# WSL2 de verdad (no basta con el núcleo de Microsoft: también lo usan los contenedores de Docker Desktop).
es_wsl() { [ -d /run/WSL ] || [ -e /proc/sys/fs/binfmt_misc/WSLInterop ] || [ -n "${WSL_DISTRO_NAME:-}" ]; }

comprobar_sistema() {
  paso "1/9 Comprobación del equipo"
  [ "$(uname -m)" = "x86_64" ] || error "Este paquete es para equipos x86_64 (Intel/AMD). Este es $(uname -m)."
  . /etc/os-release 2>/dev/null || true
  echo "Sistema: ${PRETTY_NAME:-${ID:-Linux}}$(es_wsl && echo ' (WSL2 en Windows)')"
  local ram_mb; ram_mb=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
  echo "Memoria: ${ram_mb} MB"
  [ "$ram_mb" -ge 1800 ] || error "Hacen falta al menos 2 GB de memoria (recomendado 4 GB)."
  local libre_gb; libre_gb=$(df -BG --output=avail / | tail -1 | tr -dc '0-9')
  echo "Disco libre: ${libre_gb} GB"
  [ "$libre_gb" -ge 10 ] || error "Hacen falta al menos 10 GB libres en disco."
  command -v ss >/dev/null || aviso "Sin la orden «ss» no se comprueba si los puertos están libres."
}

# Docker desde los repositorios oficiales (docs.docker.com/engine/install) si
# hay internet; si no, o en distribuciones sin paquete, los binarios estáticos
# que trae el paquete (docker/), que valen para cualquier Linux x86_64.
instalar_docker() {
  paso "2/9 Docker"
  if docker compose version >/dev/null 2>&1; then
    echo "Docker ya está instalado: $(docker --version)"
  elif [ "${SIN_INTERNET:-0}" != "1" ] && instalar_docker_repositorio; then
    echo "Docker instalado: $(docker --version)"
  else
    instalar_docker_estatico
  fi
  docker info >/dev/null 2>&1 || instalar_iptables
  if command -v systemctl >/dev/null && [ -d /run/systemd/system ]; then
    systemctl enable --now docker >/dev/null 2>&1 || true
  elif ! docker info >/dev/null 2>&1; then
    # Sin systemd (contenedores, algunos WSL): se arranca a mano.
    (command -v service >/dev/null && service docker start >/dev/null 2>&1) || (nohup dockerd >/var/log/dockerd.log 2>&1 &)
    for _ in $(seq 1 20); do docker info >/dev/null 2>&1 && break; sleep 1; done
  fi
  docker info >/dev/null 2>&1 || error "Docker no responde (systemctl status docker)."
}

instalar_iptables() {
  # Docker necesita iptables para sus redes (también el DNS interno entre servicios). Los sistemas mínimos sin
  # internet no lo traen: el paquete lleva uno estático (backend nf_tables) que vale para cualquier Linux actual.
  command -v iptables >/dev/null && return 0
  local tgz; tgz="$(ls "$PAQUETE"/docker/iptables-*.tgz 2>/dev/null | head -1)"
  [ -n "$tgz" ] || error "Falta iptables y el paquete no lo trae. Instálalo (apt/dnf/zypper install iptables) y repite."
  echo "Instalando iptables desde el paquete ($(basename "$tgz"))..."
  local tmp; tmp="$(mktemp -d)"
  tar xzf "$tgz" -C "$tmp"
  install -D -m 0755 "$tmp/iptables/xtables-nft-multi" /usr/local/sbin/xtables-nft-multi
  rm -rf "$tmp"
  local n
  for n in iptables iptables-save iptables-restore ip6tables ip6tables-save ip6tables-restore; do
    ln -sf /usr/local/sbin/xtables-nft-multi "/usr/local/sbin/$n"
  done
  export PATH="/usr/local/sbin:$PATH"
  /usr/local/sbin/iptables -t nat -L -n >/dev/null 2>&1 || error "El núcleo de este sistema no admite nf_tables: instala iptables de tu distribución y repite."
}

instalar_docker_repositorio() {
  . /etc/os-release 2>/dev/null || return 1
  local base="${ID:-}" familia=" ${ID:-} ${ID_LIKE:-} "
  if command -v apt-get >/dev/null; then
    case "$familia" in *" ubuntu "*) base=ubuntu ;; *" debian "*) base=debian ;; esac
    [ "$base" = ubuntu ] || [ "$base" = debian ] || return 1
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq || return 1
    apt-get install -y -qq ca-certificates curl >/dev/null || return 1
    if command -v docker >/dev/null; then
      apt-get install -y -qq docker-compose-v2 >/dev/null 2>&1 || apt-get install -y -qq docker-compose-plugin >/dev/null 2>&1 || return 1
      return 0
    fi
    echo "Instalando Docker desde su repositorio oficial (download.docker.com)..."
    local codigo="${UBUNTU_CODENAME:-${VERSION_CODENAME:-}}"
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL "https://download.docker.com/linux/$base/gpg" -o /etc/apt/keyrings/docker.asc || return 1
    chmod a+r /etc/apt/keyrings/docker.asc
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/$base $codigo stable" \
      > /etc/apt/sources.list.d/docker.list
    apt-get update -qq || return 1
    apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-compose-plugin >/dev/null || return 1
  elif command -v dnf >/dev/null; then
    local repo=centos
    case "$familia" in *" fedora "*) [ "$ID" = fedora ] && repo=fedora ;; esac
    case "$ID" in rhel) repo=rhel ;; esac
    echo "Instalando Docker desde su repositorio oficial (download.docker.com, $repo)..."
    dnf -y -q install dnf-plugins-core >/dev/null 2>&1 || true
    dnf config-manager --add-repo "https://download.docker.com/linux/$repo/docker-ce.repo" >/dev/null 2>&1 \
      || dnf config-manager addrepo --from-repofile="https://download.docker.com/linux/$repo/docker-ce.repo" >/dev/null 2>&1 || return 1
    dnf -y -q install docker-ce docker-ce-cli containerd.io docker-compose-plugin >/dev/null || return 1
  elif command -v zypper >/dev/null; then
    zypper -n -q install docker docker-compose >/dev/null || return 1
    docker compose version >/dev/null 2>&1 || return 1
  else
    return 1
  fi
}

instalar_docker_estatico() {
  local tgz compose
  tgz="$(ls "$PAQUETE"/docker/docker-*.tgz 2>/dev/null | head -1)"
  compose="$PAQUETE/docker/docker-compose"
  [ -n "$tgz" ] && [ -f "$compose" ] || error "No se pudo instalar Docker y el paquete no trae sus binarios (docker/). Instala Docker y Docker Compose v2 y repite."
  echo "Instalando Docker desde el paquete ($(basename "$tgz"), sin internet)..."
  getent group docker >/dev/null || groupadd -r docker 2>/dev/null || true
  tar xzf "$tgz" -C /usr/local/bin --strip-components=1
  install -D -m 0755 "$compose" /usr/local/lib/docker/cli-plugins/docker-compose
  if command -v systemctl >/dev/null && [ -d /run/systemd/system ]; then
    cat > /etc/systemd/system/docker.service <<'EOF'
[Unit]
Description=Docker (instalado por el paquete de MASupport)
After=network-online.target
Wants=network-online.target

[Service]
Type=notify
Environment=PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
ExecStart=/usr/local/bin/dockerd
ExecReload=/bin/kill -s HUP $MAINPID
Restart=always
LimitNOFILE=infinity
TasksMax=infinity
Delegate=yes
KillMode=process

[Install]
WantedBy=multi-user.target
EOF
    systemctl daemon-reload
  fi
  echo "Docker instalado: $(/usr/local/bin/docker --version)"
}

memoria_intercambio() {
  es_wsl && return 0   # en WSL la memoria la reparte Windows
  local ram_mb; ram_mb=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
  if [ "$ram_mb" -lt 3800 ] && ! swapon --show 2>/dev/null | grep -q .; then
    echo "Menos de 4 GB y sin memoria de intercambio: se crea /swapfile de 2 GB."
    { fallocate -l 2G /swapfile 2>/dev/null || dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none; } \
      && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile \
      && { grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab; } \
      || aviso "No se pudo crear la memoria de intercambio (no es imprescindible)."
  fi
}

cortafuegos() {
  local puertos=("$@")
  if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then
    for p in "${puertos[@]}"; do ufw allow "$p/tcp" >/dev/null; done
    echo "Cortafuegos (ufw) activo: abiertos ${puertos[*]}."
  elif command -v firewall-cmd >/dev/null && firewall-cmd --state >/dev/null 2>&1; then
    for p in "${puertos[@]}"; do firewall-cmd -q --permanent --add-port="$p/tcp"; done
    firewall-cmd -q --reload
    echo "Cortafuegos (firewalld) activo: abiertos ${puertos[*]}."
  else
    echo "No hay cortafuegos activo en el equipo (ufw/firewalld): no se toca. Comprueba tu cortafuegos o router (${puertos[*]})."
  fi
}

aceptar_condiciones() {
  paso "Condiciones de uso"
  if [ "${ACEPTO:-}" = "1" ]; then echo "Aceptadas (--acepto-condiciones)."; return; fi
  [ -t 0 ] || error "Lee LICENCIA.txt y añade --acepto-condiciones."
  cat "$PAQUETE/LICENCIA.txt"
  echo
  local r; read -r -p "Escribe ACEPTO para aceptar las condiciones y continuar: " r
  [ "$r" = "ACEPTO" ] || error "Instalación cancelada: no se han aceptado las condiciones."
}

comprobar_certificado() {
  local cert="$1" clave="$2"
  [ -f "$cert" ] || error "No existe el certificado: $cert"
  [ -f "$clave" ] || error "No existe la clave: $clave"
  grep -q "BEGIN CERTIFICATE" "$cert" || error "$cert no es un certificado PEM (-----BEGIN CERTIFICATE-----)."
  grep -q "PRIVATE KEY" "$clave" || error "$clave no es una clave privada PEM."
  grep -q "ENCRYPTED" "$clave" && error "La clave tiene contraseña: quítasela antes (openssl pkey -in clave.pem -out clave_sin.pem)."
  if command -v openssl >/dev/null; then
    local fin; fin="$(openssl x509 -in "$cert" -noout -enddate 2>/dev/null | cut -d= -f2)"
    [ -n "$fin" ] && echo "Certificado válido hasta: $fin"
    openssl x509 -in "$cert" -noout -checkend 0 >/dev/null 2>&1 || error "El certificado está caducado."
    [ "$(openssl x509 -in "$cert" -noout -pubkey 2>/dev/null | openssl sha256)" = "$(openssl pkey -in "$clave" -pubout 2>/dev/null | openssl sha256)" ] \
      || error "La clave no corresponde al certificado."
  fi
}

comprobar_dns() {
  [ "$ACCESO" = "publico" ] || return 0
  paso "4/9 Comprobación del dominio"
  local ip_dominio ip_servidor
  # Sin «|| true», un dominio que aún no existe cortaba aquí el instalador sin decir nada (set -e + pipefail).
  ip_dominio="$(getent ahostsv4 "$DOMINIO" | awk 'NR==1{print $1}' || true)"
  ip_servidor="$(curl -4 -s --max-time 8 https://api.ipify.org 2>/dev/null || true)"
  echo "$DOMINIO apunta a: ${ip_dominio:-(sin resolver)} · IP pública de este equipo: ${ip_servidor:-(desconocida)}"
  if [ -z "$ip_dominio" ] || { [ -n "$ip_servidor" ] && [ "$ip_dominio" != "$ip_servidor" ]; }; then
    aviso "El dominio aún no apunta a este equipo: sin eso no habrá certificado HTTPS."
    aviso "Si el equipo está detrás de un router, el dominio debe apuntar a la IP pública y el router reenviar 80 y 443 a este equipo."
    if [ "${SI:-0}" != "1" ]; then
      [ -t 0 ] || error "Corrige el DNS o usa --si para continuar igualmente."
      local r; read -r -p "¿Continuar de todos modos? (s/N) " r
      [[ "$r" =~ ^[sS]$ ]] || exit 1
    fi
  fi
}

instalar_certificado() {  # instalar_certificado CERT CLAVE: Caddy (usuario root del contenedor) los lee de certificado/
  install -m 0644 "$1" "$DESTINO/certificado/certificado.pem"
  install -m 0600 "$2" "$DESTINO/certificado/clave.pem"
}

# Imágenes: la de MASupport siempre del paquete; las de base (PostgreSQL, Redis,
# Caddy) del paquete si las trae (instalación sin internet) o de Docker Hub.
cargar_imagen() {
  local version="$1"
  local fichero="$PAQUETE/imagen/$IMAGEN-$version.tar.gz"
  if docker image inspect "$IMAGEN:$version" >/dev/null 2>&1; then
    echo "La imagen $IMAGEN:$version ya está cargada."
  else
    [ -f "$fichero" ] || error "No se encuentra $fichero (¿paquete incompleto?)."
    if [ -f "$PAQUETE/SHA256SUMS" ] && command -v sha256sum >/dev/null; then
      (cd "$PAQUETE" && sha256sum -c --ignore-missing --quiet SHA256SUMS) || error "El paquete está dañado (no coincide SHA256SUMS). Descárgalo de nuevo."
    fi
    echo "Cargando la imagen de $APP (puede tardar unos minutos)..."
    gunzip -c "$fichero" | docker load >/dev/null
    # docker load puede terminar «bien» con capas sin desempaquetar: se comprueba arrancando la imagen.
    # shellcheck disable=SC2059
    docker run --rm --entrypoint python "$IMAGEN:$version" -c "$(printf "$COMPROBAR_IMAGEN" "$version")" \
      || error "La imagen no se ha cargado bien en Docker (mira los mensajes anteriores)."
  fi
  local base="$PAQUETE/imagen/base.tar.gz" faltan=0 img
  for img in postgres:16-alpine redis:7-alpine caddy:2.8.4-alpine; do docker image inspect "$img" >/dev/null 2>&1 || faltan=1; done
  [ "$faltan" = 1 ] || return 0
  if [ -f "$base" ]; then
    echo "Cargando PostgreSQL, Redis y Caddy desde el paquete..."
    gunzip -c "$base" | docker load >/dev/null
  elif hay_internet; then
    dc --profile proxy pull -q db redis caddy
  else
    error "Sin internet y el paquete no trae imagen/base.tar.gz (PostgreSQL, Redis y Caddy)."
  fi
}

comprobar_https() {
  paso "8/9 Comprobación del acceso"
  local dom acceso puerto
  dom="$(valor_env DOMINIO)"; acceso="$(valor_env ACCESO)"; puerto="$(valor_env PUERTO_HTTPS)"; puerto="${puerto:-443}"
  case "$acceso" in
    proxy)
      local p; p="$(grep -oE '[0-9.]+:[0-9]+:8000' "$DESTINO/docker-compose.override.yml" | head -1)"
      local ip="${p%%:*}" pa; pa="$(echo "$p" | cut -d: -f2)"; [ "$ip" = "0.0.0.0" ] && ip=127.0.0.1
      esperar_salud "http://$ip:$pa/salud" && ok "$APP responde en http://$ip:$pa. Configura tu proxy HTTPS de https://$dom hacia esa dirección." \
        || aviso "Aún no responde. Mira: sudo ./masupport.sh registros" ;;
    publico)
      if esperar_salud "https://$dom/salud"; then ok "$APP responde en https://$dom"
      else aviso "$APP aún no responde por HTTPS. Suele ser el DNS o los puertos 80/443. Mira: sudo ./masupport.sh registros caddy"; fi ;;
    *)
      # -k: el certificado ya se comprobó al instalarlo; si es de una entidad interna, este equipo puede no conocerla.
      local extra=(--resolve "$dom:$puerto:127.0.0.1" -k)
      esperar_salud "https://$dom:$puerto/salud" "${extra[@]}" \
        && ok "$APP responde en https://$dom$([ "$puerto" = 443 ] || echo ":$puerto")$([ "$acceso" = prueba ] && echo ' (certificado de prueba)')" \
        || aviso "Aún no responde. Mira: sudo ./masupport.sh registros caddy" ;;
  esac
}

direccion_final() {
  local dom acceso puerto
  dom="$(valor_env DOMINIO)"; acceso="$(valor_env ACCESO)"; puerto="$(valor_env PUERTO_HTTPS)"
  if [ "$acceso" = "publico" ] || [ "$acceso" = "proxy" ] || [ "${puerto:-443}" = 443 ]; then echo "https://$dom"; else echo "https://$dom:$puerto"; fi
}

certificado() {
  requiere_root certificado; requiere_instalado
  [ "$(valor_env ACCESO)" = "propio" ] || error "Esta instalación no usa certificado propio (acceso $(valor_env ACCESO))."
  local cert="${1:-}" clave="${2:-}"
  [ -n "$cert" ] && [ -n "$clave" ] || error "Uso: sudo ./masupport.sh certificado certificado.pem clave.pem"
  comprobar_certificado "$cert" "$clave"
  instalar_certificado "$cert" "$clave"
  dc restart caddy
  ok "Certificado cambiado."
}

datos_instalacion() {
  paso "3/9 Datos de la instalación"
  if [ -z "${ACCESO:-}" ]; then
    [ -t 0 ] || error "Falta --acceso (publico, propio, proxy o prueba)."
    echo "¿Cómo se llegará a $APP?"
    echo "  1) publico  Dominio que llega desde internet (VPS, o servidor propio con el router reenviando 80 y 443): certificados automáticos"
    echo "  2) propio   Tengo un certificado (comprado o de mi empresa) para el dominio (mejor comodín *.dominio)"
    echo "  3) proxy    Ya tengo un proxy HTTPS (nginx, IIS, Traefik...) delante: $APP solo escucha en HTTP"
    echo "  4) prueba   Solo para probar en la red local (certificado interno)"
    local r; read -r -p "Elige 1, 2, 3 o 4 [1]: " r
    case "${r:-1}" in 1) ACCESO=publico ;; 2) ACCESO=propio ;; 3) ACCESO=proxy ;; 4) ACCESO=prueba ;; *) error "Opción no válida: $r" ;; esac
  fi
  case "$ACCESO" in publico|propio|proxy|prueba) ;; *) error "--acceso no válido: $ACCESO (publico, propio, proxy o prueba)" ;; esac
  [ "$ACCESO" = "prueba" ] && aviso "MODO PRUEBA: certificado interno; los navegadores avisarán. Solo para probar."

  preguntar DOMINIO "Dominio de la plataforma (p. ej. soporte.miempresa.es)"
  DOMINIO="$(echo "$DOMINIO" | tr 'A-Z' 'a-z')"
  [[ "$DOMINIO" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]] || error "Dominio no válido: $DOMINIO (necesita al menos un punto, p. ej. soporte.local)"
  if [ "$ACCESO" = "publico" ]; then
    preguntar CORREO "Correo técnico (avisos de Let's Encrypt sobre los certificados)"
    [[ "$CORREO" =~ ^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$ ]] || error "Correo no válido: $CORREO"
  fi
  if [ "$ACCESO" = "propio" ]; then
    preguntar CERT "Fichero del certificado (PEM, con la cadena completa)"
    preguntar CLAVE_CERT "Fichero de la clave privada del certificado (PEM, sin contraseña)"
    comprobar_certificado "$CERT" "$CLAVE_CERT"
  fi
  if [ "$ACCESO" = "proxy" ]; then
    preguntar PUERTO_APP "Puerto HTTP en el que escuchará $APP para tu proxy" "8080"
    preguntar IP_APP "IP en la que escuchará (127.0.0.1 si el proxy está en este equipo, 0.0.0.0 si está en otro)" "127.0.0.1"
    [[ "$PUERTO_APP" =~ ^[0-9]+$ ]] || error "Puerto no válido: $PUERTO_APP"
    if puerto_ocupado "$PUERTO_APP"; then error "El puerto $PUERTO_APP ya está en uso. Elige otro con --puerto-app."; fi
  else
    PUERTO_HTTP="${PUERTO_HTTP:-80}"; PUERTO_HTTPS="${PUERTO_HTTPS:-443}"
    for p in "$PUERTO_HTTP" "$PUERTO_HTTPS"; do
      [[ "$p" =~ ^[0-9]+$ ]] || error "Puerto no válido: $p"
      if puerto_ocupado "$p" && ! docker ps --format '{{.Names}}' 2>/dev/null | grep -q "^${PROYECTO}-caddy"; then
        error "El puerto $p ya lo usa otro programa (¿Apache, nginx, IIS?). Libéralo, usa --puerto-http/--puerto-https o el acceso «proxy»."
      fi
    done
    if [ "$ACCESO" = "publico" ] && { [ "$PUERTO_HTTP" != 80 ] || [ "$PUERTO_HTTPS" != 443 ]; }; then
      aviso "Con puertos distintos de 80/443, el router debe reenviar los puertos 80 y 443 de internet a $PUERTO_HTTP y $PUERTO_HTTPS de este equipo (Let's Encrypt los necesita)."
    fi
  fi
}

copiar_ficheros() {
  paso "5/9 Ficheros en $DESTINO"
  mkdir -p "$DESTINO"/{estado,copias,certificado,postgres-init}
  for f in docker-compose.yml Caddyfile Caddyfile.propio Caddyfile.prueba masupport.sh LICENCIA.txt LEEME.txt VERSION; do
    [ -f "$PAQUETE/$f" ] && { [ "$PAQUETE" = "$DESTINO" ] || cp -f "$PAQUETE/$f" "$DESTINO/$f"; }
  done
  [ "$PAQUETE" = "$DESTINO" ] || cp -f "$PAQUETE"/postgres-init/*.sh "$DESTINO/postgres-init/"
  chmod 755 "$DESTINO"/postgres-init/*.sh
  ls "$PAQUETE"/*.html >/dev/null 2>&1 && { [ "$PAQUETE" = "$DESTINO" ] || cp -f "$PAQUETE"/*.html "$DESTINO/"; }
  chmod 750 "$DESTINO/masupport.sh"
  chmod 700 "$DESTINO/estado" "$DESTINO/copias" "$DESTINO/certificado"
}

clave_nueva() { head -c 48 /dev/urandom | base64 | tr -d '/+=\n' | head -c 64; }

crear_env() {
  local version="$1"
  if [ -f "$DESTINO/.env" ]; then
    echo ".env ya existe: se conservan las claves."
    poner_env MASUPPORT_VERSION "$version"
    return
  fi
  local caddyfile=Caddyfile perfiles=proxy
  case "$ACCESO" in
    propio) caddyfile=Caddyfile.propio ;;
    prueba) caddyfile=Caddyfile.prueba ;;
    proxy) perfiles="" ;;
  esac
  umask 077
  cat > "$DESTINO/.env" <<EOF
# $APP — configuración generada por masupport.sh. No compartir: contiene claves.
# APP_SECRET_KEY descifra las contraseñas de buzones guardadas: si se pierde, hay que volver a escribirlas.
MASUPPORT_VERSION=$version
ACCESO=$ACCESO
PLATAFORMA_HOST=$DOMINIO
# Lo usa masupport.sh (comprobaciones y dirección); es el mismo que PLATAFORMA_HOST.
DOMINIO=$DOMINIO
ACME_EMAIL=${CORREO:-}
CADDYFILE=$caddyfile
# «proxy» arranca el Caddy de $APP; vacío = sin Caddy (acceso «proxy», lo pone tu propio proxy).
COMPOSE_PROFILES=$perfiles
PUERTO_HTTP=${PUERTO_HTTP:-80}
PUERTO_HTTPS=${PUERTO_HTTPS:-443}
POSTGRES_PASSWORD=$(clave_nueva)
MASUPPORT_OWNER_PASSWORD=$(clave_nueva)
MASUPPORT_APP_PASSWORD=$(clave_nueva)
APP_SECRET_KEY=$(clave_nueva)
JWT_SECRET_KEY=$(clave_nueva)
# Correo de la plataforma (invitaciones de empresas sin buzón propio). Opcional.
SMTP_HOST=
SMTP_PUERTO=587
SMTP_USUARIO=
SMTP_CLAVE=
SMTP_REMITENTE=
SMTP_SEGURIDAD=starttls
# Clave PÚBLICA de age (age1...) para cifrar las copias; la privada se guarda FUERA del equipo. Opcional.
COPIAS_CLAVE_PUBLICA=
EOF
  umask 022
  chmod 600 "$DESTINO/.env"
  echo ".env creado con claves aleatorias."
  if [ "$ACCESO" = "proxy" ]; then
    cat > "$DESTINO/docker-compose.override.yml" <<EOF
# Acceso «proxy» (masupport.sh): sin Caddy; $APP escucha en HTTP para el proxy de la empresa.
# Tu proxy debe pasar la cabecera Host original y X-Forwarded-Proto: https.
services:
  app:
    ports:
      - "${IP_APP:-127.0.0.1}:${PUERTO_APP}:8000"
EOF
  fi
  [ "$ACCESO" = "propio" ] && instalar_certificado "$CERT" "$CLAVE_CERT"
  return 0
}

esperar_app() {
  # Hasta que la aplicación está sana (Caddy le pregunta por cada dominio antes de dar su certificado).
  local id
  for _ in $(seq 1 60); do
    id="$(dc ps -q app 2>/dev/null || true)"
    [ -n "$id" ] && [ "$(docker inspect -f '{{.State.Health.Status}}' "$id" 2>/dev/null)" = "healthy" ] && return 0
    sleep 3
  done
  error "La aplicación no arranca. Mira: sudo ./masupport.sh registros migrar app"
}

arrancar_servicios() {
  paso "7/9 Base de datos y arranque"
  # «migrar» aplica las migraciones y termina; la aplicación arranca después.
  dc up -d
  esperar_app
  echo "Base de datos preparada y servicios en marcha."
}

superadmin() {
  requiere_root superadmin; requiere_instalado
  [ -t 0 ] || error "Hace falta una consola para escribir la contraseña: sudo $DESTINO/masupport.sh superadmin"
  dc exec app python -m scripts.crear_superadmin
}

hay_superadmin() {
  dc exec -T app python -c "
from sqlalchemy import select, func
from app.bd import nueva_sesion
from app.modelos import SuperAdmin
import sys
with nueva_sesion() as db: sys.exit(0 if db.execute(select(func.count()).select_from(SuperAdmin)).scalar() else 1)" >/dev/null 2>&1
}

copias_diarias() {
  # Copia diaria a las 03:30 (14 días). Sin cron (sistemas mínimos), se avisa.
  if [ -d /etc/cron.d ]; then
    printf '30 3 * * * root %s/masupport.sh copia --diaria >> /var/log/masupport-copias.log 2>&1\n' "$DESTINO" > /etc/cron.d/masupport-copias
    chmod 644 /etc/cron.d/masupport-copias
    echo "Copia de seguridad diaria a las 03:30 en $DESTINO/copias (se guardan 14 días)."
  else
    aviso "No hay cron en este sistema: programa tú «$DESTINO/masupport.sh copia --diaria» cada día."
  fi
}

instalar() {
  requiere_root instalar
  local version; version="$(cat "$PAQUETE/VERSION")"
  echo "$APP $version — Masoft.es."
  if [ -f "$DESTINO/VERSION" ]; then
    local previa; previa="$(cat "$DESTINO/VERSION")"
    if [ "$previa" != "$version" ] && [ "$(printf '%s\n%s\n' "$previa" "$version" | sort -V | tail -1)" = "$previa" ]; then
      error "En este equipo hubo $APP $previa, más nueva que este paquete ($version). Instala con el paquete $previa o posterior."
    fi
  fi
  aceptar_condiciones
  comprobar_sistema
  instalar_docker
  datos_instalacion
  comprobar_dns
  copiar_ficheros
  paso "6/9 Configuración, memoria y cortafuegos"
  crear_env "$version"
  memoria_intercambio
  if [ "$ACCESO" = "proxy" ]; then
    [ "${IP_APP:-127.0.0.1}" = "127.0.0.1" ] || cortafuegos "$PUERTO_APP"
  else
    cortafuegos "${PUERTO_HTTP:-80}" "${PUERTO_HTTPS:-443}"
  fi
  cargar_imagen "$version"
  arrancar_servicios
  comprobar_https
  copias_diarias
  paso "9/9 Superadministrador"
  if hay_superadmin; then
    echo "Ya hay superadministrador. Para renovar su contraseña y doble factor: sudo $DESTINO/masupport.sh superadmin"
  elif [ -t 0 ]; then
    echo "Correo, nombre y contraseña del superadministrador (al final se muestra la clave del doble factor):"
    dc exec app python -m scripts.crear_superadmin || aviso "No se creó el superadministrador: sudo $DESTINO/masupport.sh superadmin"
  else
    aviso "Sin consola no se puede escribir la contraseña: crea el superadministrador con sudo $DESTINO/masupport.sh superadmin"
  fi
  echo
  ok "Instalación terminada: $(direccion_final)/plataforma/login"
  if { [ "$ACCESO" = "prueba" ] || [ "$ACCESO" = "propio" ]; } && [ "$DOMINIO" != "localhost" ]; then
    echo "En los equipos de la red, $DOMINIO (y el dominio de cada empresa) debe apuntar a la IP de este equipo (DNS interno o fichero hosts)."
  fi
  echo "Siguientes pasos (ver la guía): entrar en la plataforma con el superadministrador, crear la empresa de soporte"
  echo "y activar su administrador (si no hay correo configurado, botón «Enlace de invitación»)."
  echo "Desde ahora usa: sudo $DESTINO/masupport.sh <orden>"
}

# --------------------------------------------------------------- copias

copia() {
  requiere_root copia; requiere_instalado
  local marca tmp destino diaria="${1:-}"
  marca="$(date +%Y%m%d-%H%M%S)"
  tmp="$(mktemp -d)"; chmod 777 "$tmp"
  destino="$DESTINO/copias/$PROYECTO-$marca.tar.gz"
  paso "Copia de seguridad"
  dc exec -T db pg_dump -U postgres -d masupport -Fc > "$tmp/bd.dump"
  [ "$(stat -c %s "$tmp/bd.dump")" -gt 1000 ] || { rm -rf "$tmp"; error "La copia de la base de datos ha salido vacía."; }
  dc run --rm -T --no-deps -v "$tmp:/salida" --entrypoint tar app czf /salida/almacen.tar.gz -C /app almacen
  cp "$DESTINO/.env" "$tmp/env"
  cat "$DESTINO/VERSION" > "$tmp/VERSION" 2>/dev/null || true
  local partes=(bd.dump almacen.tar.gz env VERSION)
  if [ -f "$DESTINO/certificado/certificado.pem" ]; then tar czf "$tmp/certificado.tar.gz" -C "$DESTINO" certificado; partes+=(certificado.tar.gz); fi
  umask 077
  tar czf "$destino" -C "$tmp" "${partes[@]}"
  umask 022
  rm -rf "$tmp"
  local publica; publica="$(valor_env COPIAS_CLAVE_PUBLICA)"
  if [[ "$publica" == age1* ]] && command -v age >/dev/null; then
    age -r "$publica" -o "$destino.age" "$destino" && rm -f "$destino" && destino="$destino.age"
  elif [[ "$publica" == age1* ]]; then
    aviso "Hay COPIAS_CLAVE_PUBLICA pero falta el programa age: la copia queda SIN cifrar (solo la lee root)."
  fi
  chmod 600 "$destino"
  [ "$diaria" = "--diaria" ] && find "$DESTINO/copias" -name "$PROYECTO-*" -mtime +14 -delete
  ok "Copia creada: $destino ($(du -h "$destino" | cut -f1))"
  echo "Contiene las claves (.env): guárdala fuera del equipo y en lugar seguro."
}

restaurar() {
  requiere_root restaurar; requiere_instalado
  local fichero="${1:-}" clave_age="${2:-}"
  [ -f "$fichero" ] || error "Indica la copia: sudo ./masupport.sh restaurar $DESTINO/copias/$PROYECTO-....tar.gz[.age] [clave_privada_age]"
  aviso "Se SUSTITUIRÁN todos los datos actuales por los de la copia."
  local r; read -r -p "Escribe RESTAURAR para continuar: " r
  [ "$r" = "RESTAURAR" ] || error "Cancelado."
  local tmp; tmp="$(mktemp -d)"; chmod 777 "$tmp"
  if [[ "$fichero" == *.age ]]; then
    [ -f "$clave_age" ] || error "La copia está cifrada: indica el fichero de la clave PRIVADA de age."
    age -d -i "$clave_age" "$fichero" | tar xzf - -C "$tmp"
  else
    tar xzf "$fichero" -C "$tmp"
  fi
  [ -f "$tmp/bd.dump" ] && [ -f "$tmp/almacen.tar.gz" ] || error "La copia no es de $APP."
  chmod 644 "$tmp/almacen.tar.gz" "$tmp/bd.dump"
  dc stop app trabajos
  dc stop caddy 2>/dev/null || true
  # Las claves de la copia son las que descifran sus contraseñas de buzones y secretos.
  cp "$tmp/env" "$DESTINO/.env"; chmod 600 "$DESTINO/.env"
  poner_env MASUPPORT_VERSION "$(cat "$DESTINO/VERSION")"
  [ -f "$tmp/certificado.tar.gz" ] && tar xzf "$tmp/certificado.tar.gz" -C "$DESTINO"
  dc up -d db
  sleep 3
  dc exec -T db pg_restore -U postgres -d masupport --clean --if-exists --no-owner --role=masupport_owner < "$tmp/bd.dump"
  dc exec -T db psql -q -U postgres -d masupport -c "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO masupport_app; GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO masupport_app;"
  dc run --rm -T --no-deps -u 0 -v "$tmp:/entrada:ro" --entrypoint sh app -c 'rm -rf /app/almacen/* && tar xzf /entrada/almacen.tar.gz -C /app && chown -R 1000:1000 /app/almacen'
  rm -rf "$tmp"
  dc up -d
  esperar_app
  ok "Restaurada. Comprueba: sudo ./masupport.sh estado"
}

# ------------------------------------------------------------- actualizar

actualizar() {
  requiere_root actualizar; requiere_instalado
  local version; version="$(cat "$PAQUETE/VERSION")"
  [ "$PAQUETE" != "$DESTINO" ] || error "Lanza 'actualizar' desde la carpeta del paquete NUEVO, no desde $DESTINO."
  ACTUALIZANDO=1
  local actual; actual="$(cat "$DESTINO/VERSION")"
  [ "$actual" != "$version" ] || error "$APP $version ya está instalado."
  [ "$(printf '%s\n%s\n' "$actual" "$version" | sort -V | tail -1)" = "$version" ] \
    || error "Este paquete ($version) es más antiguo que lo instalado ($actual): no se puede volver atrás."
  echo "Actualizar $APP de $actual a $version."
  aceptar_condiciones
  copia
  copiar_ficheros
  crear_env "$version"
  cargar_imagen "$version"
  arrancar_servicios
  comprobar_https
  ok "Actualizado a $version."
}

# ------------------------------------------------------------------ resto

estado() {
  requiere_root estado; requiere_instalado
  dc ps --format 'table {{.Service}}\t{{.State}}\t{{.Status}}'
  echo
  echo "$APP $(cat "$DESTINO/VERSION") · acceso: $(valor_env ACCESO) · plataforma: $(direccion_final)/plataforma/login"
  if hay_superadmin; then echo "Superadministrador: creado"; else echo "Superadministrador: falta (sudo $DESTINO/masupport.sh superadmin)"; fi
}

desinstalar() {
  requiere_root desinstalar; requiere_instalado
  aviso "Se pararán y quitarán los servicios de $APP."
  local r; read -r -p "¿Continuar? (s/N) " r
  [[ "$r" =~ ^[sS]$ ]] || exit 1
  read -r -p "¿Hacer antes una copia de seguridad? (S/n) " r
  [[ "$r" =~ ^[nN]$ ]] || copia
  echo "Los datos (tickets, clientes, archivos, base de datos) se CONSERVAN salvo que lo pidas."
  read -r -p "Escribe BORRAR DATOS para borrarlos también, o pulsa Intro para conservarlos: " r
  rm -f /etc/cron.d/masupport-copias
  if [ "$r" = "BORRAR DATOS" ]; then
    dc --profile proxy down -v
    ok "Servicios y datos borrados. Quedan $DESTINO/copias y $DESTINO/.env."
  else
    dc --profile proxy down
    ok "Servicios quitados; datos conservados (volúmenes de Docker ${PROYECTO}_*)."
  fi
}

uso() { sed -n '2,32p' "$0" | sed 's/^# \{0,1\}//'; }

# ---------------------------------------------------------------- opciones

ORDEN="${1:-}"; shift || true
ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --dominio|--correo|--acceso|--cert|--clave|--puerto-app|--ip-app|--puerto-http|--puerto-https)
      [ $# -ge 2 ] && [ -n "$2" ] || error "Falta el valor de $1." ;;
  esac
  case "$1" in
    --acepto-condiciones) ACEPTO=1 ;;
    --sin-internet) SIN_INTERNET=1 ;;
    --si) SI=1 ;;
    --diaria) ARGS+=("$1") ;;
    --dominio) DOMINIO="$2"; shift ;;
    --correo) CORREO="$2"; shift ;;
    --acceso) ACCESO="$2"; shift ;;
    --cert) CERT="$2"; shift ;;
    --clave) CLAVE_CERT="$2"; shift ;;
    --puerto-app) PUERTO_APP="$2"; shift ;;
    --ip-app) IP_APP="$2"; shift ;;
    --puerto-http) PUERTO_HTTP="$2"; shift ;;
    --puerto-https) PUERTO_HTTPS="$2"; shift ;;
    *) ARGS+=("$1") ;;
  esac
  shift
done

case "$ORDEN" in
  instalar) instalar ;;
  actualizar) actualizar ;;
  estado) estado ;;
  superadmin) superadmin ;;
  certificado) certificado "${ARGS[0]:-}" "${ARGS[1]:-}" ;;
  copia) copia "${ARGS[0]:-}" ;;
  restaurar) restaurar "${ARGS[0]:-}" "${ARGS[1]:-}" ;;
  parar) requiere_root parar; requiere_instalado; dc stop ;;
  arrancar) requiere_root arrancar; requiere_instalado; dc up -d ;;
  reiniciar) requiere_root reiniciar; requiere_instalado; dc restart ;;
  registros) requiere_root registros; requiere_instalado; dc logs --tail 200 "${ARGS[@]}" ;;
  desinstalar) desinstalar ;;
  *) uso; exit 1 ;;
esac
