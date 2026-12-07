"""Foto de perfil del personal: la sube cada persona y no se ve hasta que la acepta un administrador, un coordinador o el
supervisor de uno de sus grupos (nadie acepta la suya). Se recorta cuadrada, 256 px, y se vuelve a codificar en JPEG
(fuera los metadatos: ubicación, cámara...)."""

from __future__ import annotations

import io
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import ajustes
from app.modelos import GrupoMiembro, Tenant, Usuario
from app.seguridad.claves import token_seguro
from app.servicios import adjuntos as adj
from app.servicios import avisos

MAX_BYTES = 5 * 1024 * 1024
LADO = 256


class FotoNoValida(ValueError):
    pass


def procesar(datos: bytes) -> bytes:
    if not datos:
        raise FotoNoValida("Elige una imagen")
    if len(datos) > MAX_BYTES:
        raise FotoNoValida("La imagen pasa de 5 MB")
    try:
        from PIL import Image, ImageOps
        with Image.open(io.BytesIO(datos)) as im:
            im.verify()
        with Image.open(io.BytesIO(datos)) as im:
            if im.format not in ("JPEG", "PNG", "WEBP"):
                raise FotoNoValida("La foto debe ser JPG, PNG o WEBP")
            im = ImageOps.exif_transpose(im)
            im = ImageOps.fit(im.convert("RGB"), (LADO, LADO), method=Image.LANCZOS)
            salida = io.BytesIO()
            im.save(salida, format="JPEG", quality=85)
            return salida.getvalue()
    except FotoNoValida:
        raise
    except Exception as e:  # noqa: BLE001 - cualquier fallo de PIL = no es una imagen válida
        raise FotoNoValida("La foto debe ser una imagen JPG, PNG o WEBP") from e


def _guardar(tenant_id, datos: bytes) -> str:
    rel = f"{tenant_id}/fotos/{token_seguro(9)}.jpg"
    ruta = ajustes().almacen_ruta / rel
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_bytes(datos)
    return rel


def _grupos_de(db: Session, u: Usuario) -> set:
    return set(db.execute(select(GrupoMiembro.grupo_id).where(GrupoMiembro.tenant_id == u.tenant_id,
                                                               GrupoMiembro.usuario_id == u.id)).scalars())


def aprobadores(db: Session, u: Usuario) -> list[Usuario]:
    """Administradores, coordinadores y supervisores de sus grupos, activos y sin contarle a él."""
    grupos = _grupos_de(db, u)
    sups = set(db.execute(select(GrupoMiembro.usuario_id).where(GrupoMiembro.tenant_id == u.tenant_id, GrupoMiembro.supervisa.is_(True),
                                                                 GrupoMiembro.grupo_id.in_(grupos))).scalars()) if grupos else set()
    gente = db.execute(select(Usuario).where(Usuario.tenant_id == u.tenant_id, Usuario.activo.is_(True), Usuario.id != u.id)).scalars().all()
    return [x for x in gente if x.rol in ("admin", "coordinador") or (x.rol == "supervisor" and x.id in sups)]


def puede_aprobar(db: Session, quien: Usuario, u: Usuario) -> bool:
    return quien.id != u.id and any(x.id == quien.id for x in aprobadores(db, u))


def pendientes_para(db: Session, quien: Usuario) -> list[Usuario]:
    if quien.rol not in ("admin", "coordinador", "supervisor"):
        return []
    con_foto = db.execute(select(Usuario).where(Usuario.tenant_id == quien.tenant_id, Usuario.activo.is_(True),
                                                Usuario.foto_pendiente_ruta.is_not(None)).order_by(Usuario.foto_pendiente_en)).scalars().all()
    return [u for u in con_foto if puede_aprobar(db, quien, u)]


def subir(db: Session, tenant: Tenant, u: Usuario, datos: bytes) -> bool:
    """Guarda la foto como pendiente y avisa a quien puede aceptarla. Devuelve True si queda puesta ya (no hay nadie
    más que pueda aceptarla, p. ej. el único administrador)."""
    jpeg = procesar(datos)
    if u.foto_pendiente_ruta:
        adj.borrar_archivo(u.foto_pendiente_ruta)
    rel = _guardar(tenant.id, jpeg)
    quienes = aprobadores(db, u)
    if not quienes:
        if u.foto_ruta:
            adj.borrar_archivo(u.foto_ruta)
        u.foto_ruta, u.foto_pendiente_ruta, u.foto_pendiente_en = rel, None, None
        return True
    u.foto_pendiente_ruta, u.foto_pendiente_en = rel, datetime.now(timezone.utc)
    avisos.notificar_varios(db, tenant, quienes, f"Foto de perfil de {u.nombre} para revisar", "Acéptala o recházala.", "/equipo/fotos")
    return False


def aprobar(db: Session, tenant: Tenant, u: Usuario, quien: Usuario) -> None:
    if u.foto_ruta:
        adj.borrar_archivo(u.foto_ruta)
    u.foto_ruta, u.foto_pendiente_ruta, u.foto_pendiente_en = u.foto_pendiente_ruta, None, None
    avisos.notificar(db, tenant, u, "Tu foto de perfil está aceptada", f"La ha aceptado {quien.nombre}.", "/perfil")


def rechazar(db: Session, tenant: Tenant, u: Usuario, quien: Usuario, motivo: str = "") -> None:
    if u.foto_pendiente_ruta:
        adj.borrar_archivo(u.foto_pendiente_ruta)
    u.foto_pendiente_ruta, u.foto_pendiente_en = None, None
    avisos.notificar(db, tenant, u, "Tu foto de perfil no se ha aceptado", (motivo or f"La ha rechazado {quien.nombre}.")[:500], "/perfil")


def quitar(u: Usuario) -> None:
    """La persona quita su foto (y la pendiente, si la hay). Quitar no necesita aceptación."""
    for ruta in (u.foto_ruta, u.foto_pendiente_ruta):
        if ruta:
            adj.borrar_archivo(ruta)
    u.foto_ruta, u.foto_pendiente_ruta, u.foto_pendiente_en = None, None, None
