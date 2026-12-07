"""Campana de avisos."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select, update

from app.contexto import Sesion, sesion
from app.modelos import Notificacion
from app.seguridad.sesiones import verificar_csrf
from app.web import plantillas, redirigir

router = APIRouter(prefix="/avisos", dependencies=[Depends(verificar_csrf)])


@router.get("/lista", response_class=HTMLResponse)
def lista(request: Request, s: Sesion = Depends(sesion)):
    avisos = s.db.execute(select(Notificacion).where(Notificacion.tenant_id == s.tid, Notificacion.usuario_id == s.uid)
                          .order_by(Notificacion.creado.desc()).limit(20)).scalars().all()
    return plantillas.respuesta(request, "_avisos.html", {"avisos": avisos})


@router.get("/{aviso_id}")
def abrir(aviso_id: str, request: Request, s: Sesion = Depends(sesion)):
    try:
        n = s.db.execute(select(Notificacion).where(Notificacion.tenant_id == s.tid, Notificacion.usuario_id == s.uid,
                                                    Notificacion.id == uuid.UUID(aviso_id))).scalar_one_or_none()
    except ValueError:
        n = None
    if n is None:
        return redirigir("/inicio", request)
    n.leida = True
    s.db.commit()
    destino = n.enlace if n.enlace.startswith("/") and not n.enlace.startswith("//") else "/inicio"
    return redirigir(destino, request)


@router.post("/leidas")
def todas_leidas(request: Request, s: Sesion = Depends(sesion)):
    s.db.execute(update(Notificacion).where(Notificacion.tenant_id == s.tid, Notificacion.usuario_id == s.uid).values(leida=True))
    s.db.commit()
    return redirigir("/inicio", request)
