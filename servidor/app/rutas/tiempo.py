"""Mi tiempo (diario y confirmación del día) y tiempo del equipo para administración y coordinación."""

from __future__ import annotations

import uuid
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from app.contexto import Sesion, requiere
from app.modelos import Cronometro, RegistroTiempo, Ticket, Usuario
from app.permisos import ROLES_STAFF
from app.seguridad.sesiones import verificar_csrf
from app.servicios import tiempo
from app.servicios.auditoria import auditar
from app.web import plantillas, redirigir

router = APIRouter(prefix="/tiempo", dependencies=[Depends(verificar_csrf)])
staff = requiere(*ROLES_STAFF)
gestion = requiere("admin", "coordinador")


def _dia(texto: str | None, s: Sesion) -> date:
    try:
        return date.fromisoformat(texto) if texto else tiempo.hoy_local(s.tenant)
    except ValueError:
        return tiempo.hoy_local(s.tenant)


VISTAS = {"dia": "Día", "semana": "Semana", "mes": "Mes", "fechas": "Fechas"}
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


def _fin_de_mes(d: date) -> date:
    return (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def periodo(s: Sesion, vista: str, dia: str, desde: str, hasta: str) -> dict:
    """Vista de día, semana (lunes a domingo), mes o fechas elegidas (como mucho un año), con sus flechas."""
    vista = vista if vista in VISTAS else "dia"
    d = _dia(dia, s)
    if vista == "semana":
        a = d - timedelta(days=d.weekday())
        b = a + timedelta(days=6)
        ant, sig = a - timedelta(days=7), a + timedelta(days=7)
        titulo = f"Semana del {a:%d/%m} al {b:%d/%m/%Y}"
    elif vista == "mes":
        a, b = d.replace(day=1), _fin_de_mes(d)
        ant, sig = (a - timedelta(days=1)).replace(day=1), b + timedelta(days=1)
        titulo = f"{MESES[a.month - 1].capitalize()} de {a.year}"
    elif vista == "fechas":
        a, b = _dia(desde, s), _dia(hasta, s)
        if b < a:
            a, b = b, a
        b = min(b, a + timedelta(days=366))
        largo = (b - a).days + 1
        ant, sig = a - timedelta(days=largo), a + timedelta(days=largo)
        titulo = f"Del {a:%d/%m/%Y} al {b:%d/%m/%Y}"
    else:
        a = b = d
        ant, sig = d - timedelta(days=1), d + timedelta(days=1)
        titulo = d.strftime("%d/%m/%Y")
    largo = (b - a).days

    def url(base: str, inicio: date, extra: str = "") -> str:
        if vista == "fechas":
            return f"{base}?vista=fechas&desde={inicio.isoformat()}&hasta={(inicio + timedelta(days=largo)).isoformat()}{extra}"
        return f"{base}?vista={vista}&dia={inicio.isoformat()}{extra}"

    return {"vista": vista, "desde": a, "hasta": b, "dia": d if vista == "dia" else a, "titulo": titulo, "url": url,
            "ant": ant, "sig": sig, "VISTAS": VISTAS, "hoy": tiempo.hoy_local(s.tenant)}


def _registro(s: Sesion, registro_id: str) -> RegistroTiempo:
    try:
        r = s.db.execute(select(RegistroTiempo).where(RegistroTiempo.tenant_id == s.tid, RegistroTiempo.id == uuid.UUID(registro_id))).scalar_one_or_none()
    except ValueError:
        r = None
    if r is None:
        raise HTTPException(404, "Registro no encontrado")
    # Cada técnico solo lo suyo; admin y coordinador, también el de los demás.
    if r.usuario_id != s.uid and s.rol not in ("admin", "coordinador"):
        raise HTTPException(404, "Registro no encontrado")
    return r


@router.post("/parar")
def parar(request: Request, s: Sesion = Depends(staff)):
    """Detiene el último cronómetro en marcha (botón de la barra de arriba)."""
    c = tiempo.cronometro_de(s.db, s.tid, s.uid)
    if c is None:
        return redirigir("/tiempo/cronometros", request)
    return _accion(request, s, c, "detener", volver=None)


def _volver(request: Request, por_defecto: str) -> str:
    from urllib.parse import urlsplit
    ruta = urlsplit(request.headers.get("referer") or "").path
    return ruta if ruta.startswith("/") and not ruta.startswith("//") else por_defecto


def _accion(request: Request, s: Sesion, c: Cronometro, accion: str, volver: str | None):
    t = s.db.get(Ticket, c.ticket_id)
    numero = t.numero if t else None
    destino = volver or (f"/tickets/{numero}" if numero else "/tiempo/cronometros")
    try:
        if accion == "pausar":
            r = tiempo.pausar(s.db, s.tenant, c)
            aviso = ("ok", f"En pausa (guardados {r.minutos} min)" if r else "En pausa")
        elif accion == "reanudar":
            tiempo.reanudar(s.db, s.tenant, c)
            aviso = ("ok", "Cronómetro en marcha")
        elif accion == "detener":
            r = tiempo.detener(s.db, s.tenant, c)
            aviso = ("ok", f"Detenido: guardados {r.minutos} min") if r else ("info", "Detenido (menos de 30 s: no se guarda)")
        else:
            raise HTTPException(404)
    except tiempo.ErrorCronometro as e:
        return redirigir(destino, request, ("aviso", str(e)))
    if c.usuario_id != s.uid:
        # El coordinador actúa sobre el cronómetro de otra persona: queda en la auditoría y se le avisa.
        dueno = s.db.get(Usuario, c.usuario_id)
        auditar(s, "cronometro_" + accion + "_por_coordinacion", "ticket", numero, usuario=dueno.email if dueno else "")
        if dueno:
            from app.servicios import avisos
            avisos.notificar(s.db, s.tenant, dueno, f"{s.usuario.nombre} ha {'pausado' if accion == 'pausar' else 'detenido'} tu cronómetro",
                             f"Ticket {t.codigo}" if t else "Ticket", f"/tickets/{numero}" if numero else "/tiempo")
    s.db.commit()
    return redirigir(destino, request, aviso)


ORDEN_ROL = {"admin": 0, "coordinador": 1, "supervisor": 2, "tecnico": 3}


def _uuid(v) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None


def _visibles(s: Sesion) -> list[Usuario]:
    """Personas cuyos cronómetros ve cada rol, por jerarquía: el administrador, todo el equipo; coordinación, a sí misma,
    supervisores y técnicos; un supervisor, a sí mismo y los técnicos de sus grupos; un técnico, solo a sí mismo."""
    if s.rol == "tecnico":
        return [s.usuario]
    gente = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.activo.is_(True), Usuario.rol.in_(ROLES_STAFF))).scalars().all()
    if s.rol == "admin":
        elegidos = list(gente)
    elif s.rol == "coordinador":
        elegidos = [u for u in gente if u.id == s.uid or u.rol in ("supervisor", "tecnico")]
    else:
        from app.modelos import GrupoMiembro
        from app.permisos import grupos_supervisados
        grupos = grupos_supervisados(s)
        suyos = set(s.db.execute(select(GrupoMiembro.usuario_id).where(GrupoMiembro.grupo_id.in_(grupos))).scalars()) if grupos else set()
        elegidos = [u for u in gente if u.id == s.uid or (u.rol == "tecnico" and u.id in suyos)]
    return sorted(elegidos, key=lambda u: (u.id != s.uid, ORDEN_ROL.get(u.rol, 9), u.nombre.lower()))


