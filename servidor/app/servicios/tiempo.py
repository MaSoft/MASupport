"""Cronómetro y tiempo trabajado (ideas de Fresh Timer y Timer).

- Un cronómetro por persona: al empezar otro ticket, el anterior se para y se guarda solo.
- Lo cronometrado queda «pendiente» hasta que el técnico lo confirma (cierre del día). Lo confirmado cuenta para las
  estadísticas, la bolsa de horas del cliente y la exportación.
- Cronómetro olvidado: aviso a las N horas; a las M horas se para solo y queda marcado «revisar».
- Contadores del día como en la esquina de Timer: hoy, sin registrar, tickets y sesiones.
- Estatuto de los Trabajadores art. 20.3: es un control del trabajo por ticket; NO es el registro de jornada (art. 34.9).
"""

from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ajustes_empresa import ajuste
from app.modelos import Cronometro, Empresa, RegistroTiempo, Tenant, Ticket, Usuario
from app.servicios import avisos


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def zona(tenant: Tenant) -> ZoneInfo:
    return ZoneInfo(tenant.zona_horaria or "Europe/Madrid")


MAX_EN_MARCHA = 2


class ErrorCronometro(ValueError):
    """Operación no permitida con un mensaje para la persona."""


def cronometros_de(db: Session, tenant_id, usuario_id) -> list[Cronometro]:
    """Los de una persona: primero los que están en marcha (el más reciente antes), después los pausados."""
    lista = db.execute(select(Cronometro).where(Cronometro.tenant_id == tenant_id, Cronometro.usuario_id == usuario_id)).scalars().all()
    return sorted(lista, key=lambda c: (c.estado != "en_marcha", -c.inicio.timestamp()))


def en_marcha_de(db: Session, tenant_id, usuario_id) -> list[Cronometro]:
    return [c for c in cronometros_de(db, tenant_id, usuario_id) if c.estado == "en_marcha"]


def cronometro_de(db: Session, tenant_id, usuario_id) -> Cronometro | None:
    """El último en marcha (compatibilidad con la aplicación móvil, que muestra uno)."""
    lista = en_marcha_de(db, tenant_id, usuario_id)
    return lista[0] if lista else None


def cronometro_en(db: Session, tenant_id, usuario_id, ticket_id) -> Cronometro | None:
    return db.execute(select(Cronometro).where(Cronometro.tenant_id == tenant_id, Cronometro.usuario_id == usuario_id,
                                               Cronometro.ticket_id == ticket_id)).scalar_one_or_none()


def segundos(c: Cronometro, cuando: datetime | None = None) -> int:
    """Tiempo total de este cronómetro: lo acumulado más el tramo en marcha."""
    tramo = max(0.0, ((cuando or ahora()) - c.inicio).total_seconds()) if c.estado == "en_marcha" else 0
    return int((c.acumulado_seg or 0) + tramo)


def _cerrar_tramo(db: Session, tenant: Tenant, c: Cronometro, fin: datetime, revisar: bool = False, nota: str = "") -> RegistroTiempo | None:
    """Guarda el tramo en marcha como registro de tiempo (si dura 30 s o más: un arranque por error no deja registro)."""
    if c.estado != "en_marcha":
        return None
    seg = max(0.0, (fin - c.inicio).total_seconds())
    c.acumulado_seg = int((c.acumulado_seg or 0) + seg)
    if seg < 30:
        return None
    r = RegistroTiempo(tenant_id=tenant.id, ticket_id=c.ticket_id, usuario_id=c.usuario_id, inicio=c.inicio, fin=fin,
                       minutos=max(1, math.ceil(seg / 60)), origen="cronometro", revisar=revisar, nota=nota[:500])
    db.add(r)
    return r


def pausar(db: Session, tenant: Tenant, c: Cronometro, fin: datetime | None = None) -> RegistroTiempo | None:
    r = _cerrar_tramo(db, tenant, c, fin or ahora())
    c.estado = "pausado"
    return r


def reanudar(db: Session, tenant: Tenant, c: Cronometro) -> Cronometro:
    if c.estado == "en_marcha":
        return c
    if len(en_marcha_de(db, tenant.id, c.usuario_id)) >= MAX_EN_MARCHA:
        raise ErrorCronometro(f"Ya tienes {MAX_EN_MARCHA} cronómetros en marcha: pausa uno antes.")
    c.estado, c.inicio, c.aviso_enviado = "en_marcha", ahora(), False
    return c


