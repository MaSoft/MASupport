"""Control horario (registro diario de jornada): fichar, mi registro, correcciones, vista de coordinación,
exportación y acceso temporal de la Inspección de Trabajo."""

from __future__ import annotations

import uuid
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ajustes_empresa import ajuste
from app.bd import fijar_tenant, get_db
from app.contexto import Sesion, requiere, tenant_actual
from app.limites import limitador
from app.modelos import TIPOS_FICHAJE, CorreccionFichaje, Tenant, Usuario
from app.permisos import ROL_ADMINISTRACION, ROLES_EQUIPO, ROLES_JORNADA
from app.seguridad.sesiones import verificar_csrf
from app.servicios import fichajes as fsvc
from app.servicios.auditoria import auditar, auditar_sin_sesion
from app.web import local_a_utc, plantillas, redirigir

router = APIRouter(dependencies=[Depends(verificar_csrf)])
router_publico = APIRouter()
equipo = requiere(*ROLES_EQUIPO)
gestion = requiere(*ROLES_JORNADA)


def _volver(request: Request, defecto: str = "/inicio") -> str:
    from urllib.parse import urlsplit
    ruta = urlsplit(request.headers.get("referer") or "").path
    return ruta if ruta.startswith("/") and not ruta.startswith("//") else defecto


def _mes(valor: str, tenant: Tenant) -> tuple[int, int]:
    try:
        a, m = (int(x) for x in valor.split("-")[:2])
        if 2000 <= a <= 2100 and 1 <= m <= 12:
            return a, m
    except ValueError:
        pass
    hoy = fsvc.date_local(tenant)
    return hoy.year, hoy.month


def _limites_mes(a: int, m: int) -> tuple[date, date]:
    desde = date(a, m, 1)
    return desde, date(a + (m == 12), m % 12 + 1, 1) - timedelta(days=1)


def _fecha(v, defecto: date) -> date:
    try:
        return date.fromisoformat(str(v)) if v else defecto
    except ValueError:
        return defecto


@router.post("/fichaje/{accion}")
async def fichar(accion: str, request: Request, s: Sesion = Depends(equipo)):
    f = await request.form()
    try:
        fsvc.registrar(s.db, s.tenant, s.usuario, accion, origen="web", ip=s.ip, motivo=str(f.get("motivo", ""))[:300])
    except fsvc.ErrorFichaje as e:
        return redirigir(_volver(request), request, ("aviso", str(e)))
    s.db.commit()
    textos = {"entrada": "Jornada iniciada", "pausa": "Pausa iniciada: no cuenta como trabajo", "reanudar": "Jornada reanudada",
              "salida": "Jornada finalizada"}
    return redirigir(_volver(request), request, ("ok", textos[accion]))


@router.get("/control-horario", response_class=HTMLResponse)
def mi_registro(request: Request, mes: str = "", s: Sesion = Depends(equipo)):
    a, m = _mes(mes, s.tenant)
    desde, hasta = _limites_mes(a, m)
    js = fsvc.jornadas(s.db, s.tenant, s.uid, desde, hasta)
    correcciones = s.db.execute(select(CorreccionFichaje).where(CorreccionFichaje.tenant_id == s.tid, CorreccionFichaje.usuario_id == s.uid)
                                .order_by(CorreccionFichaje.creado.desc()).limit(30)).scalars().all()
    anterior = (desde - timedelta(days=1)).strftime("%Y-%m")
    siguiente = (hasta + timedelta(days=1)).strftime("%Y-%m")
    return plantillas.respuesta(request, "fichajes/mi_registro.html", {
        "js": list(reversed(js)), "r": fsvc.resumen(js), "mes": f"{a}-{m:02d}", "desde": desde, "anterior": anterior, "siguiente": siguiente,
        "estado_f": fsvc.estado(s.db, s.tenant, s.usuario), "aplica": fsvc.aplica(s.tenant, s.usuario), "correcciones": correcciones,
        "describir": lambda c: fsvc.describir(c, s.db, s.tenant), "puede_resolver": fsvc.puede_resolver, "TIPOS_FICHAJE": TIPOS_FICHAJE,
        "hm": fsvc.hm, "integra": fsvc.verificar_cadena(s.db, s.tid, s.uid), "persona": s.usuario, "es_otro": False})