@router.get("/cronometros", response_class=HTMLResponse)
def cronometros(request: Request, q: str = "", estado: str = "", persona: str = "", s: Sesion = Depends(staff)):
    """Cronómetros en marcha, en pausa y lo trabajado hoy (con lo ya guardado hoy y el total de cada ticket); el equipo,
    por jerarquía, con búsqueda y filtros. Al detener un cronómetro su tiempo pasa al ticket y el siguiente empieza de
    cero."""
    from sqlalchemy import func
    visibles = _visibles(s)
    ver_equipo = len(visibles) > 1 or s.rol != "tecnico"
    personas = {u.id: u for u in visibles}
    ids = list(personas)
    cronos = s.db.execute(select(Cronometro).where(Cronometro.tenant_id == s.tid, Cronometro.usuario_id.in_(ids))).scalars().all()
    a, b = tiempo.limites_dia(s.tenant, tiempo.hoy_local(s.tenant))
    hoy = dict(((u, t), m) for u, t, m in s.db.execute(
        select(RegistroTiempo.usuario_id, RegistroTiempo.ticket_id, func.sum(RegistroTiempo.minutos)).where(
            RegistroTiempo.tenant_id == s.tid, RegistroTiempo.usuario_id.in_(ids), RegistroTiempo.inicio >= a, RegistroTiempo.inicio < b)
        .group_by(RegistroTiempo.usuario_id, RegistroTiempo.ticket_id)).all())
    por_clave = {(c.usuario_id, c.ticket_id): c for c in cronos}
    claves = set(por_clave) | set(hoy)
    tickets = {t.id: t for t in s.db.execute(select(Ticket).where(Ticket.id.in_({t for _, t in claves}))).scalars()} if claves else {}
    totales = dict(s.db.execute(select(RegistroTiempo.ticket_id, func.sum(RegistroTiempo.minutos)).where(
        RegistroTiempo.ticket_id.in_(list(tickets))).group_by(RegistroTiempo.ticket_id)).all()) if tickets else {}
    filas = []
    texto = q.strip().lower()[:100]
    uid_filtro = _uuid(persona)
    for u_id, t_id in claves:
        c, t, u = por_clave.get((u_id, t_id)), tickets.get(t_id), personas.get(u_id)
        est = "en_marcha" if c and c.estado == "en_marcha" else "pausa" if c else "detenido"
        if estado in ("en_marcha", "pausa", "detenido") and est != estado:
            continue
        if uid_filtro and u_id != uid_filtro:
            continue
        if texto and t and texto not in f"#{t.numero} {t.codigo} {t.asunto} {u.nombre if u else ''}".lower():
            continue
        filas.append({"c": c, "t": t, "u": u, "estado": est, "hoy": int(hoy.get((u_id, t_id), 0)), "total": int(totales.get(t_id, 0))})
    orden_persona = {u.id: i for i, u in enumerate(visibles)}
    filas.sort(key=lambda f: (orden_persona.get(f["u"].id if f["u"] else None, 999), {"en_marcha": 0, "pausa": 1, "detenido": 2}[f["estado"]],
                              -(f["c"].inicio.timestamp() if f["c"] else 0)))
    # Mis tickets asignados sin cronómetro mío, para empezar o cambiar de ticket desde aquí sin abrir cada ficha.
    from app.servicios.tickets import ABIERTOS
    con_crono = {c.ticket_id for c in cronos if c.usuario_id == s.uid}
    asignados = [t for t in s.db.execute(select(Ticket).where(Ticket.tenant_id == s.tid, Ticket.asignado_id == s.uid,
                                                              Ticket.estado.in_(ABIERTOS + ("aparcado",)))
                                         .order_by(Ticket.actualizado.desc()).limit(200)).scalars() if t.id not in con_crono]
    en_marcha = sum(1 for c in cronos if c.usuario_id == s.uid and c.estado == "en_marcha")
    from app.modelos import Empresa
    eids = {t.empresa_id for t in asignados if t.empresa_id}
    empresas = {e.id: e for e in s.db.execute(select(Empresa).where(Empresa.id.in_(eids))).scalars()} if eids else {}
    from urllib.parse import urlencode
    return plantillas.respuesta(request, "tiempo/cronometros.html", {
        "filas": filas, "ver_equipo": ver_equipo, "visibles": visibles, "segundos": tiempo.segundos, "maximo": tiempo.MAX_EN_MARCHA,
        "asignados": asignados, "en_marcha": en_marcha, "empresas": empresas,
        # Lo que esta persona ha registrado hoy en cada ticket (petición del usuario, 21/10/2026); lo del cronómetro activo o
        # en pausa ya se ve arriba.
        "mis_hoy": {t_id: int(m) for (u_id, t_id), m in hoy.items() if u_id == s.uid},
        "filtro": {"q": q[:100], "estado": estado, "persona": persona}, "consulta": urlencode({"q": q[:100], "estado": estado, "persona": persona}),
        "hay_cronos": bool(claves)})