def detener(db: Session, tenant: Tenant, c: Cronometro, fin: datetime | None = None, revisar: bool = False,
            nota: str = "") -> RegistroTiempo | None:
    r = _cerrar_tramo(db, tenant, c, fin or ahora(), revisar=revisar, nota=nota)
    db.delete(c)
    db.flush()
    return r


def parar(db: Session, tenant: Tenant, usuario: Usuario, fin: datetime | None = None, revisar: bool = False,
          nota: str = "", ticket: Ticket | None = None) -> RegistroTiempo | None:
    """Detiene el cronómetro de ese ticket o, sin ticket, el último en marcha (aplicación móvil y botón de la barra)."""
    c = cronometro_en(db, tenant.id, usuario.id, ticket.id) if ticket else cronometro_de(db, tenant.id, usuario.id)
    if c is None:
        return None
    return detener(db, tenant, c, fin=fin, revisar=revisar, nota=nota)


def iniciar(db: Session, tenant: Tenant, usuario: Usuario, ticket: Ticket, liberar: bool = False) -> Cronometro:
    """Empieza (o reanuda) el cronómetro del ticket. Con MAX_EN_MARCHA ya en marcha: error, o con «liberar» (la
    aplicación móvil, que trabaja con uno) se pausa el más antiguo."""
    c = cronometro_en(db, tenant.id, usuario.id, ticket.id)
    if c is not None and c.estado == "en_marcha":
        return c
    activos = en_marcha_de(db, tenant.id, usuario.id)
    if len(activos) >= MAX_EN_MARCHA:
        if not liberar:
            raise ErrorCronometro(f"Ya tienes {MAX_EN_MARCHA} cronómetros en marcha: pausa o detén uno antes.")
        pausar(db, tenant, activos[-1])
    if c is not None:
        c.estado, c.inicio, c.aviso_enviado = "en_marcha", ahora(), False
    else:
        c = Cronometro(tenant_id=tenant.id, usuario_id=usuario.id, ticket_id=ticket.id, inicio=ahora(), estado="en_marcha", acumulado_seg=0)
        db.add(c)
    if ticket.estado == "nuevo":
        ticket.estado = "abierto"
    return c


def manual(db: Session, tenant: Tenant, usuario: Usuario, ticket: Ticket, inicio: datetime, minutos: int,
           nota: str = "", facturable: bool = True) -> RegistroTiempo:
    minutos = max(1, min(int(minutos), 24 * 60))
    r = RegistroTiempo(tenant_id=tenant.id, ticket_id=ticket.id, usuario_id=usuario.id, inicio=inicio,
                       fin=inicio + timedelta(minutes=minutos), minutos=minutos, origen="manual", nota=nota[:500],
                       facturable=facturable)
    db.add(r)
    return r


def limites_dia(tenant: Tenant, dia: date) -> tuple[datetime, datetime]:
    z = zona(tenant)
    return (datetime.combine(dia, time(0), z).astimezone(timezone.utc),
            datetime.combine(dia + timedelta(days=1), time(0), z).astimezone(timezone.utc))


def hoy_local(tenant: Tenant) -> date:
    return ahora().astimezone(zona(tenant)).date()


def registros_dia(db: Session, tenant: Tenant, usuario_id, dia: date) -> list[RegistroTiempo]:
    a, b = limites_dia(tenant, dia)
    return list(db.execute(select(RegistroTiempo).where(
        RegistroTiempo.tenant_id == tenant.id, RegistroTiempo.usuario_id == usuario_id,
        RegistroTiempo.inicio >= a, RegistroTiempo.inicio < b).order_by(RegistroTiempo.inicio)).scalars())