@router.get("/control-horario/mes.pdf")
def pdf_mes(mes: str = "", usuario: str = "", s: Sesion = Depends(equipo)):
    persona = s.usuario
    if usuario and usuario != str(s.uid):
        if s.rol not in ROLES_JORNADA:
            raise HTTPException(403)
        persona = _persona(s, usuario)
    a, m = _mes(mes, s.tenant)
    datos = fsvc.pdf_mes(s.db, s.tenant, persona, a, m)
    return Response(datos, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="jornada-{a}-{m:02d}.pdf"', "Cache-Control": "no-store"})


def _persona(s: Sesion, uid: str) -> Usuario:
    try:
        ident = uuid.UUID(uid)
    except ValueError:
        raise HTTPException(404) from None
    u = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.id == ident, Usuario.rol.in_(ROLES_EQUIPO))).scalar_one_or_none()
    if u is None:
        raise HTTPException(404, "Persona no encontrada")
    return u


@router.post("/control-horario/correcciones")
async def pedir_correccion(request: Request, s: Sesion = Depends(equipo)):
    f = await request.form()
    persona = s.usuario
    if f.get("usuario_id") and str(f.get("usuario_id")) != str(s.uid):
        if s.rol not in ROLES_JORNADA:
            raise HTTPException(403)
        persona = _persona(s, str(f.get("usuario_id")))
    accion = str(f.get("accion", ""))
    momento = local_a_utc(str(f.get("fecha", "")), str(f.get("hora", "")), request) if accion == "anadir" else None
    fid = None
    if accion == "anular":
        try:
            fid = uuid.UUID(str(f.get("fichaje_id")))
        except ValueError:
            fid = None
    try:
        c = fsvc.solicitar(s.db, s.tenant, s.usuario, persona, accion, str(f.get("motivo", "")), tipo=str(f.get("tipo", "")),
                           momento=momento, fichaje_id=fid)
    except fsvc.ErrorFichaje as e:
        return redirigir(_volver(request, "/control-horario"), request, ("peligro", str(e)))
    auditar(s, "fichaje_correccion_pedida", "usuario", persona.id, correccion=str(c.id), tipo_correccion=accion)
    s.db.commit()
    quien = "coordinación o Administración" if persona.id == s.uid else persona.nombre
    return redirigir(_volver(request, "/control-horario"), request, ("ok", f"Corrección enviada: la tiene que aprobar {quien}"))


@router.post("/control-horario/correcciones/{cid}/{decision}")
async def resolver(cid: str, decision: str, request: Request, s: Sesion = Depends(equipo)):
    if decision not in ("aprobar", "rechazar"):
        raise HTTPException(404)
    try:
        ident = uuid.UUID(cid)
    except ValueError:
        raise HTTPException(404) from None
    c = s.db.execute(select(CorreccionFichaje).where(CorreccionFichaje.tenant_id == s.tid, CorreccionFichaje.id == ident)).scalar_one_or_none()
    if c is None:
        raise HTTPException(404)
    f = await request.form()
    try:
        fsvc.resolver(s.db, s.tenant, c, s.usuario, decision == "aprobar", str(f.get("respuesta", "")))
    except fsvc.ErrorFichaje as e:
        return redirigir(_volver(request, "/control-horario"), request, ("aviso", str(e)))
    auditar(s, "fichaje_correccion_" + ("aprobada" if decision == "aprobar" else "rechazada"), "usuario", c.usuario_id, correccion=str(c.id))
    s.db.commit()
    return redirigir(_volver(request, "/control-horario"), request, ("ok", "Corrección " + ("aprobada" if decision == "aprobar" else "rechazada")))


@router.get("/control-horario/equipo", response_class=HTMLResponse)
def vista_equipo(request: Request, mes: str = "", usuario: str = "", s: Sesion = Depends(gestion)):
    gente = fsvc.personas(s.db, s.tenant)
    ahora_estado = [(u, fsvc.estado(s.db, s.tenant, u)) for u in gente]
    pendientes = s.db.execute(select(CorreccionFichaje).where(CorreccionFichaje.tenant_id == s.tid, CorreccionFichaje.estado == "pendiente")
                              .order_by(CorreccionFichaje.creado)).scalars().all()
    nombres = {u.id: u.nombre for u in fsvc.personas(s.db, s.tenant, incluir_inactivos=True)}
    a, m = _mes(mes, s.tenant)
    desde, hasta = _limites_mes(a, m)
    ctx = {"ahora_estado": ahora_estado, "pendientes": pendientes, "nombres": nombres, "mes": f"{a}-{m:02d}", "desde": desde, "hasta": hasta,
           "describir": lambda c: fsvc.describir(c, s.db, s.tenant), "puede_resolver": fsvc.puede_resolver, "hm": fsvc.hm,
           "ESTADOS": fsvc.ESTADOS, "activo": bool(ajuste(s.tenant, "control_horario")),
           "resumenes": [(u, fsvc.resumen(fsvc.jornadas(s.db, s.tenant, u.id, desde, hasta))) for u in gente],
           "anterior": (desde - timedelta(days=1)).strftime("%Y-%m"), "siguiente": (hasta + timedelta(days=1)).strftime("%Y-%m")}
    if usuario:
        persona = _persona(s, usuario)
        js = fsvc.jornadas(s.db, s.tenant, persona.id, desde, hasta)
        ctx |= {"persona": persona, "js": list(reversed(js)), "r": fsvc.resumen(js), "integra": fsvc.verificar_cadena(s.db, s.tid, persona.id),
                "TIPOS_FICHAJE": TIPOS_FICHAJE}
    return plantillas.respuesta(request, "fichajes/equipo.html", ctx)


