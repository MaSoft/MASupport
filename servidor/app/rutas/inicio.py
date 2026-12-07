"""Inicio de cada rol y la marca de la empresa (color y logotipo)."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from sqlalchemy import func, or_, select

from app.contexto import Sesion, sesion, tenant_actual
from app.modelos import Asistencia, Cita, Empresa, Tenant, Ticket, Usuario
from app.permisos import ROL_IT_INTERINO, es_gestion, filtro_asistencias, filtro_tickets
from app.servicios import tiempo
from app.servicios.adjuntos import ruta_absoluta
from app.servicios.tickets import ABIERTOS
from app.web import plantillas

router = APIRouter()
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def _oscurecer(color: str, factor: float = 0.7) -> str:
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return "#%02x%02x%02x" % (int(r * factor), int(g * factor), int(b * factor))


@router.get("/marca.css", include_in_schema=False)
def marca_css(tenant: Tenant = Depends(tenant_actual)):
    color = tenant.color if _COLOR.match(tenant.color or "") else "#1a3a5c"
    css = f":root {{ --marca: {color}; --marca-osc: {_oscurecer(color)}; }}\n"
    css += "".join(f".ancho-{n} {{ width: {n}%; }}\n" for n in range(0, 101, 5))
    return Response(css, media_type="text/css", headers={"Cache-Control": "public, max-age=3600"})


@router.get("/marca/logo", include_in_schema=False)
def logo(tenant: Tenant = Depends(tenant_actual)):
    if not tenant.logo_ruta:
        return Response(status_code=404)
    try:
        ruta = ruta_absoluta(tenant.logo_ruta)
    except ValueError:
        return Response(status_code=404)
    if not ruta.exists():
        return Response(status_code=404)
    return FileResponse(ruta, media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})


@router.get("/inicio", response_class=HTMLResponse)
def inicio(request: Request, s: Sesion = Depends(sesion)):
    if s.cliente:
        return RedirectResponse("/portal", status_code=303)
    if s.rol == "administracion":
        return RedirectResponse("/pedidos", status_code=303)
    if s.rol == ROL_IT_INTERINO:
        return RedirectResponse("/it-cliente", status_code=303)
    db = s.db
    ahora = datetime.now(timezone.utc)
    ctx: dict = {}
    if s.externo:
        asist = db.execute(select(Asistencia).where(filtro_asistencias(s), Asistencia.estado.in_(
            ("propuesta", "aceptada", "en_curso", "devuelta"))).order_by(Asistencia.fecha_prevista.asc().nulls_last())).scalars().all()
        ctx["asistencias"] = asist
        ctx["tickets"] = {t.id: t for t in db.execute(select(Ticket).where(Ticket.id.in_({a.ticket_id for a in asist}))).scalars()}
        ctx["empresas"] = {e.id: e for e in db.execute(select(Empresa).where(Empresa.id.in_({t.empresa_id for t in ctx["tickets"].values() if t.empresa_id}))).scalars()}
        return plantillas.respuesta(request, "inicio/externo.html", ctx)
    from app.servicios import sedes
    VT = sedes.vista_columna(s, Ticket.sede_id)  # sede elegida en la cabecera
    mios = db.execute(select(Ticket).where(filtro_tickets(s), VT, Ticket.asignado_id == s.uid, Ticket.estado.in_(ABIERTOS))
                      .order_by(Ticket.vence_resolucion.asc().nulls_last()).limit(12)).scalars().all()
    vencidos = db.execute(select(func.count()).select_from(Ticket).where(
        filtro_tickets(s), VT, Ticket.estado.in_(("nuevo", "abierto")), or_(
            (Ticket.primera_respuesta_en.is_(None)) & (Ticket.vence_respuesta < ahora), Ticket.vence_resolucion < ahora))).scalar()
    hoy = tiempo.hoy_local(s.tenant)
    a, b = tiempo.limites_dia(s.tenant, hoy)
    citas = db.execute(select(Cita).where(Cita.tenant_id == s.tid, Cita.usuario_id == s.uid, Cita.inicio >= a, Cita.inicio < b + timedelta(days=1))
                       .order_by(Cita.inicio)).scalars().all()
    from app.modelos import ConfiguracionEquipo, Equipo
    ctx["configs"] = db.execute(select(ConfiguracionEquipo, Equipo).join(Equipo, Equipo.id == ConfiguracionEquipo.equipo_id).where(
        ConfiguracionEquipo.tenant_id == s.tid, ConfiguracionEquipo.tecnico_id == s.uid, ConfiguracionEquipo.estado == "en_curso")
        .order_by(ConfiguracionEquipo.iniciada)).all()
    ctx.update({"mios": mios, "vencidos": vencidos, "citas": citas, "dia": tiempo.resumen_dia(db, s.tenant, s.usuario),
                "empresas": {e.id: e for e in db.execute(select(Empresa).where(Empresa.id.in_({t.empresa_id for t in mios if t.empresa_id}))).scalars()}})
    if es_gestion(s.rol) or s.rol == "supervisor":
        ctx["sin_asignar"] = db.execute(select(func.count()).select_from(Ticket).where(
            filtro_tickets(s), VT, Ticket.asignado_id.is_(None), Ticket.estado.in_(ABIERTOS))).scalar()
        ctx["abiertos"] = db.execute(select(func.count()).select_from(Ticket).where(filtro_tickets(s), VT, Ticket.estado.in_(ABIERTOS))).scalar()
        ctx["hoy_nuevos"] = db.execute(select(func.count()).select_from(Ticket).where(filtro_tickets(s), VT, Ticket.creado >= a)).scalar()
        ctx["por_validar"] = db.execute(select(func.count()).select_from(Asistencia).where(filtro_asistencias(s), sedes.vista_asistencia(s), Asistencia.estado == "terminada")).scalar()
        carga = db.execute(select(Usuario.nombre, func.count(Ticket.id)).join(Ticket, Ticket.asignado_id == Usuario.id).where(
            filtro_tickets(s), VT, Usuario.tenant_id == s.tid, Ticket.estado.in_(ABIERTOS)).group_by(Usuario.nombre).order_by(func.count(Ticket.id).desc()).limit(8)).all()
        ctx["carga"] = carga
        ctx["max_carga"] = max([c[1] for c in carga] or [1])
    return plantillas.respuesta(request, "inicio/staff.html", ctx)
