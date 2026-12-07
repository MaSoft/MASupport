"""Derechos de las personas y plazos de conservación.

- Acceso y portabilidad (RGPD arts. 15 y 20): exportación de los datos de un contacto en JSON.
- Supresión (RGPD art. 17) con BLOQUEO (LOPDGDD art. 32): el contacto queda oculto y sin tratar (tampoco se ve en
  pantalla); solo un administrador puede extraerlo para jueces, Ministerio Fiscal o autoridades (queda en auditoría).
  Pasado el plazo de bloqueo de la empresa (Ajustes), se destruye: nombre, correo, teléfono y sus mensajes y adjuntos.
- Retención de tickets cerrados (RGPD art. 5.1.e): opcional, la decide cada empresa de soporte.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ajustes_empresa import ajuste
from app.modelos import TIPOS_EQUIPO, Adjunto, Contacto, Equipo, Mensaje, Tenant, Ticket, Usuario
from app.servicios import adjuntos as adj


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def datos_contacto(db: Session, tenant: Tenant, c: Contacto) -> dict:
    tickets = db.execute(select(Ticket).where(Ticket.tenant_id == tenant.id, Ticket.contacto_id == c.id).order_by(Ticket.numero)).scalars().all()
    salida = []
    for t in tickets:
        mensajes = db.execute(select(Mensaje).where(Mensaje.ticket_id == t.id, Mensaje.tipo == "publico").order_by(Mensaje.creado)).scalars().all()
        salida.append({"numero": t.numero, "asunto": t.asunto, "estado": t.estado, "creado": t.creado.isoformat(),
                       "satisfaccion": t.satisfaccion, "mensajes": [
                           {"fecha": m.creado.isoformat(), "autor": m.autor_nombre, "texto": m.cuerpo} for m in mensajes]})
    equipos = db.execute(select(Equipo).where(Equipo.tenant_id == tenant.id, Equipo.contacto_id == c.id)).scalars().all()
    return {"contacto": {"nombre": c.nombre, "email": c.email, "telefono": c.telefono, "cargo": c.cargo,
                         "alta": c.creado.isoformat()}, "tickets": salida,
            "equipos": [{"tipo": TIPOS_EQUIPO.get(e.tipo, e.tipo), "marca": e.marca, "modelo": e.modelo, "numero_serie": e.numero_serie,
                         "estado": e.estado} for e in equipos]}


def bloquear_contacto(db: Session, tenant: Tenant, c: Contacto) -> None:
    c.bloqueado_en = ahora()
    c.activo = False
    for u in db.execute(select(Usuario).where(Usuario.tenant_id == tenant.id, Usuario.contacto_id == c.id)).scalars():
        u.activo = False
        u.sesiones_validas_desde = ahora()


def destruir_contacto(db: Session, tenant: Tenant, c: Contacto) -> None:
    for m in db.execute(select(Mensaje).where(Mensaje.tenant_id == tenant.id, Mensaje.autor_contacto_id == c.id)).scalars():
        for a in db.execute(select(Adjunto).where(Adjunto.mensaje_id == m.id)).scalars():
            adj.borrar_archivo(a.ruta)
            db.delete(a)
        m.cuerpo = "[Contenido eliminado por supresión de datos]"
        m.cuerpo_html = ""
        m.autor_nombre = "Contacto suprimido"
    for e in db.execute(select(Equipo).where(Equipo.tenant_id == tenant.id, Equipo.contacto_id == c.id)).scalars():
        e.contacto_id = None
    c.nombre = "Contacto suprimido"
    c.email = ""
    c.telefono = ""
    c.cargo = ""
    for u in db.execute(select(Usuario).where(Usuario.tenant_id == tenant.id, Usuario.contacto_id == c.id)).scalars():
        db.delete(u)


def tareas_retencion(db: Session, tenant: Tenant) -> dict:
    """Trabajo diario: destruye contactos bloqueados vencidos y, si la empresa lo configuró, tickets cerrados antiguos."""
    hecho = {"contactos": 0, "tickets": 0}
    anios = int(ajuste(tenant, "bloqueo_anios") or 5)
    limite = ahora() - timedelta(days=365 * anios)
    for c in db.execute(select(Contacto).where(Contacto.tenant_id == tenant.id, Contacto.bloqueado_en.is_not(None),
                                               Contacto.bloqueado_en < limite, Contacto.email != "")).scalars().all():
        destruir_contacto(db, tenant, c)
        hecho["contactos"] += 1
    anios_t = int(ajuste(tenant, "retencion_tickets_anios") or 0)
    if anios_t > 0:
        limite_t = ahora() - timedelta(days=365 * anios_t)
        for t in db.execute(select(Ticket).where(Ticket.tenant_id == tenant.id, Ticket.estado == "cerrado",
                                                 Ticket.cerrado_en < limite_t)).scalars().all():
            for a in db.execute(select(Adjunto).where(Adjunto.ticket_id == t.id)).scalars():
                adj.borrar_archivo(a.ruta)
            db.delete(t)
            hecho["tickets"] += 1
    return hecho
