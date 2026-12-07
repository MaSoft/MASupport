"""Documentación al personal: envíos de administración y lo recibido por cada persona (solo en la web, no en la APK).

Quién envía: administrador y administración. Quién recibe: los grupos que el administrador deja visibles en Ajustes.
Cada uno ve solo lo suyo; administración ve todos los envíos con su registro de lectura y aceptación.
"""

from __future__ import annotations

import csv
import io
import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import func, select

from app.contexto import Sesion, requiere
from app.modelos import Documento, DocumentoDestinatario, Usuario
from app.permisos import NOMBRES_ROL, ROLES_EQUIPO, ROLES_EXTERNOS
from app.seguridad.sesiones import verificar_csrf
from app.servicios import adjuntos as adj
from app.servicios import documentacion as doc
from app.servicios.auditoria import auditar
from app.web import plantillas, redirigir

router = APIRouter(prefix="/documentacion", dependencies=[Depends(verificar_csrf)])
personal = requiere(*(ROLES_EQUIPO + ROLES_EXTERNOS))


def _activa(s: Sesion) -> None:
    if not (doc.puede_enviar(s.tenant, s.rol) or doc.puede_recibir(s.tenant, s.rol)):
        raise HTTPException(404, "Esta sección no está disponible")


def _documento(s: Sesion, did: str) -> tuple[Documento, DocumentoDestinatario | None]:
    """El documento si lo puede ver: quien envía (administración) cualquiera; el resto, solo si es destinatario."""
    _activa(s)
    try:
        d = s.db.execute(select(Documento).where(Documento.tenant_id == s.tid, Documento.id == uuid.UUID(did))).scalar_one_or_none()
    except ValueError:
        d = None
    dd = doc.destinatario(s.db, d, s.uid) if d is not None else None
    if d is None or (dd is None and not doc.puede_enviar(s.tenant, s.rol)):
        raise HTTPException(404, "Documento no encontrado")
    return d, dd


@router.get("", response_class=HTMLResponse)
def lista(request: Request, ver: str = "", s: Sesion = Depends(personal)):
    _activa(s)
    envia, recibe = doc.puede_enviar(s.tenant, s.rol), doc.puede_recibir(s.tenant, s.rol)
    ver = ver if ver in ("recibidos", "enviados") else ("enviados" if envia else "recibidos")
    if ver == "enviados" and not envia:
        ver = "recibidos"
    ctx = {"ver": ver, "envia": envia, "recibe": recibe, "TIPOS": doc.TIPOS}
    if ver == "enviados":
        enviados = s.db.execute(select(Documento).where(Documento.tenant_id == s.tid).order_by(Documento.creado.desc()).limit(500)).scalars().all()
        cuentas = {}
        if enviados:
            filas = s.db.execute(select(DocumentoDestinatario.documento_id, func.count(), func.count(DocumentoDestinatario.leido_en),
                                        func.count(DocumentoDestinatario.respuesta_en)).where(
                DocumentoDestinatario.documento_id.in_([d.id for d in enviados])).group_by(DocumentoDestinatario.documento_id)).all()
            cuentas = {f[0]: {"total": f[1], "leidos": f[2], "respondidos": f[3]} for f in filas}
        autores = {u.id: u for u in s.db.execute(select(Usuario).where(Usuario.id.in_({d.enviado_por_id for d in enviados if d.enviado_por_id}))).scalars()} if enviados else {}
        ctx |= {"enviados": enviados, "cuentas": cuentas, "autores": autores}
    else:
        filas = s.db.execute(select(Documento, DocumentoDestinatario).join(DocumentoDestinatario, DocumentoDestinatario.documento_id == Documento.id)
                             .where(Documento.tenant_id == s.tid, DocumentoDestinatario.usuario_id == s.uid)
                             .order_by(Documento.creado.desc()).limit(500)).all()
        ctx |= {"recibidos": filas, "pendiente": doc.pendiente}
    return plantillas.respuesta(request, "documentacion/lista.html", ctx)