@router.post("/cronometros/empezar/{numero}")
def empezar_desde_lista(numero: int, request: Request, cambiar: str = "", s: Sesion = Depends(staff)):
    """Empezar el cronómetro de un ticket asignado desde «Cronómetros». Con «cambiar», antes se pausan los míos en marcha
    (el tiempo hecho queda guardado)."""
    from app.rutas.tickets_web import ticket_visible
    t = ticket_visible(s, numero)
    try:
        if cambiar:
            for c in tiempo.en_marcha_de(s.db, s.tid, s.uid):
                if c.ticket_id != t.id:
                    tiempo.pausar(s.db, s.tenant, c)
        tiempo.iniciar(s.db, s.tenant, s.usuario, t)
    except tiempo.ErrorCronometro as e:
        s.db.rollback()
        return redirigir("/tiempo/cronometros", request, ("aviso", str(e)))
    s.db.commit()
    return redirigir("/tiempo/cronometros", request, ("ok", f"Cronómetro en marcha en {t.codigo}"))


@router.post("/cronometros/{cid}/{accion}")
def cronometro_accion(cid: str, accion: str, request: Request, s: Sesion = Depends(staff)):
    from app.permisos import es_gestion
    try:
        ident = uuid.UUID(cid)
    except ValueError:
        raise HTTPException(404) from None
    c = s.db.execute(select(Cronometro).where(Cronometro.tenant_id == s.tid, Cronometro.id == ident)).scalar_one_or_none()
    if c is None:
        raise HTTPException(404, "Ese cronómetro ya no existe")
    if c.usuario_id != s.uid:
        # Coordinación puede pausar o detener el de otra persona, no ponerlo en marcha por ella.
        if not (es_gestion(s.rol) or s.rol == "supervisor") or accion == "reanudar":
            raise HTTPException(403, "No puedes cambiar el cronómetro de otra persona")
    return _accion(request, s, c, accion, volver=_volver(request, "/tiempo/cronometros"))


