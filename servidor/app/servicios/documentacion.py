"""Documentación al personal: administración (y el administrador) envía nóminas, avisos de vacaciones e información
administrativa; cada destinatario confirma «He leído» y, si se pide, «Acepto / Recibí conforme» o «No conforme».

- Queda la fecha y hora de cada paso y la IP: es la prueba de la entrega del recibo de salarios (art. 29.1 ET) y de los
  avisos. No es una firma electrónica cualificada.
- Las nóminas solo a personal propio y de una en una (una persona por nómina): a una subcontrata no se le paga nómina.
- Archivos cifrados en el almacén (RGPD art. 32.1.a) y accesibles solo por el destinatario y por administración.
- Los avisos a las personas respetan su horario (desconexión digital, art. 88 LOPDGDD).
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ajustes_empresa import ajuste
from app.config import ajustes
from app.modelos import Documento, DocumentoDestinatario, Tenant, Usuario
from app.permisos import ROLES_EXTERNOS
from app.seguridad.cifrado import cifrar_bytes, descifrar_bytes
from app.servicios import adjuntos as adj

TIPOS = {"nomina": "Nómina", "vacaciones": "Vacaciones", "aviso": "Aviso", "informacion": "Información administrativa", "otro": "Otro"}
# Grupos que el administrador puede ocultar en Ajustes, con los roles que abarca cada uno.
GRUPOS = {"tecnicos": ("Técnicos y supervisores", ("tecnico", "supervisor")), "coordinacion": ("Coordinación", ("coordinador",)),
          "administracion": ("Administración", ("administracion",)), "subcontratas": ("Subcontratas", ROLES_EXTERNOS)}
ROLES_ENVIAN = ("admin", "administracion")
# Tipos de archivo admitidos (documentos e imágenes; nada comprimido ni ejecutable).
EXTENSIONES = {"pdf", "png", "jpg", "jpeg", "webp", "doc", "docx", "xls", "xlsx", "odt", "ods", "txt"}
CONTEXTO = "documento"


class ErrorDocumento(ValueError):
    pass


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def activa(tenant: Tenant) -> bool:
    return bool(ajuste(tenant, "documentacion_activa"))


def roles_destinatarios(tenant: Tenant) -> set[str]:
    grupos = ajuste(tenant, "documentacion_grupos") or []
    return {r for g in grupos if g in GRUPOS for r in GRUPOS[g][1]}


def puede_enviar(tenant: Tenant, rol: str) -> bool:
    return activa(tenant) and rol in ROLES_ENVIAN


def puede_recibir(tenant: Tenant, rol: str) -> bool:
    return activa(tenant) and rol in roles_destinatarios(tenant)


def posibles_destinatarios(db: Session, tenant: Tenant) -> list[Usuario]:
    return list(db.execute(select(Usuario).where(Usuario.tenant_id == tenant.id, Usuario.activo.is_(True),
                                                 Usuario.rol.in_(roles_destinatarios(tenant)))
                           .order_by(Usuario.nombre)).scalars())


def _guardar_archivo(tenant: Tenant, nombre: str, datos: bytes) -> dict:
    nombre = adj.nombre_seguro(nombre)
    ext = adj.extension(nombre)
    if ext not in EXTENSIONES:
        raise ErrorDocumento(f"No se admiten archivos .{ext or 'sin extensión'}: PDF, imagen, Word, Excel, OpenDocument o texto")
    if not datos:
        raise ErrorDocumento("El archivo está vacío")
    if len(datos) > ajustes().adjunto_max_bytes:
        raise ErrorDocumento(f"Supera el máximo de {ajustes().adjunto_max_bytes // (1024 * 1024)} MB")
    relativa = Path(str(tenant.id)) / "documentos" / uuid.uuid4().hex
    ruta = ajustes().almacen_ruta / relativa
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_bytes(cifrar_bytes(datos, CONTEXTO))
    return {"archivo_nombre": nombre, "archivo_mime": adj.PERMITIDAS[ext], "archivo_tamano": len(datos),
            "archivo_ruta": relativa.as_posix(), "archivo_sha256": hashlib.sha256(datos).hexdigest()}


def leer_archivo(d: Documento) -> bytes:
    datos = descifrar_bytes(adj.ruta_absoluta(d.archivo_ruta).read_bytes(), CONTEXTO)
    if datos is None:
        raise ErrorDocumento("El archivo no se puede descifrar")
    return datos


def enviar(db: Session, tenant: Tenant, autor: Usuario, *, tipo: str, titulo: str, texto: str, pide_aceptacion: bool,
           destinatarios_ids: set, archivo: tuple[str, bytes] | None) -> Documento:
    if not puede_enviar(tenant, autor.rol):
        raise ErrorDocumento("No puedes enviar documentación")
    titulo, texto = titulo.strip()[:200], texto.strip()[:20000]
    if tipo not in TIPOS:
        raise ErrorDocumento("Elige el tipo de documento")
    if not titulo:
        raise ErrorDocumento("Escribe el título")
    if not texto and not archivo:
        raise ErrorDocumento("Escribe el texto o adjunta un archivo")
    validos = {u.id: u for u in posibles_destinatarios(db, tenant)}
    elegidos = [validos[i] for i in destinatarios_ids if i in validos]
    if not elegidos:
        raise ErrorDocumento("Elige al menos un destinatario")
    if tipo == "nomina":
        if len(elegidos) != 1:
            raise ErrorDocumento("Una nómina es personal: envíala a una sola persona")
        if elegidos[0].rol in ROLES_EXTERNOS:
            raise ErrorDocumento("Las nóminas solo son para el personal propio, no para subcontratas")
    if archivo:
        try:
            adj.comprobar_espacio(db, tenant, len(archivo[1] or b""))
        except adj.AdjuntoNoValido as e:
            raise ErrorDocumento(str(e)) from None
    d = Documento(tenant_id=tenant.id, tipo=tipo, titulo=titulo, texto=texto, pide_aceptacion=pide_aceptacion,
                  enviado_por_id=autor.id, **(_guardar_archivo(tenant, *archivo) if archivo else {}))
    db.add(d)
    db.flush()
    from app.servicios import avisos
    for u in elegidos:
        db.add(DocumentoDestinatario(tenant_id=tenant.id, documento_id=d.id, usuario_id=u.id))
        avisos.notificar(db, tenant, u, f"Documento nuevo: {titulo}", TIPOS[tipo], f"/documentacion/{d.id}")
    return d


def destinatario(db: Session, d: Documento, usuario_id) -> DocumentoDestinatario | None:
    return db.execute(select(DocumentoDestinatario).where(DocumentoDestinatario.documento_id == d.id,
                                                          DocumentoDestinatario.usuario_id == usuario_id)).scalar_one_or_none()


def marcar_abierto(dd: DocumentoDestinatario) -> None:
    if dd.abierto_en is None:
        dd.abierto_en = ahora()


def marcar_leido(dd: DocumentoDestinatario, ip: str | None) -> bool:
    if dd.leido_en is not None:
        return False
    marcar_abierto(dd)
    dd.leido_en, dd.leido_ip = ahora(), (ip or "")[:45]
    return True


def responder(d: Documento, dd: DocumentoDestinatario, respuesta: str, comentario: str, ip: str | None) -> None:
    if not d.pide_aceptacion:
        raise ErrorDocumento("Este documento no pide aceptación")
    if dd.respuesta:
        raise ErrorDocumento("Ya respondiste a este documento")
    if respuesta not in ("acepto", "no_conforme"):
        raise ErrorDocumento("Respuesta no válida")
    comentario = comentario.strip()[:2000]
    if respuesta == "no_conforme" and not comentario:
        raise ErrorDocumento("Explica por qué no estás conforme")
    marcar_leido(dd, ip)
    dd.respuesta, dd.respuesta_en, dd.respuesta_ip, dd.comentario = respuesta, ahora(), (ip or "")[:45], comentario


def pendiente(d: Documento, dd: DocumentoDestinatario) -> bool:
    return d.retirado_en is None and (dd.leido_en is None or (d.pide_aceptacion and not dd.respuesta))


def avisar_sin_leer(db: Session, tenant: Tenant) -> int:
    """A los N días, un aviso a quien lo envió y a administración por cada documento con personas que no lo han leído."""
    if not activa(tenant):
        return 0
    limite = ahora() - timedelta(days=int(ajuste(tenant, "documentacion_aviso_dias") or 7))
    filas = db.execute(select(DocumentoDestinatario, Documento).join(Documento, Documento.id == DocumentoDestinatario.documento_id).where(
        DocumentoDestinatario.tenant_id == tenant.id, DocumentoDestinatario.leido_en.is_(None),
        DocumentoDestinatario.aviso_sin_leer_en.is_(None), Documento.retirado_en.is_(None), Documento.creado < limite)).all()
    por_documento: dict = {}
    for dd, d in filas:
        por_documento.setdefault(d.id, (d, []))[1].append(dd)
    if not por_documento:
        return 0
    from app.servicios import avisos
    administracion = list(db.execute(select(Usuario).where(Usuario.tenant_id == tenant.id, Usuario.activo.is_(True),
                                                           Usuario.rol == "administracion")).scalars())
    for d, lista in por_documento.values():
        nombres = [u.nombre for u in db.execute(select(Usuario).where(Usuario.id.in_([x.usuario_id for x in lista]))).scalars()]
        avisados = administracion + ([db.get(Usuario, d.enviado_por_id)] if d.enviado_por_id else [])
        avisos.notificar_varios(db, tenant, avisados, f"No leído: {d.titulo}",
                                f"Sin leer tras {ajuste(tenant, 'documentacion_aviso_dias')} días: " + ", ".join(sorted(nombres)),
                                f"/documentacion/{d.id}")
        for dd in lista:
            dd.aviso_sin_leer_en = ahora()
    return len(por_documento)