@router.get("/nuevo", response_class=HTMLResponse)
def form_nuevo(request: Request, s: Sesion = Depends(personal)):
    if not doc.puede_enviar(s.tenant, s.rol):
        raise HTTPException(404, "Esta sección no está disponible")
    personas = doc.posibles_destinatarios(s.db, s.tenant)
    return plantillas.respuesta(request, "documentacion/nuevo.html", {
        "TIPOS": doc.TIPOS, "personas": personas, "NOMBRES_ROL": NOMBRES_ROL, "ROLES_EXTERNOS": ROLES_EXTERNOS,
        "GRUPOS": {g: (nombre, roles) for g, (nombre, roles) in doc.GRUPOS.items() if set(roles) & doc.roles_destinatarios(s.tenant)},
        "extensiones": ", ".join(sorted(doc.EXTENSIONES))})


@router.post("/nuevo")
async def enviar(request: Request, s: Sesion = Depends(personal)):
    if not doc.puede_enviar(s.tenant, s.rol):
        raise HTTPException(404, "Esta sección no está disponible")
    f = await request.form()
    ids = set()
    for v in f.getlist("para"):
        try:
            ids.add(uuid.UUID(str(v)))
        except ValueError:
            pass
    # Grupos enteros: todas las personas visibles de esos roles.
    grupos = {g for g in f.getlist("grupo") if g in doc.GRUPOS}
    if grupos:
        roles = {r for g in grupos for r in doc.GRUPOS[g][1]}
        ids |= {u.id for u in doc.posibles_destinatarios(s.db, s.tenant) if u.rol in roles}
    archivo = None
    subido = f.get("archivo")
    if getattr(subido, "filename", ""):
        archivo = (subido.filename, await subido.read())
    try:
        d = doc.enviar(s.db, s.tenant, s.usuario, tipo=str(f.get("tipo", "")), titulo=str(f.get("titulo", "")), texto=str(f.get("texto", "")),
                       pide_aceptacion=f.get("pide_aceptacion") == "1", destinatarios_ids=ids, archivo=archivo)
    except doc.ErrorDocumento as e:
        s.db.rollback()
        return redirigir("/documentacion/nuevo", request, ("peligro", str(e)))
    n = s.db.execute(select(func.count()).select_from(DocumentoDestinatario).where(DocumentoDestinatario.documento_id == d.id)).scalar()
    auditar(s, "documento_enviado", "documento", d.id, tipo=d.tipo, titulo=d.titulo, destinatarios=n, archivo=d.archivo_nombre)
    s.db.commit()
    return redirigir(f"/documentacion/{d.id}", request, ("ok", f"Enviado a {n} {'persona' if n == 1 else 'personas'}"))


@router.get("/{did}", response_class=HTMLResponse)
def ficha(did: str, request: Request, s: Sesion = Depends(personal)):
    d, dd = _documento(s, did)
    if dd is not None and d.retirado_en is None and dd.abierto_en is None:
        doc.marcar_abierto(dd)
        s.db.commit()
    ctx = {"d": d, "dd": dd, "TIPOS": doc.TIPOS, "envia": doc.puede_enviar(s.tenant, s.rol),
           "autor": s.db.get(Usuario, d.enviado_por_id) if d.enviado_por_id else None}
    if ctx["envia"]:
        filas = s.db.execute(select(DocumentoDestinatario, Usuario).join(Usuario, Usuario.id == DocumentoDestinatario.usuario_id)
                             .where(DocumentoDestinatario.documento_id == d.id).order_by(Usuario.nombre)).all()
        ctx |= {"registro": filas, "NOMBRES_ROL": NOMBRES_ROL}
    return plantillas.respuesta(request, "documentacion/ficha.html", ctx)


