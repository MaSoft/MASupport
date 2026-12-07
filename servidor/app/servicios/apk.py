"""La APK de técnicos que se descarga desde el perfil. Va dentro de la imagen del servidor (app/descargas, fuera de Git):
MASupport.apk y version.txt con su versión. Si no está, el perfil lo dice y no ofrece la descarga."""

from __future__ import annotations

import hashlib
from pathlib import Path

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app.config import ajustes

CARPETA = Path(__file__).resolve().parent.parent / "descargas"
ARCHIVO = CARPETA / "MASupport.apk"
MIME = "application/vnd.android.package-archive"
ENLACE_MINUTOS = 30
_huella: dict = {}


def info() -> dict | None:
    if not ARCHIVO.is_file():
        return None
    st = ARCHIVO.stat()
    clave = (st.st_size, st.st_mtime)
    if _huella.get("clave") != clave:
        _huella.update(clave=clave, sha256=hashlib.sha256(ARCHIVO.read_bytes()).hexdigest())
    version_txt = CARPETA / "version.txt"
    version = version_txt.read_text(encoding="utf-8").strip()[:20] if version_txt.is_file() else ""
    return {"version": version, "mb": round(st.st_size / 1024 / 1024, 1), "sha256": _huella["sha256"],
            "nombre": f"MASupport-{version}.apk" if version else "MASupport.apk"}


def _firmador() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(ajustes().app_secret_key, salt="masupport-apk")


def enlace(usuario_id, tenant_id) -> str:
    """Código para descargar la APK en el móvil sin iniciar sesión en él (30 minutos)."""
    return _firmador().dumps({"u": str(usuario_id), "t": str(tenant_id)})


def leer_enlace(codigo: str) -> dict | None:
    try:
        return _firmador().loads(codigo, max_age=ENLACE_MINUTOS * 60)
    except (BadSignature, SignatureExpired):
        return None
