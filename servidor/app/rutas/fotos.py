"""Fotos de perfil del personal: subir y quitar la propia (Mi perfil), aceptar o rechazar las de otros y servirlas."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy import select

from app.contexto import Sesion, sesion
from app.modelos import Usuario
from app.seguridad.sesiones import verificar_csrf
from app.servicios import adjuntos as adj
from app.servicios import fotos
from app.servicios.auditoria import auditar
from app.web import plantillas, redirigir

router = APIRouter(dependencies=[Depends(verificar_csrf)])


def _sin_clientes(s: Sesion) -> None:
    if s.cliente:
        raise HTTPException(404)


def _persona(s: Sesion, uid: str) -> Usuario:
    try:
        u = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.id == uuid.UUID(uid))).scalar_one_or_none()
    except ValueError:
        u = None
    if u is None:
        raise HTTPException(404)
    return u


def _archivo(ruta: str | None):
    if not ruta:
        raise HTTPException(404)
    try:
        p = adj.ruta_absoluta(ruta)
    except adj.AdjuntoNoValido:
        raise HTTPException(404) from None
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.post("/perfil/foto")
async def subir(request: Request, s: Sesion = Depends(sesion)):
    _sin_clientes(s)
    f = await request.form()
    archivo = f.get("foto")
    datos = await archivo.read() if getattr(archivo, "filename", "") else b""
    try:
        directa = fotos.subir(s.db, s.tenant, s.usuario, datos)
    except fotos.FotoNoValida as e:
        return redirigir("/perfil", request, ("peligro", str(e)))
    auditar(s, "foto_perfil_subida", "usuario", s.uid, directa=directa)
    s.db.commit()
    return redirigir("/perfil", request, ("ok", "Foto puesta" if directa else "Foto enviada: se verá cuando la acepten"))


@router.post("/perfil/foto/quitar")
def quitar(request: Request, s: Sesion = Depends(sesion)):
    _sin_clientes(s)
    fotos.quitar(s.usuario)
    auditar(s, "foto_perfil_quitada", "usuario", s.uid)
    s.db.commit()
    return redirigir("/perfil", request, ("ok", "Foto quitada"))


@router.get("/equipo/foto/{uid}")
def ver(uid: str, s: Sesion = Depends(sesion)):
    _sin_clientes(s)
    return _archivo(_persona(s, uid).foto_ruta)


@router.get("/equipo/foto/{uid}/pendiente")
def ver_pendiente(uid: str, s: Sesion = Depends(sesion)):
    u = _persona(s, uid)
    if u.id != s.uid and not fotos.puede_aprobar(s.db, s.usuario, u):
        raise HTTPException(404)
    return _archivo(u.foto_pendiente_ruta)


@router.get("/equipo/fotos", response_class=HTMLResponse)
def pendientes(request: Request, s: Sesion = Depends(sesion)):
    if s.rol not in ("admin", "coordinador", "supervisor"):
        raise HTTPException(404)
    return plantillas.respuesta(request, "perfil/fotos_pendientes.html", {"lista": fotos.pendientes_para(s.db, s.usuario)})


@router.post("/equipo/fotos/{uid}")
async def decidir(uid: str, request: Request, s: Sesion = Depends(sesion)):
    u = _persona(s, uid)
    if not u.foto_pendiente_ruta or not fotos.puede_aprobar(s.db, s.usuario, u):
        return redirigir("/equipo/fotos", request, ("peligro", "Esa foto ya no está pendiente"))
    f = await request.form()
    if f.get("accion") == "aceptar":
        fotos.aprobar(s.db, s.tenant, u, s.usuario)
        auditar(s, "foto_perfil_aceptada", "usuario", u.id)
        aviso = ("ok", f"Foto de {u.nombre} aceptada")
    else:
        motivo = str(f.get("motivo", "")).strip()[:300]
        fotos.rechazar(s.db, s.tenant, u, s.usuario, motivo)
        auditar(s, "foto_perfil_rechazada", "usuario", u.id, motivo=motivo)
        aviso = ("ok", f"Foto de {u.nombre} rechazada")
    s.db.commit()
    return redirigir("/equipo/fotos", request, aviso)