@router.get("/{did}/archivo")
def archivo(did: str, s: Sesion = Depends(personal)):
    d, dd = _documento(s, did)
    if not d.archivo_ruta or (d.retirado_en is not None and dd is not None and not doc.puede_enviar(s.tenant, s.rol)):
        raise HTTPException(404, "El archivo no está disponible")
    try:
        datos = doc.leer_archivo(d)
    except (OSError, adj.AdjuntoNoValido, doc.ErrorDocumento):
        raise HTTPException(404, "El archivo no está disponible") from None
    if dd is not None:
        doc.marcar_abierto(dd)
    auditar(s, "documento_descargado", "documento", d.id, archivo=d.archivo_nombre)
    s.db.commit()
    return Response(datos, media_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(d.archivo_nombre)}",
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.post("/{did}/leido")
def leido(did: str, request: Request, s: Sesion = Depends(personal)):
    d, dd = _documento(s, did)
    if dd is None or d.retirado_en is not None:
        raise HTTPException(404, "Documento no encontrado")
    if doc.marcar_leido(dd, s.ip):
        auditar(s, "documento_leido", "documento", d.id)
        s.db.commit()
    return redirigir(f"/documentacion/{d.id}", request, ("ok", "Marcado como leído"))


@router.post("/{did}/responder")
async def responder(did: str, request: Request, s: Sesion = Depends(personal)):
    d, dd = _documento(s, did)
    if dd is None or d.retirado_en is not None:
        raise HTTPException(404, "Documento no encontrado")
    f = await request.form()
    try:
        doc.responder(d, dd, str(f.get("respuesta", "")), str(f.get("comentario", "")), s.ip)
    except doc.ErrorDocumento as e:
        return redirigir(f"/documentacion/{d.id}", request, ("peligro", str(e)))
    auditar(s, "documento_" + dd.respuesta, "documento", d.id)
    if dd.respuesta == "no_conforme" and d.enviado_por_id:
        from app.servicios import avisos
        avisos.notificar(s.db, s.tenant, s.db.get(Usuario, d.enviado_por_id), f"No conforme: {d.titulo}",
                         f"{s.usuario.nombre}: {dd.comentario[:300]}", f"/documentacion/{d.id}")
    s.db.commit()
    return redirigir(f"/documentacion/{d.id}", request, ("ok", "Aceptado" if dd.respuesta == "acepto" else "Enviado: no conforme"))


@router.post("/{did}/retirar")
def retirar(did: str, request: Request, s: Sesion = Depends(personal)):
    d, _dd = _documento(s, did)
    if not doc.puede_enviar(s.tenant, s.rol):
        raise HTTPException(403, "No puedes retirar documentos")
    if d.retirado_en is None:
        d.retirado_en, d.retirado_por_id = doc.ahora(), s.uid
        auditar(s, "documento_retirado", "documento", d.id, titulo=d.titulo)
        s.db.commit()
    return redirigir(f"/documentacion/{d.id}", request, ("ok", "Retirado: los destinatarios ya no pueden abrirlo; el registro se conserva"))


@router.get("/{did}/registro.csv")
def registro_csv(did: str, request: Request, s: Sesion = Depends(personal)):
    d, _dd = _documento(s, did)
    if not doc.puede_enviar(s.tenant, s.rol):
        raise HTTPException(404, "Documento no encontrado")
    from app.servicios.tiempo import zona
    z = zona(s.tenant)

    def f(x):
        return x.astimezone(z).strftime("%d/%m/%Y %H:%M:%S") if x else ""

    salida = io.StringIO()
    w = csv.writer(salida, delimiter=";")
    w.writerow(["Documento", d.titulo, "Tipo", doc.TIPOS.get(d.tipo, d.tipo), "Enviado", f(d.creado), "Huella SHA-256", d.archivo_sha256])
    w.writerow([])
    w.writerow(["Persona", "Correo", "Abierto", "Leído", "IP lectura", "Respuesta", "Fecha respuesta", "IP respuesta", "Comentario"])
    for dd, u in s.db.execute(select(DocumentoDestinatario, Usuario).join(Usuario, Usuario.id == DocumentoDestinatario.usuario_id)
                              .where(DocumentoDestinatario.documento_id == d.id).order_by(Usuario.nombre)).all():
        w.writerow([u.nombre, u.email, f(dd.abierto_en), f(dd.leido_en), dd.leido_ip,
                    {"acepto": "Acepto", "no_conforme": "No conforme"}.get(dd.respuesta, ""), f(dd.respuesta_en), dd.respuesta_ip, dd.comentario])
    auditar(s, "documento_registro_exportado", "documento", d.id)
    s.db.commit()
    return Response("﻿" + salida.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote('registro_' + d.titulo[:60] + '.csv')}"})