@router.get("", response_class=HTMLResponse)
def mi_tiempo(request: Request, dia: str = "", usuario: str = "", vista: str = "dia", desde: str = "", hasta: str = "",
              s: Sesion = Depends(staff)):
    p = periodo(s, vista, dia, desde, hasta)
    d = p["dia"]
    persona = s.usuario
    if usuario and s.rol in ("admin", "coordinador"):
        try:
            otra = s.db.get(Usuario, uuid.UUID(usuario))
        except ValueError:
            otra = None
        if otra is not None and otra.tenant_id == s.tid:
            persona = otra
    regs = tiempo.registros_periodo(s.db, s.tenant, persona.id, p["desde"], p["hasta"])
    tickets = {t.id: t for t in s.db.execute(select(Ticket).where(Ticket.id.in_({r.ticket_id for r in regs}))).scalars()}
    if p["vista"] == "dia":
        resumen = tiempo.resumen_dia(s.db, s.tenant, persona, d)
        # En la vista de día, el gráfico enseña los 7 días anteriores (como antes).
        grafico = tiempo.resumen_periodo(s.db, s.tenant, persona, d - timedelta(days=6), d)["por_dia"]
    else:
        resumen = tiempo.resumen_periodo(s.db, s.tenant, persona, p["desde"], p["hasta"], regs)
        grafico = resumen["por_dia"]
    extra = f"&usuario={persona.id}" if persona.id != s.uid else ""
    barras = _barras(grafico, extra)
    return plantillas.respuesta(request, "tiempo/mi_tiempo.html", p | {
        "regs": regs, "tickets": tickets, "resumen": resumen, "barras": barras,
        "max_barra": max([b["min"] for b in barras] or [1]) or 1, "persona": persona, "es_otro": persona.id != s.uid,
        "extra": extra, "zona": tiempo.zona(s.tenant)})


