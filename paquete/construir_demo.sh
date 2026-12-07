#!/usr/bin/env bash
# Monta INSTALL_DEMO/: la demostración de MASupport como AÑADIDO APARTE (no va en la imagen del paquete INSTALL):
#
#   INSTALL_DEMO/
#     LEEME_DEMO.txt
#     masupport-demo-<versión>.tar.gz (+ .sha256)    Linux: «sudo ./masupport-demo.sh cargar» sobre lo instalado
#       masupport-demo-<versión>/ masupport-demo.sh, VERSION, SHA256SUMS, scripts/ (demo*.py, cargar_demo.py, reiniciar_demo.py)
#     CARGAR_DEMO_EN_WINDOWS.bat, windows/cargar_demo_wsl.sh
#
# Se lanza desde la raíz del proyecto (no necesita Docker):  bash paquete/construir_demo.sh
set -euo pipefail

RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
cd "$RAIZ"
VERSION="$(sed -n 's/^VERSION = "\(.*\)"/\1/p' servidor/app/version.py)"
[ -n "$VERSION" ] || { echo "No se pudo leer la versión de servidor/app/version.py" >&2; exit 1; }
NOMBRE="masupport-demo-$VERSION"
SALIDA=INSTALL_DEMO
NUEVO="$SALIDA/.nuevo"
TRABAJO="$SALIDA/.en_curso"
rm -rf "$NUEVO" "$TRABAJO"
PAQ="$TRABAJO/$NOMBRE"
mkdir -p "$PAQ/scripts" "$NUEVO/windows"

# Los mismos ficheros que el Dockerfile quita con SIN_DEMO=1 (sin .bak).
ficheros=(servidor/scripts/demo*.py servidor/scripts/cargar_demo.py servidor/scripts/reiniciar_demo.py)
for f in "${ficheros[@]}"; do
  [ -f "$f" ] || { echo "Falta $f" >&2; exit 1; }
  cp "$f" "$PAQ/scripts/"
done
(cd "$PAQ/scripts" && sha256sum *.py > ../SHA256SUMS)
tr -d '\r' < paquete_demo/masupport-demo.sh > "$PAQ/masupport-demo.sh"
printf '%s\n' "$VERSION" > "$PAQ/VERSION"

python - "$TRABAJO" "$NOMBRE" "$NUEVO/$NOMBRE.tar.gz" <<'PY'
import os, sys, tarfile
trabajo, nombre, salida = sys.argv[1:]
def filtro(ti):
    ti.uid = ti.gid = 0
    ti.uname = ti.gname = "root"
    ti.mode = 0o755 if ti.isdir() or ti.name.endswith(".sh") else 0o644
    return ti
with tarfile.open(salida, "w:gz") as tar:
    tar.add(os.path.join(trabajo, nombre), arcname=nombre, filter=filtro)
PY
(cd "$NUEVO" && sha256sum "$NOMBRE.tar.gz" > "$NOMBRE.tar.gz.sha256")
# El .bat con saltos de línea de Windows (CRLF), lo tenga como lo tenga Git en la copia de trabajo.
tr -d '\r' < paquete_demo/CARGAR_DEMO_EN_WINDOWS.bat | sed 's/$/\r/' > "$NUEVO/CARGAR_DEMO_EN_WINDOWS.bat"
tr -d '\r' < paquete_demo/windows/cargar_demo_wsl.sh > "$NUEVO/windows/cargar_demo_wsl.sh"
sed "s/{VERSION}/$VERSION/g" paquete_demo/LEEME_DEMO.txt > "$NUEVO/LEEME_DEMO.txt"

find "$SALIDA" -mindepth 1 -maxdepth 1 ! -name .nuevo ! -name .en_curso -exec rm -rf {} +
mv "$NUEVO"/* "$SALIDA/"
rm -rf "$NUEVO" "$TRABAJO"
ls -la "$SALIDA" "$SALIDA/windows"
tar tzf "$SALIDA/$NOMBRE.tar.gz"
cat "$SALIDA/$NOMBRE.tar.gz.sha256"