@router.get("/control-horario/exportar.xlsx")
def exportar(desde: str = "", hasta: str = "", usuario: str = "", s: Sesion = Depends(gestion)):
    hoy = fsvc.date_local(s.tenant)
    d, h = _fecha(desde, hoy.replace(day=1)), _fecha(hasta, hoy)
    if h < d or (h - d).days > 400:
        raise HTTPException(400, "Elige un periodo de como mucho 13 meses")
    gente = [_persona(s, usuario)] if usuario else fsvc.personas(s.db, s.tenant, incluir_inactivos=True)
    auditar(s, "fichajes_exportados", "", "", desde=d.isoformat(), hasta=h.isoformat())
    s.db.commit()
    return Response(fsvc.excel(s.db, s.tenant, gente, d, h), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="jornadas-{d}-{h}.xlsx"', "Cache-Control": "no-store"})


@router.post("/control-horario/inspeccion", response_class=HTMLResponse)
async def enlace_inspeccion(request: Request, s: Sesion = Depends(requiere("admin", ROL_ADMINISTRACION))):
    """Enlace de solo lectura (30 días) para la Inspección de Trabajo o la representación legal."""
    from app.servicios.tickets import url_base
    f = await request.form()
    hoy = fsvc.date_local(s.tenant)
    d, h = _fecha(f.get("desde"), hoy.replace(day=1)), _fecha(f.get("hasta"), hoy)
    if h < d or (hoy - d).days > fsvc.CONSERVAR_DIAS:
        return redirigir("/control-horario/equipo", request, ("peligro", "Periodo no válido"))
    token = fsvc.token_inspeccion(s.tenant, d, h)
    auditar(s, "fichajes_enlace_inspeccion", "", "", desde=d.isoformat(), hasta=h.isoformat(), para=str(f.get("para", ""))[:120])
    s.db.commit()
    return plantillas.respuesta(request, "fichajes/_enlace.html", {"url": url_base(s.db, s.tenant) + f"/registro-jornada/{token}", "desde": d, "hasta": h})


def _inspeccion(token: str, db: Session, tenant: Tenant, request: Request):
    datos = fsvc.leer_token_inspeccion(token)
    if datos is None or datos[0] != tenant.id:
        raise HTTPException(404, "El enlace no es válido o ha caducado")
    fijar_tenant(db, tenant.id)
    ip = request.client.host if request.client else None
    auditar_sin_sesion(db, tenant.id, "fichajes_consulta_inspeccion", ip=ip, desde=datos[1].isoformat(), hasta=datos[2].isoformat())
    db.commit()
    return datos[1], datos[2]


@router_publico.get("/registro-jornada/{token}", response_class=HTMLResponse)
@limitador.limit("60/hour")
def ver_inspeccion(token: str, request: Request, db: Session = Depends(get_db), tenant: Tenant = Depends(tenant_actual)):
    d, h = _inspeccion(token, db, tenant, request)
    gente = fsvc.personas(db, tenant, incluir_inactivos=True)
    filas = [(u, fsvc.jornadas(db, tenant, u.id, d, h)) for u in gente]
    return plantillas.respuesta(request, "fichajes/inspeccion.html", {"filas": filas, "desde": d, "hasta": h, "token": token,
                                                                     "hm": fsvc.hm, "resumen": fsvc.resumen, "t": tenant, "TIPOS_FICHAJE": TIPOS_FICHAJE})


@router_publico.get("/registro-jornada/{token}/exportar.xlsx")
@limitador.limit("30/hour")
def exportar_inspeccion(token: str, request: Request, db: Session = Depends(get_db), tenant: Tenant = Depends(tenant_actual)):
    d, h = _inspeccion(token, db, tenant, request)
    return Response(fsvc.excel(db, tenant, fsvc.personas(db, tenant, incluir_inactivos=True), d, h),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="registro-jornada-{d}-{h}.xlsx"', "Cache-Control": "no-store"})