def _barras(por_dia: list, extra: str) -> list[dict]:
    """Un día por barra; si son más de 62 días, un mes por barra (enlaza a la vista de ese día o mes)."""
    if len(por_dia) <= 62:
        return [{"etiqueta": d.strftime("%d/%m"), "url": f"/tiempo?vista=dia&dia={d.isoformat()}{extra}", "min": m} for d, m in por_dia]
    meses: dict = {}
    for d, m in por_dia:
        meses[d.replace(day=1)] = meses.get(d.replace(day=1), 0) + m
    return [{"etiqueta": f"{MESES[d.month - 1][:3]} {d:%Y}", "url": f"/tiempo?vista=mes&dia={d.isoformat()}{extra}", "min": m}
            for d, m in meses.items()]


@router.post("/confirmar")
async def confirmar_dia(request: Request, s: Sesion = Depends(staff)):
    f = await request.form()
    d = _dia(str(f.get("dia", "")), s)
    regs = [r for r in tiempo.registros_dia(s.db, s.tenant, s.uid, d) if r.estado == "pendiente"]
    if any(r.revisar for r in regs) and f.get("aun_asi") != "1":
        return redirigir(f"/tiempo?dia={d.isoformat()}", request, ("aviso", "Hay tiempo marcado «Revisar» (cronómetro parado solo). Corrígelo antes de confirmar."))
    n = tiempo.confirmar(s.db, regs)
    auditar(s, "tiempo_confirmado", "dia", d.isoformat(), registros=n)
    s.db.commit()
    return redirigir(f"/tiempo?dia={d.isoformat()}", request, ("ok", f"Día confirmado ({n} registros)"))


@router.post("/{registro_id}/editar")
async def editar(registro_id: str, request: Request, s: Sesion = Depends(staff)):
    r = _registro(s, registro_id)
    if r.estado == "confirmado" and s.rol != "admin":
        return redirigir("/tiempo", request, ("aviso", "El tiempo confirmado solo lo puede cambiar un administrador"))
    f = await request.form()
    try:
        minutos = max(1, min(1440, int(str(f.get("minutos", r.minutos)))))
    except ValueError:
        minutos = r.minutos
    antes = {"minutos": r.minutos, "nota": r.nota, "facturable": r.facturable}
    r.minutos = minutos
    r.fin = r.inicio + timedelta(minutes=minutos)
    r.nota = str(f.get("nota", r.nota))[:500]
    r.facturable = f.get("facturable") == "1"
    r.revisar = False
    auditar(s, "tiempo_editado", "registro_tiempo", r.id, antes=antes, despues={"minutos": minutos, "nota": r.nota, "facturable": r.facturable})
    s.db.commit()
    dia = r.inicio.astimezone(tiempo.zona(s.tenant)).date().isoformat()
    return redirigir(f"/tiempo?dia={dia}", request, ("ok", "Tiempo corregido"))


@router.post("/{registro_id}/quitar")
def quitar(registro_id: str, request: Request, s: Sesion = Depends(staff)):
    r = _registro(s, registro_id)
    if r.estado == "confirmado" and s.rol != "admin":
        return redirigir("/tiempo", request, ("aviso", "El tiempo confirmado solo lo puede quitar un administrador"))
    dia = r.inicio.astimezone(tiempo.zona(s.tenant)).date().isoformat()
    auditar(s, "tiempo_quitado", "registro_tiempo", r.id, minutos=r.minutos, ticket=str(r.ticket_id))
    s.db.delete(r)
    s.db.commit()
    return redirigir(f"/tiempo?dia={dia}", request, ("ok", "Registro quitado"))


@router.get("/equipo", response_class=HTMLResponse)
def equipo(request: Request, dia: str = "", vista: str = "dia", desde: str = "", hasta: str = "", s: Sesion = Depends(gestion)):
    p = periodo(s, vista, dia, desde, hasta)
    personas = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.activo.is_(True),
                                                  Usuario.rol.in_(ROLES_STAFF)).order_by(Usuario.nombre)).scalars().all()
    if p["vista"] == "dia":
        filas = [(u, tiempo.resumen_dia(s.db, s.tenant, u, p["dia"])) for u in personas]
    else:
        filas = [(u, tiempo.resumen_periodo(s.db, s.tenant, u, p["desde"], p["hasta"])) for u in personas]
    return plantillas.respuesta(request, "tiempo/equipo.html", p | {"filas": filas})
