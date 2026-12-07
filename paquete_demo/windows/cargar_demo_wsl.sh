#!/usr/bin/env bash
# Lo lanza CARGAR_DEMO_EN_WINDOWS.bat dentro de la distribución MASupport (WSL2), desde la carpeta windows\ del
# añadido: descomprime masupport-demo-<versión>.tar.gz de la carpeta de arriba en /tmp y ejecuta «masupport-demo.sh cargar».
set -euo pipefail
cd "$(dirname "$0")/.."
paquetes=(masupport-demo-*.tar.gz)
[ -f "${paquetes[0]}" ] || { echo "[ERROR] No está masupport-demo-<versión>.tar.gz junto a CARGAR_DEMO_EN_WINDOWS.bat" >&2; exit 1; }
[ "${#paquetes[@]}" -eq 1 ] || { echo "[ERROR] Hay varios masupport-demo-*.tar.gz: deja solo el de la versión instalada" >&2; exit 1; }
(sha256sum -c --quiet "${paquetes[0]}.sha256") || { echo "[ERROR] ${paquetes[0]} está dañado (no coincide con su .sha256)" >&2; exit 1; }
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
tar xzf "${paquetes[0]}" -C "$tmp"
"$tmp/${paquetes[0]%.tar.gz}/masupport-demo.sh" cargar
