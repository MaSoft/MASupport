"""Proyectos: varios tickets de un cliente con un presupuesto en horas (nunca importes). Lo gestionan administración
y coordinación; el cliente no ve el avance, recibe un informe en PDF con aprobación (servicios/informes.py). El tiempo de
los tickets del proyecto cuenta para el proyecto y no para la bolsa de horas del cliente."""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modelos import (
    Asistencia, Pedido, Proyecto, RegistroTiempo, Tenant,
    Ticket, Usuario,
)
from app.servicios import avisos

ACTIVOS = ("propuesta", "aprobado", "en_curso")


def tecnicos_de(db: Session, p: Proyecto) -> set:
    from app.modelos import ProyectoTecnico
    return set(db.execute(select(ProyectoTecnico.usuario_id).where(ProyectoTecnico.proyecto_id == p.id)).scalars())


def puede_ver(db: Session, rol: str, uid, p: Proyecto) -> bool:
    """Administración y coordinación, todos; el resto del equipo, los que tiene asignados o de los que es responsable."""
    return rol in ("admin", "coordinador") or p.responsable_id == uid or uid in tecnicos_de(db, p)


def de_usuario(db: Session, tenant_id, uid) -> list[Proyecto]:
    from app.modelos import ProyectoTecnico
    asignados = select(ProyectoTecnico.proyecto_id).where(ProyectoTecnico.tenant_id == tenant_id, ProyectoTecnico.usuario_id == uid)
    return list(db.execute(select(Proyecto).where(Proyecto.tenant_id == tenant_id, (Proyecto.responsable_id == uid) | Proyecto.id.in_(asignados))
                           .order_by(Proyecto.numero.desc())).scalars())


def siguiente_numero(db: Session, tenant_id) -> int:
    return int(db.execute(select(func.coalesce(func.max(Proyecto.numero), 0)).where(Proyecto.tenant_id == tenant_id)).scalar()) + 1


def tickets_de(db: Session, p: Proyecto) -> list[Ticket]:
    return list(db.execute(select(Ticket).where(Ticket.tenant_id == p.tenant_id, Ticket.proyecto_id == p.id)
                           .order_by(Ticket.numero)).scalars())


def consumo(db: Session, p: Proyecto) -> dict:
    """Minutos registrados en sus tickets (todos y confirmados), por técnico y por ticket, y % del presupuesto."""
    regs = db.execute(select(RegistroTiempo).join(Ticket, Ticket.id == RegistroTiempo.ticket_id).where(
        RegistroTiempo.tenant_id == p.tenant_id, Ticket.proyecto_id == p.id)).scalars().all()
    por_tecnico: dict = defaultdict(int)
    por_ticket: dict = defaultdict(int)
    for r in regs:
        por_tecnico[r.usuario_id] += r.minutos
        por_ticket[r.ticket_id] += r.minutos
    total = sum(r.minutos for r in regs)
    confirmados = sum(r.minutos for r in regs if r.estado == "confirmado")
    pres = p.minutos_presupuestados or 0
    return {"total": total, "confirmados": confirmados, "pendientes": total - confirmados, "presupuesto": pres,
            "restante": pres - total if pres else 0, "porcentaje": round(100 * total / pres) if pres else 0,
            "por_tecnico": dict(por_tecnico), "por_ticket": dict(por_ticket)}


def asistencias_de(db: Session, p: Proyecto) -> list[Asistencia]:
    return list(db.execute(select(Asistencia).join(Ticket, Ticket.id == Asistencia.ticket_id).where(
        Asistencia.tenant_id == p.tenant_id, Ticket.proyecto_id == p.id).order_by(Asistencia.numero)).scalars())


def pedidos_de(db: Session, p: Proyecto) -> list[Pedido]:
    return list(db.execute(select(Pedido).join(Ticket, Ticket.id == Pedido.ticket_id).where(
        Pedido.tenant_id == p.tenant_id, Ticket.proyecto_id == p.id).order_by(Pedido.numero)).scalars())


def revisar_consumo(db: Session, tenant: Tenant) -> int:
    """Trabajo periódico: aviso a coordinación (y al responsable) al llegar al 80 % y al 100 % del presupuesto, una vez
    por nivel. Si se amplía el presupuesto y baja el consumo, el aviso vuelve a quedar pendiente."""
    n = 0
    for p in db.execute(select(Proyecto).where(Proyecto.tenant_id == tenant.id, Proyecto.estado.in_(ACTIVOS),
                                               Proyecto.minutos_presupuestados > 0)).scalars().all():
        c = consumo(db, p)
        nivel = 100 if c["porcentaje"] >= 100 else (80 if c["porcentaje"] >= 80 else 0)
        if nivel > (p.aviso_nivel or 0):
            destino = avisos.coordinadores(db, tenant.id)
            if p.responsable_id:
                r = db.get(Usuario, p.responsable_id)
                if r and r not in destino:
                    destino.append(r)
            avisos.notificar_varios(db, tenant, destino, f"Proyecto {p.numero} al {c['porcentaje']} % de las horas",
                                    f"{p.nombre}: {c['total'] // 60} h {c['total'] % 60:02d} min de {c['presupuesto'] // 60} h",
                                    f"/proyectos/{p.numero}", urgente=nivel == 100)
            n += 1
        p.aviso_nivel = nivel
    db.commit()
    return n
