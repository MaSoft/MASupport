"""Subcontratas: autónomos (empresa de una persona) y empresas externas con varios técnicos, y su acceso."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select

from app.contexto import Sesion, requiere
from app.modelos import Asistencia, EmpresaExterna, Ticket, Usuario
from app.rutas.acceso import enviar_invitacion
from app.seguridad.sesiones import verificar_csrf
from app.servicios.auditoria import auditar
from app.web import plantillas, redirigir

router = APIRouter(prefix="/externas", dependencies=[Depends(verificar_csrf)])
gestion = requiere("admin", "coordinador")


# Asistencias que ya no cuentan como «de la subcontrata» al buscar sus tickets
ESTADOS_FUERA = ("anulada", "rechazada")


def _uuid(v):
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None


def _externa(s: Sesion, eid: str) -> EmpresaExterna:
    e = s.db.execute(select(EmpresaExterna).where(EmpresaExterna.tenant_id == s.tid, EmpresaExterna.id == _uuid(eid))).scalar_one_or_none()
    if e is None:
        raise HTTPException(404, "Subcontrata no encontrada")
    return e


def _rellenar(e: EmpresaExterna, f) -> str | None:
    nombre = str(f.get("nombre", "")).strip()[:160]
    if not nombre:
        return "Escribe el nombre"
    e.nombre = nombre
    e.tipo = "autonomo" if f.get("tipo") == "autonomo" else "empresa"
    e.nif = str(f.get("nif", "")).strip().upper()[:20]
    e.email = str(f.get("email", "")).strip().lower()[:254]
    e.telefono = str(f.get("telefono", "")).strip()[:40]
    e.zona = str(f.get("zona", "")).strip()[:160]
    e.notas = str(f.get("notas", "")).strip()[:5000]
    e.activo = f.get("activo", "1") == "1"
    return None


@router.get("", response_class=HTMLResponse)
def lista(request: Request, s: Sesion = Depends(gestion)):
    externas = s.db.execute(select(EmpresaExterna).where(EmpresaExterna.tenant_id == s.tid).order_by(EmpresaExterna.activo.desc(), EmpresaExterna.nombre)).scalars().all()
    activas = dict(s.db.execute(select(Asistencia.externa_id, func.count()).where(
        Asistencia.tenant_id == s.tid, Asistencia.estado.in_(("propuesta", "aceptada", "en_curso", "terminada", "devuelta"))).group_by(Asistencia.externa_id)).all())
    tecnicos = dict(s.db.execute(select(Usuario.externa_id, func.count()).where(Usuario.tenant_id == s.tid, Usuario.activo.is_(True),
                                                                                Usuario.externa_id.is_not(None)).group_by(Usuario.externa_id)).all())
    # 0.27.1: tickets abiertos con alguna asistencia (no anulada ni rechazada) de cada subcontrata, como «Abiertos» en Empresas
    from app.servicios.tickets import ABIERTOS
    tickets = dict(s.db.execute(
        select(Asistencia.externa_id, func.count(func.distinct(Asistencia.ticket_id)))
        .join(Ticket, Ticket.id == Asistencia.ticket_id)
        .where(Asistencia.tenant_id == s.tid, Asistencia.externa_id.is_not(None), Asistencia.estado.not_in(ESTADOS_FUERA),
               Ticket.estado.in_(ABIERTOS))
        .group_by(Asistencia.externa_id)).all())
    return plantillas.respuesta(request, "externos/lista.html", {"externas": externas, "activas": activas, "tecnicos": tecnicos,
                                                                  "tickets": tickets, "abiertos_qs": "&".join(f"estado={e}" for e in ABIERTOS)})


@router.post("/nueva")
async def crear(request: Request, s: Sesion = Depends(gestion)):
    f = await request.form()
    e = EmpresaExterna(tenant_id=s.tid, nombre="")
    error = _rellenar(e, f)
    if error:
        return redirigir("/externas", request, ("peligro", error))
    s.db.add(e)
    s.db.flush()
    auditar(s, "subcontrata_creada", "externa", e.id, nombre=e.nombre)
    s.db.commit()
    return redirigir(f"/externas/{e.id}", request, ("ok", "Subcontrata creada. Añade ahora quién entra a MASupport."))


@router.get("/{eid}", response_class=HTMLResponse)
def ficha(eid: str, request: Request, s: Sesion = Depends(gestion)):
    e = _externa(s, eid)
    personas = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.externa_id == e.id).order_by(Usuario.nombre)).scalars().all()
    asist = s.db.execute(select(Asistencia).where(Asistencia.tenant_id == s.tid, Asistencia.externa_id == e.id).order_by(Asistencia.creado.desc()).limit(20)).scalars().all()
    return plantillas.respuesta(request, "externos/ficha.html", {"e": e, "personas": personas, "asistencias": asist})


@router.post("/{eid}")
async def guardar(eid: str, request: Request, s: Sesion = Depends(gestion)):
    e = _externa(s, eid)
    error = _rellenar(e, await request.form())
    if error:
        return redirigir(f"/externas/{e.id}", request, ("peligro", error))
    if not e.activo:
        for u in s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.externa_id == e.id)).scalars():
            u.activo = False
    auditar(s, "subcontrata_modificada", "externa", e.id)
    s.db.commit()
    return redirigir(f"/externas/{e.id}", request, ("ok", "Guardado"))


@router.post("/{eid}/personas")
async def anadir_persona(eid: str, request: Request, s: Sesion = Depends(gestion)):
    e = _externa(s, eid)
    f = await request.form()
    nombre = str(f.get("nombre", "")).strip()[:120]
    email = str(f.get("email", "")).strip().lower()[:254]
    rol = "externo_responsable" if f.get("rol") == "externo_responsable" or e.tipo == "autonomo" else "externo_tecnico"
    if not nombre or "@" not in email:
        return redirigir(f"/externas/{e.id}", request, ("peligro", "Escribe el nombre y un correo válido"))
    if s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.email == email)).scalar_one_or_none():
        return redirigir(f"/externas/{e.id}", request, ("peligro", "Ese correo ya tiene usuario"))
    u = Usuario(tenant_id=s.tid, email=email, nombre=nombre, rol=rol, externa_id=e.id, telefono=str(f.get("telefono", "")).strip()[:40])
    s.db.add(u)
    s.db.flush()
    enviar_invitacion(s.db, s.tenant, u)
    auditar(s, "usuario_externo_creado", "usuario", u.id, rol=rol, externa=e.nombre)
    s.db.commit()
    return redirigir(f"/externas/{e.id}", request, ("ok", f"Invitación enviada a {email}"))


@router.post("/{eid}/personas/{uid}/baja")
def baja_persona(eid: str, uid: str, request: Request, s: Sesion = Depends(gestion)):
    e = _externa(s, eid)
    u = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.externa_id == e.id, Usuario.id == _uuid(uid))).scalar_one_or_none()
    if u is not None:
        u.activo = not u.activo
        from app.servicios.tickets import ahora
        u.sesiones_validas_desde = ahora()
        auditar(s, "usuario_externo_" + ("alta" if u.activo else "baja"), "usuario", u.id)
        s.db.commit()
    return redirigir(f"/externas/{e.id}", request, ("ok", "Cambiado"))
