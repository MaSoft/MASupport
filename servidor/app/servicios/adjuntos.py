"""Adjuntos: validación de tipo y tamaño, guardado fuera de la web con nombre aleatorio y huella SHA-256."""

from __future__ import annotations

import hashlib
import io
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import ajustes
from app.modelos import Adjunto, Tenant

# Solo estos tipos. Fuera: ejecutables, scripts, HTML y SVG (pueden llevar código que se ejecute al abrirlos).
PERMITIDAS = {
    "pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif",
    "webp": "image/webp", "txt": "text/plain", "log": "text/plain", "csv": "text/csv",
    "doc": "application/msword", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xls": "application/vnd.ms-excel", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "ppt": "application/vnd.ms-powerpoint", "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "odt": "application/vnd.oasis.opendocument.text", "ods": "application/vnd.oasis.opendocument.spreadsheet",
    "zip": "application/zip", "7z": "application/x-7z-compressed", "eml": "message/rfc822",
    "msg": "application/vnd.ms-outlook", "mp4": "video/mp4",
}
IMAGENES = {"png", "jpg", "jpeg", "gif", "webp"}
# Imágenes que se pueden ver en el navegador (el resto siempre se descarga).
EN_LINEA = {"image/png", "image/jpeg", "image/webp", "image/gif"}


class AdjuntoNoValido(ValueError):
    pass


def extension(nombre: str) -> str:
    return nombre.rsplit(".", 1)[-1].lower() if "." in nombre else ""


def nombre_seguro(nombre: str) -> str:
    nombre = Path(nombre.replace("\\", "/")).name
    limpio = "".join(c if c.isalnum() or c in " ._-()" else "_" for c in nombre).strip(" .")
    return (limpio or "archivo")[:180]


def _es_imagen_real(datos: bytes) -> bool:
    try:
        from PIL import Image
        with Image.open(io.BytesIO(datos)) as im:
            im.verify()
        return True
    except Exception:  # noqa: BLE001
        return False


def espacio_usado(db: Session, tenant_id) -> int:
    """Adjuntos (tickets, portal, correo, partes, proyectos) y documentación al personal: lo que cuenta para el plan."""
    from app.modelos import Documento
    adjuntos = int(db.execute(select(func.coalesce(func.sum(Adjunto.tamano), 0)).where(Adjunto.tenant_id == tenant_id)).scalar())
    documentos = int(db.execute(select(func.coalesce(func.sum(Documento.archivo_tamano), 0)).where(Documento.tenant_id == tenant_id)).scalar())
    return adjuntos + documentos


def comprobar_espacio(db: Session, tenant: Tenant, nuevos_bytes: int) -> None:
    limite_mb = (tenant.plan or {}).get("max_adjuntos_mb")
    if limite_mb and espacio_usado(db, tenant.id) + nuevos_bytes > int(limite_mb) * 1024 * 1024:
        raise AdjuntoNoValido("Se ha llegado al espacio de archivos del plan")


def guardar(db: Session, tenant: Tenant, nombre: str, datos: bytes, subido_por_id=None, **destino) -> Adjunto:
    a = ajustes()
    nombre = nombre_seguro(nombre)
    ext = extension(nombre)
    if ext not in PERMITIDAS:
        raise AdjuntoNoValido(f"No se admiten archivos .{ext or 'sin extensión'}")
    if not datos:
        raise AdjuntoNoValido("El archivo está vacío")
    if len(datos) > a.adjunto_max_bytes:
        raise AdjuntoNoValido(f"Supera el máximo de {a.adjunto_max_bytes // (1024 * 1024)} MB")
    if ext in IMAGENES and not _es_imagen_real(datos):
        raise AdjuntoNoValido("La imagen está dañada o no es una imagen")
    comprobar_espacio(db, tenant, len(datos))
    hoy = datetime.now(timezone.utc)
    relativa = Path(str(tenant.id)) / f"{hoy:%Y}" / f"{hoy:%m}" / uuid.uuid4().hex
    ruta = a.almacen_ruta / relativa
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_bytes(datos)
    adj = Adjunto(tenant_id=tenant.id, nombre=nombre, tipo_mime=PERMITIDAS[ext], tamano=len(datos),
                  ruta=relativa.as_posix(), sha256=hashlib.sha256(datos).hexdigest(), subido_por_id=subido_por_id, **destino)
    db.add(adj)
    return adj


def ruta_absoluta(adj_ruta: str) -> Path:
    base = ajustes().almacen_ruta.resolve()
    ruta = (base / adj_ruta).resolve()
    if base not in ruta.parents:
        raise AdjuntoNoValido("Ruta no válida")
    return ruta


def leer(adj: Adjunto) -> bytes:
    return ruta_absoluta(adj.ruta).read_bytes()


def borrar_archivo(adj_ruta: str) -> None:
    try:
        ruta_absoluta(adj_ruta).unlink(missing_ok=True)
    except (OSError, AdjuntoNoValido):
        pass