def _jornada_hasta_ahora(tenant: Tenant, usuario: Usuario, dia: date) -> int:
    h = avisos.horario_de(tenant, usuario)
    if dia.weekday() not in set(h.get("dias") or []):
        return 0
    z = zona(tenant)
    ini = datetime.combine(dia, avisos._hhmm(h.get("inicio", "08:00"), time(8)), z)
    fin = datetime.combine(dia, avisos._hhmm(h.get("fin", "17:00"), time(17)), z)
    tope = min(fin, ahora().astimezone(z)) if dia == hoy_local(tenant) else fin
    return max(0, int((tope - ini).total_seconds() // 60))


def resumen_dia(db: Session, tenant: Tenant, usuario: Usuario, dia: date | None = None) -> dict:
    dia = dia or hoy_local(tenant)
    regs = registros_dia(db, tenant, usuario.id, dia)
    total = sum(r.minutos for r in regs)
    tickets = {r.ticket_id for r in regs}
    en_marcha = en_marcha_de(db, tenant.id, usuario.id) if dia == hoy_local(tenant) else []
    for c in en_marcha:
        total += int((ahora() - c.inicio).total_seconds() // 60)
        tickets.add(c.ticket_id)
    from app.servicios import fichajes
    if fichajes.aplica(tenant, usuario):
        js = fichajes.jornadas(db, tenant, usuario.id, dia, dia)
        jornada = sum(j["trabajado_seg"] for j in js) // 60
    else:
        jornada = _jornada_hasta_ahora(tenant, usuario, dia)
    return {"hoy": total, "sin_registrar": max(0, jornada - total),
            "tickets": len(tickets), "sesiones": len(regs) + len(en_marcha),
            "pendientes": sum(1 for r in regs if r.estado == "pendiente"), "revisar": sum(1 for r in regs if r.revisar)}


def registros_periodo(db: Session, tenant: Tenant, usuario_id, desde: date, hasta: date) -> list[RegistroTiempo]:
    a, _ = limites_dia(tenant, desde)
    _, b = limites_dia(tenant, hasta)
    return list(db.execute(select(RegistroTiempo).where(
        RegistroTiempo.tenant_id == tenant.id, RegistroTiempo.usuario_id == usuario_id,
        RegistroTiempo.inicio >= a, RegistroTiempo.inicio < b).order_by(RegistroTiempo.inicio)).scalars())


def resumen_periodo(db: Session, tenant: Tenant, usuario: Usuario, desde: date, hasta: date,
                    regs: list[RegistroTiempo] | None = None) -> dict:
    """Como resumen_dia pero de varios días (semana, mes o fechas elegidas), con una sola consulta de registros y de
    jornadas; «por_dia» = [(fecha, minutos registrados)]."""
    regs = registros_periodo(db, tenant, usuario.id, desde, hasta) if regs is None else regs
    z = zona(tenant)
    por_dia: dict[date, int] = {}
    for r in regs:
        d = r.inicio.astimezone(z).date()
        por_dia[d] = por_dia.get(d, 0) + r.minutos
    total = sum(por_dia.values())
    tickets = {r.ticket_id for r in regs}
    hoy = hoy_local(tenant)
    sesiones = len(regs)
    if desde <= hoy <= hasta:
        for c in en_marcha_de(db, tenant.id, usuario.id):
            m = int((ahora() - c.inicio).total_seconds() // 60)
            total += m
            por_dia[hoy] = por_dia.get(hoy, 0) + m
            tickets.add(c.ticket_id)
            sesiones += 1
    from app.servicios import fichajes
    if fichajes.aplica(tenant, usuario):
        jornada = sum(j["trabajado_seg"] for j in fichajes.jornadas(db, tenant, usuario.id, desde, hasta)) // 60
    else:
        jornada = sum(_jornada_hasta_ahora(tenant, usuario, desde + timedelta(days=i))
                      for i in range((min(hasta, hoy) - desde).days + 1)) if desde <= hoy else 0
    dias = [desde + timedelta(days=i) for i in range((hasta - desde).days + 1)]
    return {"hoy": total, "sin_registrar": max(0, jornada - total), "tickets": len(tickets), "sesiones": sesiones,
            "pendientes": sum(1 for r in regs if r.estado == "pendiente"), "revisar": sum(1 for r in regs if r.revisar),
            "por_dia": [(d, por_dia.get(d, 0)) for d in dias]}


def confirmar(db: Session, registros: list[RegistroTiempo]) -> int:
    n = 0
    for r in registros:
        if r.estado == "pendiente":
            r.estado = "confirmado"
            r.revisar = False
            r.confirmado_en = ahora()
            n += 1
    return n


def minutos_facturables(r: RegistroTiempo, empresa: Empresa | None, tenant: Tenant) -> int:
    """Tiempo mínimo facturable y redondeo hacia arriba (idea de MASatAutonomo). Solo para estimar/exportar."""
    if not r.facturable:
        return 0
    minimo = (empresa.minimo_facturable if empresa and empresa.minimo_facturable else None) or int(ajuste(tenant, "minimo_facturable") or 0)
    bloque = (empresa.redondeo_minutos if empresa and empresa.redondeo_minutos else None) or int(ajuste(tenant, "redondeo_minutos") or 0)
    m = max(r.minutos, minimo)
    if bloque > 1:
        m = int(math.ceil(m / bloque) * bloque)
    return m


def inicio_periodo_bolsa(empresa: Empresa, hoy: date) -> date:
    if empresa.bolsa_periodo == "anual":
        base = empresa.bolsa_inicio or date(hoy.year, 1, 1)
        inicio = date(hoy.year, base.month, min(base.day, 28))
        return inicio if inicio <= hoy else date(hoy.year - 1, base.month, min(base.day, 28))
    if empresa.bolsa_periodo == "total":
        return empresa.bolsa_inicio or date(2000, 1, 1)
    return date(hoy.year, hoy.month, 1)


def consumo_bolsa(db: Session, tenant: Tenant, empresa: Empresa) -> dict:
    """Minutos facturables confirmados de la empresa en el periodo de su bolsa."""
    hoy = hoy_local(tenant)
    desde = inicio_periodo_bolsa(empresa, hoy)
    a, _ = limites_dia(tenant, desde)
    regs = db.execute(select(RegistroTiempo).join(Ticket, Ticket.id == RegistroTiempo.ticket_id).where(
        RegistroTiempo.tenant_id == tenant.id, Ticket.empresa_id == empresa.id, RegistroTiempo.estado == "confirmado",
        RegistroTiempo.inicio >= a, Ticket.proyecto_id.is_(None))).scalars().all()
    usados = sum(minutos_facturables(r, empresa, tenant) for r in regs)
    return {"desde": desde, "usados": usados, "contratados": empresa.bolsa_minutos,
            "porcentaje": round(100 * usados / empresa.bolsa_minutos) if empresa.bolsa_minutos else 0}


def minutos_ticket(db: Session, ticket_id) -> int:
    return int(db.execute(select(func.coalesce(func.sum(RegistroTiempo.minutos), 0)).where(RegistroTiempo.ticket_id == ticket_id)).scalar())


def revisar_olvidados(db: Session, tenant: Tenant) -> int:
    """Trabajo periódico: avisa del cronómetro olvidado y lo para solo pasado el máximo."""
    aviso_h = float(ajuste(tenant, "aviso_cronometro_horas") or 2)
    max_h = float(ajuste(tenant, "cronometro_max_horas") or 10)
    n = 0
    for c in db.execute(select(Cronometro).where(Cronometro.tenant_id == tenant.id, Cronometro.estado == "en_marcha")).scalars().all():
        usuario = db.get(Usuario, c.usuario_id)
        ticket = db.get(Ticket, c.ticket_id)
        if usuario is None or ticket is None:
            continue
        horas = (ahora() - c.inicio).total_seconds() / 3600
        if horas >= max_h:
            detener(db, tenant, c, fin=c.inicio + timedelta(hours=max_h), revisar=True,
                    nota=f"Parado solo a las {max_h:g} h: revisa el tiempo real")
            avisos.notificar(db, tenant, usuario, "Cronómetro parado automáticamente",
                             f"Ticket {ticket.codigo}: llevaba {max_h:g} h. Revisa el tiempo en «Mi tiempo».", "/tiempo")
            n += 1
        elif horas >= aviso_h and not c.aviso_enviado:
            c.aviso_enviado = True
            avisos.notificar(db, tenant, usuario, "¿Sigue en marcha el cronómetro?",
                             f"Llevas {horas:.1f} h en el ticket {ticket.codigo}.", f"/tickets/{ticket.numero}")
            n += 1
    return n
