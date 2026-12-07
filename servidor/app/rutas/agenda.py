"""Agenda: mi semana o mi mes (con búsqueda), el día del equipo (coordinación) y citas con aviso. Arrastrar una cita la mueve de día o de técnico."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from sqlalchemy import or_, select

from app.contexto import Sesion, excepto_administracion, requiere, sesion
from app.modelos import Asistencia, Cita, Ticket, Usuario
from app.permisos import ROLES_STAFF, filtro_tickets
from app.seguridad.sesiones import verificar_csrf
from app.servicios import avisos, tiempo
from app.servicios.auditoria import auditar
from app.web import en_zona, local_a_utc, plantillas, redirigir

from app.servicios.tickets import ABIERTOS as ABIERTOS_T  # noqa: E402

router = APIRouter(prefix="/agenda", dependencies=[Depends(verificar_csrf), Depends(excepto_administracion)])
coordina = requiere("admin", "coordinador", "supervisor")
DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
MESES = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"]


def _uuid(v):
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None


def _fecha(texto: str, s: Sesion) -> date:
    try:
        return date.fromisoformat(texto) if texto else tiempo.hoy_local(s.tenant)
    except ValueError:
        return tiempo.hoy_local(s.tenant)


def _cita(s: Sesion, cita_id: str) -> Cita:
    c = s.db.execute(select(Cita).where(Cita.tenant_id == s.tid, Cita.id == _uuid(cita_id))).scalar_one_or_none()
    if c is None or (c.usuario_id != s.uid and s.rol not in ("admin", "coordinador", "supervisor")):
        raise HTTPException(404, "Cita no encontrada")
    return c


def _tecnicos(s: Sesion) -> list[Usuario]:
    lista = list(s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.activo.is_(True),
                                                    Usuario.rol.in_(ROLES_STAFF)).order_by(Usuario.nombre)).scalars())
    # IT interno con sedes (0.23.0): la sede de la cabecera, o las de quien mira, deciden a quién se ve.
    from app.servicios import sedes
    sedes_ver = [sedes.vista(s)] if sedes.vista(s) else sedes.ambito(s)
    if sedes_ver:
        atienden = set().union(*(sedes.atienden(s.db, s.tid, x) for x in sedes_ver))
        lista = [u for u in lista if u.id in atienden or u.id == s.uid]
    return lista


VISTAS_AGENDA = {"semana": "Semana", "mes": "Mes"}
MAX_EN_DIA_MES = 3  # en la vista mensual, el resto sale como «+N más» (lleva a esa semana)


@router.get("", response_class=HTMLResponse)
def semana(request: Request, dia: str = "", vista: str = "", q: str = "", s: Sesion = Depends(sesion)):
    """Mi agenda por semana o por mes (la última vista elegida se recuerda) y búsqueda en todas mis citas."""
    if s.cliente or s.rol == "it_interino":
        raise HTTPException(404)
    prefs = s.usuario.preferencias or {}
    if vista in VISTAS_AGENDA:
        if prefs.get("vista_agenda") != vista:
            s.usuario.preferencias = {**prefs, "vista_agenda": vista}
            s.db.commit()
    else:
        vista = prefs.get("vista_agenda") if prefs.get("vista_agenda") in VISTAS_AGENDA else "semana"
    d = _fecha(dia, s)
    if vista == "mes":
        primero = d.replace(day=1)
        siguiente_mes = (primero + timedelta(days=32)).replace(day=1)
        desde = primero - timedelta(days=primero.weekday())
        hasta = siguiente_mes - timedelta(days=1)
        hasta += timedelta(days=6 - hasta.weekday())
        anterior, siguiente = (primero - timedelta(days=1)).replace(day=1), siguiente_mes
    else:
        primero = desde = d - timedelta(days=d.weekday())
        hasta = desde + timedelta(days=6)
        anterior, siguiente = desde - timedelta(days=7), desde + timedelta(days=7)
    a, _ = tiempo.limites_dia(s.tenant, desde)
    _, b = tiempo.limites_dia(s.tenant, hasta)
    citas = s.db.execute(select(Cita).where(Cita.tenant_id == s.tid, Cita.usuario_id == s.uid, Cita.inicio >= a, Cita.inicio < b)
                         .order_by(Cita.inicio)).scalars().all()
    por_dia: dict = {}
    for c in citas:
        por_dia.setdefault(en_zona(c.inicio, request).date(), []).append(c)
    dias = [(desde + timedelta(days=i), DIAS[i]) for i in range(7)]
    semanas = [[desde + timedelta(days=7 * w + i) for i in range(7)] for w in range(((hasta - desde).days + 1) // 7)]
    # Búsqueda en todas mis citas (no solo las del periodo): título, lugar, notas o número de ticket.
    texto = q.strip()[:100]
    proximas, pasadas = [], []
    if texto:
        patron = f"%{texto.replace('%', '').replace('_', '')}%"
        opciones = [Cita.titulo.ilike(patron), Cita.lugar.ilike(patron), Cita.notas.ilike(patron)]
        if texto.lstrip("#").isdigit():
            opciones.append(Cita.ticket_id.in_(select(Ticket.id).where(Ticket.tenant_id == s.tid, Ticket.numero == int(texto.lstrip("#")))))
        base = select(Cita).where(Cita.tenant_id == s.tid, Cita.usuario_id == s.uid, or_(*opciones))
        ahora = datetime.now(timezone.utc)
        proximas = s.db.execute(base.where(Cita.fin >= ahora).order_by(Cita.inicio).limit(100)).scalars().all()
        pasadas = s.db.execute(base.where(Cita.fin < ahora).order_by(Cita.inicio.desc()).limit(100)).scalars().all()
    mis_tickets = []
    if s.staff:
        mis_tickets = s.db.execute(select(Ticket).where(filtro_tickets(s), Ticket.asignado_id == s.uid, Ticket.estado.in_(ABIERTOS_T))
                                   .order_by(Ticket.numero.desc()).limit(50)).scalars().all()
    return plantillas.respuesta(request, "agenda/semana.html", {
        "vista": vista, "VISTAS_AGENDA": VISTAS_AGENDA, "dia": d, "dias": dias, "semanas": semanas, "mes": primero.month,
        "por_dia": por_dia, "citas": citas, "max_mes": MAX_EN_DIA_MES, "hoy": tiempo.hoy_local(s.tenant),
        "anterior": anterior.isoformat(), "siguiente": siguiente.isoformat(), "lunes": desde, "primero": primero,
        "nombre_mes": MESES[primero.month - 1], "q": texto, "proximas": proximas, "pasadas": pasadas,
        "dia_de": {c.id: en_zona(c.inicio, request).date().isoformat() for c in [*proximas, *pasadas]},
        "mis_tickets": mis_tickets, "puede_equipo": s.rol in ("admin", "coordinador", "supervisor")})


VISTAS_EQUIPO = {"dia": "Día", "mes": "Mes"}


@router.get("/equipo", response_class=HTMLResponse)
def equipo(request: Request, dia: str = "", vista: str = "", tecnico: str = "", s: Sesion = Depends(coordina)):
    """Agenda del equipo: el día por técnico (columnas) o el mes entero de todos o de un técnico (petición del usuario,
    19/10/2026). La última vista elegida se recuerda."""
    prefs = s.usuario.preferencias or {}
    if vista in VISTAS_EQUIPO:
        if prefs.get("vista_agenda_equipo") != vista:
            s.usuario.preferencias = {**prefs, "vista_agenda_equipo": vista}
            s.db.commit()
    else:
        vista = prefs.get("vista_agenda_equipo") if prefs.get("vista_agenda_equipo") in VISTAS_EQUIPO else "dia"
    d = _fecha(dia, s)
    tecnicos = _tecnicos(s)
    elegido = next((u for u in tecnicos if u.id == _uuid(tecnico)), None)
    ids = [elegido.id] if elegido else [u.id for u in tecnicos]
    ctx = {"vista": vista, "VISTAS_EQUIPO": VISTAS_EQUIPO, "dia": d, "tecnicos": tecnicos, "elegido": elegido,
           "nombres": {u.id: u.nombre for u in tecnicos}, "hoy": tiempo.hoy_local(s.tenant)}
    if vista == "mes":
        primero = d.replace(day=1)
        siguiente_mes = (primero + timedelta(days=32)).replace(day=1)
        desde = primero - timedelta(days=primero.weekday())
        hasta = siguiente_mes - timedelta(days=1)
        hasta += timedelta(days=6 - hasta.weekday())
        a, _ = tiempo.limites_dia(s.tenant, desde)
        _, b = tiempo.limites_dia(s.tenant, hasta)
        citas = s.db.execute(select(Cita).where(Cita.tenant_id == s.tid, Cita.inicio >= a, Cita.inicio < b, Cita.usuario_id.in_(ids))
                             .order_by(Cita.inicio)).scalars().all()
        por_dia: dict = {}
        for c in citas:
            por_dia.setdefault(en_zona(c.inicio, request).date(), []).append(c)
        ctx |= {"citas": citas, "por_dia": por_dia, "mes": primero.month, "primero": primero, "nombre_mes": MESES[primero.month - 1],
                "dias": [(desde + timedelta(days=i), DIAS[i]) for i in range(7)], "max_mes": MAX_EN_DIA_MES,
                "semanas": [[desde + timedelta(days=7 * w + i) for i in range(7)] for w in range(((hasta - desde).days + 1) // 7)],
                "anterior": (primero - timedelta(days=1)).replace(day=1).isoformat(), "siguiente": siguiente_mes.isoformat()}
    else:
        a, b = tiempo.limites_dia(s.tenant, d)
        citas = s.db.execute(select(Cita).where(Cita.tenant_id == s.tid, Cita.inicio >= a, Cita.inicio < b, Cita.usuario_id.in_(ids))
                             .order_by(Cita.inicio)).scalars().all()
        por_tecnico: dict = {}
        for c in citas:
            por_tecnico.setdefault(c.usuario_id, []).append(c)
        ctx |= {"citas": citas, "por_tecnico": por_tecnico, "anterior": (d - timedelta(days=1)).isoformat(),
                "siguiente": (d + timedelta(days=1)).isoformat(), "nombre_dia": DIAS[d.weekday()]}
    return plantillas.respuesta(request, "agenda/equipo.html", ctx)


@router.post("/citas")
async def crear(request: Request, s: Sesion = Depends(sesion)):
    if not (s.staff or s.externo):
        raise HTTPException(404)
    f = await request.form()
    titulo = str(f.get("titulo", "")).strip()[:160]
    inicio = local_a_utc(str(f.get("fecha", "")), str(f.get("hora", "")), request)
    try:
        minutos = max(5, min(24 * 60, int(str(f.get("duracion", "60")))))
    except ValueError:
        minutos = 60
    if not titulo or inicio is None:
        return redirigir("/agenda", request, ("peligro", "Pon el título, la fecha y la hora"))
    usuario_id = s.uid
    if s.rol in ("admin", "coordinador", "supervisor") and _uuid(f.get("usuario_id")):
        u = s.db.get(Usuario, _uuid(f.get("usuario_id")))
        if u is not None and u.tenant_id == s.tid and u.rol in ROLES_STAFF:
            usuario_id = u.id
    ticket_id = None
    numero = str(f.get("ticket", "")).lstrip("#").strip()
    if numero.isdigit() and s.staff:
        t = s.db.execute(select(Ticket).where(filtro_tickets(s), Ticket.numero == int(numero))).scalar_one_or_none()
        ticket_id = t.id if t else None
    try:
        aviso_min = max(0, min(1440, int(str(f.get("aviso_min", "15")))))
    except ValueError:
        aviso_min = 15
    c = Cita(tenant_id=s.tid, usuario_id=usuario_id, titulo=titulo, inicio=inicio, fin=inicio + timedelta(minutes=minutos),
             ticket_id=ticket_id, lugar=str(f.get("lugar", "")).strip()[:300], notas=str(f.get("notas", "")).strip()[:2000],
             aviso_min=aviso_min, creado_por_id=s.uid)
    s.db.add(c)
    if usuario_id != s.uid:
        avisos.notificar(s.db, s.tenant, s.db.get(Usuario, usuario_id), "Cita nueva en tu agenda",
                         f"{titulo} · {en_zona(inicio, request):%d/%m/%Y %H:%M}", "/agenda")
    s.db.commit()
    volver = str(f.get("volver", ""))
    return redirigir(volver if volver.startswith("/") and not volver.startswith("//") else f"/agenda?dia={en_zona(inicio, request).date().isoformat()}",
                     request, ("ok", "Cita guardada"))


@router.post("/citas/{cita_id}/mover")
async def mover(cita_id: str, request: Request, s: Sesion = Depends(sesion)):
    c = _cita(s, cita_id)
    f = await request.form()
    duracion = c.fin - c.inicio
    local = en_zona(c.inicio, request)
    try:
        nuevo_dia = date.fromisoformat(str(f.get("dia", ""))) if f.get("dia") else local.date()
    except ValueError:
        return PlainTextResponse("Día no válido", status_code=400)
    nuevo_inicio = datetime.combine(nuevo_dia, time(local.hour, local.minute), local.tzinfo)
    c.inicio = nuevo_inicio.astimezone(c.inicio.tzinfo)
    c.fin = c.inicio + duracion
    c.avisado = False
    destino = _uuid(f.get("usuario"))
    if destino and destino != c.usuario_id:
        if s.rol not in ("admin", "coordinador", "supervisor"):
            return PlainTextResponse("Sin permiso", status_code=403)
        u = s.db.get(Usuario, destino)
        if u is None or u.tenant_id != s.tid or u.rol not in ROLES_STAFF:
            return PlainTextResponse("Técnico no válido", status_code=400)
        c.usuario_id = u.id
        if c.asistencia_id:
            asis = s.db.get(Asistencia, c.asistencia_id)
            if asis is not None and asis.externa_id is None:
                asis.ejecutor_id = u.id
        avisos.notificar(s.db, s.tenant, u, "Te han pasado una cita", f"{c.titulo} · {en_zona(c.inicio, request):%d/%m/%Y %H:%M}", "/agenda")
    if c.asistencia_id:
        asis = s.db.get(Asistencia, c.asistencia_id)
        if asis is not None:
            asis.fecha_prevista = c.inicio
    auditar(s, "cita_movida", "cita", c.id)
    s.db.commit()
    return PlainTextResponse("ok")


@router.post("/citas/{cita_id}/quitar")
def quitar(cita_id: str, request: Request, s: Sesion = Depends(sesion)):
    c = _cita(s, cita_id)
    if c.asistencia_id:
        return redirigir("/agenda", request, ("aviso", "Esta cita es de una asistencia: cámbiala desde la asistencia"))
    s.db.delete(c)
    s.db.commit()
    return redirigir("/agenda", request, ("ok", "Cita quitada"))


def avisar_citas(db, tenant) -> int:
    """Trabajo periódico: aviso N minutos antes de cada cita."""
    ahora = datetime.now(timezone.utc)
    n = 0
    for c in db.execute(select(Cita).where(Cita.tenant_id == tenant.id, Cita.avisado.is_(False), Cita.aviso_min > 0,
                                           Cita.inicio > ahora - timedelta(minutes=5), Cita.inicio < ahora + timedelta(hours=25))).scalars().all():
        if c.inicio - timedelta(minutes=c.aviso_min) <= ahora:
            c.avisado = True
            u = db.get(Usuario, c.usuario_id)
            local = c.inicio.astimezone(tiempo.zona(tenant))
            avisos.notificar(db, tenant, u, f"Cita a las {local:%H:%M}", c.titulo + (f" · {c.lugar}" if c.lugar else ""), "/agenda")
            n += 1
    return n
