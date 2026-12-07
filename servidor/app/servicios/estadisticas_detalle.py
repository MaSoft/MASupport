"""Estadísticas en detalle de un técnico y de una empresa cliente en un periodo (Estadísticas › pulsar en la fila).

Técnico (para evaluarlo): sus tickets, plazos, valoraciones con comentario, tiempo registrado (y frente a la jornada
fichada), asistencias, escalados y cómo cierra. Empresa: lo mismo que el informe mensual (informes.datos_mensual) y,
además, quién la ha atendido, quién pide, por dónde entra, equipos con más incidencias, valoraciones y pedidos.
Sin cantidades económicas: solo tiempos, kilómetros y recuentos. «Aparcado» no cuenta.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modelos import (
    Asistencia, Categoria, Contacto, Empresa, Equipo, Escalado, Pedido, RegistroTiempo, Tenant, Ticket, TicketEquipo, Usuario,
)
from app.servicios import tiempo
from app.servicios.tickets import ABIERTOS, MODOS_CIERRE, NOMBRES_TIPO

PRIORIDADES = ("urgente", "alta", "media", "baja")


def _media(valores) -> int | None:
    valores = [v for v in valores if v is not None and v >= 0]
    return round(sum(valores) / len(valores)) if valores else None


def _pct(parte: int, total: int) -> int | None:
    return round(100 * parte / total) if total else None


def _fin(t: Ticket) -> datetime | None:
    return t.resuelto_en or t.cerrado_en


def _plazos(creados: list[Ticket], resueltos: list[Ticket]) -> dict:
    con_resp = [t for t in creados if t.primera_respuesta_en and t.vence_respuesta]
    con_res = [t for t in resueltos if t.vence_resolucion and _fin(t)]
    return {
        "pct_respuesta": _pct(sum(1 for t in con_resp if t.primera_respuesta_en <= t.vence_respuesta), len(con_resp)),
        "n_respuesta": len(con_resp),
        "pct_resolucion": _pct(sum(1 for t in con_res if _fin(t) <= t.vence_resolucion), len(con_res)),
        "n_resolucion": len(con_res),
        "media_respuesta": _media([(t.primera_respuesta_en - t.creado).total_seconds() / 60 for t in creados if t.primera_respuesta_en]),
        "media_resolucion": _media([(_fin(t) - t.creado).total_seconds() / 60 for t in resueltos if _fin(t)]),
    }


def _valoraciones(resueltos: list[Ticket]) -> dict:
    con = [t for t in resueltos if t.satisfaccion]
    return {"media": round(sum(t.satisfaccion for t in con) / len(con), 1) if con else None, "n": len(con),
            "reparto": {i: sum(1 for t in con if t.satisfaccion == i) for i in range(5, 0, -1)},
            "lista": sorted(con, key=lambda t: _fin(t) or t.creado, reverse=True)}


def _por_dia(regs, z) -> list[tuple[date, int]]:
    dias: dict = defaultdict(int)
    for r in regs:
        dias[r.inicio.astimezone(z).date()] += r.minutos
    return sorted(dias.items())


def tecnico(db: Session, tenant: Tenant, u: Usuario, d: date, h: date) -> dict:
    a, _ = tiempo.limites_dia(tenant, d)
    _, b = tiempo.limites_dia(tenant, h)
    tid, z = tenant.id, tiempo.zona(tenant)
    vivos = Ticket.estado != "aparcado"
    asignados = db.execute(select(Ticket).where(Ticket.tenant_id == tid, Ticket.asignado_id == u.id, Ticket.creado >= a, Ticket.creado < b,
                                                vivos)).scalars().all()
    fin_de = func.coalesce(Ticket.resuelto_en, Ticket.cerrado_en)
    resueltos = db.execute(select(Ticket).where(Ticket.tenant_id == tid, Ticket.asignado_id == u.id, fin_de >= a, fin_de < b,
                                                vivos)).scalars().all()
    ahora = datetime.now(timezone.utc)
    abiertos = db.execute(select(Ticket).where(Ticket.tenant_id == tid, Ticket.asignado_id == u.id, Ticket.estado.in_(ABIERTOS))).scalars().all()
    fuera_plazo = sum(1 for t in abiertos if t.estado in ("nuevo", "abierto") and (
        (t.primera_respuesta_en is None and t.vence_respuesta and t.vence_respuesta < ahora) or (t.vence_resolucion and t.vence_resolucion < ahora)))
    regs = db.execute(select(RegistroTiempo).where(RegistroTiempo.tenant_id == tid, RegistroTiempo.usuario_id == u.id,
                                                   RegistroTiempo.inicio >= a, RegistroTiempo.inicio < b)).scalars().all()
    tickets_regs = {t.id: t for t in db.execute(select(Ticket).where(Ticket.id.in_({r.ticket_id for r in regs}))).scalars()} if regs else {}
    empresas = {e.id: e for e in db.execute(select(Empresa).where(Empresa.tenant_id == tid)).scalars()}
    facturable = 0
    por_empresa: dict = defaultdict(lambda: {"minutos": 0, "tickets": set()})
    por_ticket: dict = defaultdict(int)
    for r in regs:
        t = tickets_regs.get(r.ticket_id)
        e = empresas.get(t.empresa_id) if t else None
        if r.estado == "confirmado":
            facturable += tiempo.minutos_facturables(r, e, tenant)
        fila = por_empresa[e.nombre if e else "Sin empresa"]
        fila["minutos"] += r.minutos
        fila["tickets"].add(r.ticket_id)
        por_ticket[r.ticket_id] += r.minutos
    minutos = sum(r.minutos for r in regs)
    # Jornada fichada (si la empresa tiene el control horario): cuánto de ella queda registrado en tickets.
    from app.servicios import fichajes
    jornada_min = None
    if fichajes.aplica(tenant, u):
        jornada_min = sum(j["trabajado_seg"] for j in fichajes.jornadas(db, tenant, u.id, d, h) if d <= j["dia"] <= h) // 60
    asis = db.execute(select(Asistencia).where(Asistencia.tenant_id == tid, Asistencia.ejecutor_id == u.id,
                                               Asistencia.estado.in_(("terminada", "validada")),
                                               func.coalesce(Asistencia.salida_en, Asistencia.firmado_en, Asistencia.llegada_en) >= a,
                                               func.coalesce(Asistencia.salida_en, Asistencia.firmado_en, Asistencia.llegada_en) < b)).scalars().all()
    escalados = db.execute(select(Escalado).where(Escalado.tenant_id == tid, Escalado.por_id == u.id, Escalado.creado >= a,
                                                  Escalado.creado < b)).scalars().all()
    cats = {c.id: c.nombre for c in db.execute(select(Categoria).where(Categoria.tenant_id == tid)).scalars()}
    ids = {t.id for t in asignados} | {t.id for t in resueltos} | set(por_ticket)
    lista = db.execute(select(Ticket).where(Ticket.id.in_(ids)).order_by(Ticket.numero.desc())).scalars().all() if ids else []
    return {
        "asignados": len(asignados), "resueltos": len(resueltos), "abiertos": len(abiertos), "fuera_plazo": fuera_plazo,
        "plazos": _plazos(asignados, resueltos), "valoraciones": _valoraciones(resueltos),
        "minutos": minutos, "confirmado": sum(r.minutos for r in regs if r.estado == "confirmado"),
        "pendiente": sum(r.minutos for r in regs if r.estado != "confirmado"), "revisar": sum(1 for r in regs if r.revisar),
        "facturable": facturable, "tickets_trabajados": len(por_ticket), "media_por_ticket": _media(list(por_ticket.values())),
        "por_empresa": sorted(((k, v["minutos"], len(v["tickets"])) for k, v in por_empresa.items()), key=lambda x: -x[1]),
        "por_dia": _por_dia(regs, z), "jornada_min": jornada_min,
        "pct_jornada": _pct(minutos, jornada_min) if jornada_min else None,
        "asistencias": len(asis), "asis_minutos": sum(x.minutos for x in asis), "asis_km": sum(x.km or 0 for x in asis),
        "asis_presencial": sum(1 for x in asis if x.modalidad == "presencial"), "asis_validadas": sum(1 for x in asis if x.estado == "validada"),
        "escalados": Counter(x.tipo for x in escalados),
        "cierres": Counter(MODOS_CIERRE.get((t.cierre or {}).get("modo", ""), "Sin registrar") for t in resueltos),
        "por_categoria": Counter(cats.get(t.categoria_id, "Sin categoría") for t in resueltos),
        "por_prioridad": {p: sum(1 for t in resueltos if t.prioridad == p) for p in PRIORIDADES},
        "lista": lista, "por_ticket": por_ticket, "empresas": empresas,
    }


def empresa(db: Session, tenant: Tenant, e: Empresa, d: date, h: date) -> dict:
    from app.servicios import informes
    datos = informes.datos_mensual(db, tenant, e, d, h)
    a, _ = tiempo.limites_dia(tenant, d)
    _, b = tiempo.limites_dia(tenant, h)
    tid = tenant.id
    recibidos = [t for t in datos["recibidos"] if t.estado != "aparcado"]
    resueltos = [t for t in datos["resueltos"] if t.estado != "aparcado"]
    # Quién la ha atendido: tiempo registrado (todo, confirmado o no) y tickets resueltos por cada técnico.
    regs = db.execute(select(RegistroTiempo, Ticket).join(Ticket, Ticket.id == RegistroTiempo.ticket_id).where(
        RegistroTiempo.tenant_id == tid, Ticket.empresa_id == e.id, RegistroTiempo.inicio >= a, RegistroTiempo.inicio < b)).all()
    personas = {u.id: u.nombre for u in db.execute(select(Usuario).where(Usuario.tenant_id == tid)).scalars()}
    tecnicos: dict = defaultdict(lambda: {"minutos": 0, "tickets": set(), "resueltos": 0})
    for r, t in regs:
        tecnicos[r.usuario_id]["minutos"] += r.minutos
        tecnicos[r.usuario_id]["tickets"].add(t.id)
    for t in resueltos:
        if t.asignado_id:
            tecnicos[t.asignado_id]["resueltos"] += 1
    por_tecnico = sorted(((personas.get(k, "—"), k, v["minutos"], len(v["tickets"]), v["resueltos"]) for k, v in tecnicos.items()),
                         key=lambda x: -x[2])
    # Quién pide: solicitudes recibidas por persona del cliente.
    contactos = {c.id: c for c in db.execute(select(Contacto).where(Contacto.tenant_id == tid, Contacto.empresa_id == e.id)).scalars()}
    pide: dict = defaultdict(lambda: {"recibidos": 0, "abiertos": 0, "resueltos": 0})
    for t in recibidos:
        pide[t.contacto_id]["recibidos"] += 1
        if t.estado in ABIERTOS:
            pide[t.contacto_id]["abiertos"] += 1
    for t in resueltos:
        pide[t.contacto_id]["resueltos"] += 1
    def nombre_c(cid):
        c = contactos.get(cid)
        return "Sin persona" if c is None else ("Contacto suprimido" if c.bloqueado_en else c.nombre)
    por_solicitante = sorted(((nombre_c(k), v["recibidos"], v["abiertos"], v["resueltos"]) for k, v in pide.items()), key=lambda x: -x[1])
    equipos = Counter()
    if recibidos:
        for eq_id, n in db.execute(select(TicketEquipo.equipo_id, func.count()).where(TicketEquipo.ticket_id.in_([t.id for t in recibidos]))
                                   .group_by(TicketEquipo.equipo_id)).all():
            equipos[eq_id] = n
    nombres_eq = {}
    if equipos:
        from app.servicios.it import nombre_equipo
        nombres_eq = {x.id: nombre_equipo(x) for x in db.execute(select(Equipo).where(Equipo.id.in_(list(equipos)))).scalars()}
    escalados = db.execute(select(func.count()).select_from(Escalado).join(Ticket, Ticket.id == Escalado.ticket_id).where(
        Escalado.tenant_id == tid, Ticket.empresa_id == e.id, Escalado.creado >= a, Escalado.creado < b)).scalar()
    pedidos = Counter(x for x in db.execute(select(Pedido.estado).where(Pedido.tenant_id == tid, Pedido.empresa_id == e.id,
                                                                        Pedido.creado >= a, Pedido.creado < b)).scalars())
    return datos | {
        "recibidos": recibidos, "resueltos": resueltos, "plazos": _plazos(recibidos, resueltos), "valoraciones": _valoraciones(resueltos),
        "por_tecnico": por_tecnico, "por_solicitante": por_solicitante, "por_origen": Counter(t.origen for t in recibidos),
        "equipos": [(nombres_eq.get(k, "—"), k, n) for k, n in equipos.most_common(10)], "escalados": escalados, "pedidos": pedidos,
        "por_tipo": Counter(NOMBRES_TIPO.get(t.tipo, t.tipo) for t in recibidos), "personas": personas,
        "abiertos_ahora": db.execute(select(func.count()).select_from(Ticket).where(Ticket.tenant_id == tid, Ticket.empresa_id == e.id,
                                                                                   Ticket.estado.in_(ABIERTOS))).scalar(),
    }


def valoraciones(db: Session, tenant: Tenant, a: datetime, b: datetime, *, tecnico_id=None, empresa_id=None,
                 tecnicos: list | None = None) -> list[Ticket]:
    """Tickets valorados por el cliente con la resolución entre a y b (más recientes primero). ``tecnicos``: solo esos."""
    fin_de = func.coalesce(Ticket.resuelto_en, Ticket.cerrado_en)
    q = select(Ticket).where(Ticket.tenant_id == tenant.id, Ticket.satisfaccion.is_not(None), fin_de >= a, fin_de < b)
    if tecnico_id is not None:
        q = q.where(Ticket.asignado_id == tecnico_id)
    if empresa_id is not None:
        q = q.where(Ticket.empresa_id == empresa_id)
    if tecnicos is not None:
        q = q.where(Ticket.asignado_id.in_(tecnicos))
    return list(db.execute(q.order_by(fin_de.desc()).limit(500)).scalars())


def valoraciones_por_tecnico(lista: list[Ticket], nombres: dict) -> list[tuple]:
    """(id, nombre, media, número, valoraciones de 1-2 estrellas) de cada técnico, peor media primero."""
    grupos: dict = defaultdict(list)
    for t in lista:
        grupos[t.asignado_id].append(t.satisfaccion)
    filas = [(uid, nombres.get(uid, "Sin asignar"), round(sum(v) / len(v), 1), len(v), sum(1 for x in v if x <= 2))
             for uid, v in grupos.items()]
    return sorted(filas, key=lambda f: (f[2], -f[3]))
