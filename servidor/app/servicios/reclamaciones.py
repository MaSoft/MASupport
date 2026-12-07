"""Escalados externos: la reclamación del cliente (0.27.0, petición del usuario, 21/10/2026).

- La pueden pedir el IT interino del cliente y los directivos del cliente con portal (solo empresas multiempresa).
- Solo si el plazo de resolución del ticket lleva más de 24 horas laborables vencido, contadas con el calendario de la
  política de plazos del ticket (horario y festivos; en una política 24×7, horas naturales). El ticket tiene que estar
  pendiente del equipo (nuevo o abierto): si espera al cliente o a un tercero, el plazo está parado y no vence.
- Motivo de una lista y explicación obligatoria.
- Llega a coordinación y al administrador (Escalados › Escalados externos); quien la pidió ve la respuesta en su ticket y
  recibe un aviso. Una abierta como mucho por ticket; tras la respuesta, se puede volver a reclamar cuando pasen otras 24
  horas laborables con el plazo vencido.
- Se guarda como un Escalado de tipo «reclamacion», aparte de los del equipo: no bloquea ni se mezcla con ellos.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modelos import Contacto, Empresa, Escalado, Tenant, Ticket, Usuario
from app.permisos import ROL_CLIENTE, ROL_IT_INTERINO

TIPO = "reclamacion"
NOMBRE = "Reclamación del cliente"
MOTIVOS = {"sin_respuesta": "Demasiado tiempo sin respuesta", "mal_resuelto": "No se ha solucionado correctamente",
           "repetido": "Ha vuelto a pasar", "sin_informacion": "No nos informan del avance",
           "impacto": "Afecta gravemente a nuestro trabajo", "otro": "Otro motivo"}
MARGEN_MIN = 24 * 60
MIN_EXPLICACION = 15
ESTADOS = ("nuevo", "abierto")


class ErrorReclamacion(ValueError):
    pass


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def disponible(tenant: Tenant) -> bool:
    """Solo en las empresas multiempresa (IT interno queda parado; decisión del usuario, 21/10/2026)."""
    return getattr(tenant, "tipo", "") != "it_interno"


def puede_pedir(db: Session, usuario: Usuario, ticket: Ticket) -> bool:
    """El IT interino de la empresa del ticket o un directivo de esa empresa."""
    if usuario.rol == ROL_IT_INTERINO:
        return bool(usuario.empresa_id) and usuario.empresa_id == ticket.empresa_id
    if usuario.rol == ROL_CLIENTE and usuario.contacto_id:
        c = db.get(Contacto, usuario.contacto_id)
        return c is not None and c.nivel == "directivo" and c.empresa_id is not None and c.empresa_id == ticket.empresa_id
    return False


def de_ticket(db: Session, ticket: Ticket) -> list[Escalado]:
    return list(db.execute(select(Escalado).where(Escalado.ticket_id == ticket.id, Escalado.tipo == TIPO)
                           .order_by(Escalado.creado)).scalars())


def abierta(db: Session, ticket: Ticket) -> Escalado | None:
    return next((e for e in reversed(de_ticket(db, ticket)) if e.atendido_en is None), None)


def _calendario(db: Session, tenant: Tenant, ticket: Ticket):
    from app.servicios.sla import Calendario
    from app.servicios.tickets import politica_de
    empresa = db.get(Empresa, ticket.empresa_id) if ticket.empresa_id else None
    return Calendario.de_politica(politica_de(db, tenant.id, empresa), tenant.zona_horaria)


def desde_cuando(db: Session, tenant: Tenant, ticket: Ticket) -> datetime | None:
    """Momento a partir del cual se puede reclamar: 24 h laborables tras el vencimiento (o tras la última respuesta a
    una reclamación, si es posterior)."""
    if not ticket.vence_resolucion:
        return None
    base = ticket.vence_resolucion
    atendidas = [e.atendido_en for e in de_ticket(db, ticket) if e.atendido_en]
    if atendidas:
        base = max(base, max(atendidas))
    return _calendario(db, tenant, ticket).sumar(base, MARGEN_MIN)


def situacion(db: Session, tenant: Tenant, usuario: Usuario, ticket: Ticket) -> dict:
    """Lo que necesita la ficha del cliente: si puede reclamar y, si no, por qué (y desde cuándo podrá)."""
    lista = de_ticket(db, ticket)
    r = {"visible": disponible(tenant) and puede_pedir(db, usuario, ticket), "puede": False, "porque": "", "desde": None,
         "lista": lista, "abierta": next((e for e in reversed(lista) if e.atendido_en is None), None)}
    if not r["visible"]:
        return r
    if r["abierta"] is not None:
        r["porque"] = "Ya hay una reclamación pendiente de respuesta de coordinación."
    elif ticket.estado not in ESTADOS:
        r["porque"] = ("El ticket está resuelto o cerrado: si no está solucionado, respóndelo para reabrirlo."
                       if ticket.estado in ("resuelto", "cerrado") else "El plazo está parado mientras el ticket está en espera.")
    else:
        desde = desde_cuando(db, tenant, ticket)
        r["desde"] = desde
        if desde is None:
            r["porque"] = "Este ticket no tiene plazo de resolución."
        elif ahora() < desde:
            r["porque"] = "Se puede reclamar cuando el plazo de resolución lleve más de 24 horas laborables vencido."
        else:
            r["puede"] = True
    return r


def reclamar(db: Session, tenant: Tenant, ticket: Ticket, usuario: Usuario, motivo: str, explicacion: str) -> Escalado:
    from app.servicios import avisos
    from app.servicios.tickets import mensaje_sistema
    s = situacion(db, tenant, usuario, ticket)
    if not s["visible"]:
        raise ErrorReclamacion("No puedes reclamar este ticket")
    if not s["puede"]:
        raise ErrorReclamacion(s["porque"])
    if motivo not in MOTIVOS:
        raise ErrorReclamacion("Elige el motivo de la reclamación")
    explicacion = " ".join((explicacion or "").split())[:2000]
    if len(explicacion) < MIN_EXPLICACION:
        raise ErrorReclamacion("Explica con claridad qué ha pasado (unas palabras como mínimo)")
    texto = f"{MOTIVOS[motivo]}: {explicacion}"
    e = Escalado(tenant_id=tenant.id, ticket_id=ticket.id, tipo=TIPO, motivo=texto, por_id=usuario.id, respuesta="")
    db.add(e)
    db.flush()
    quien = "el IT del cliente" if usuario.rol == ROL_IT_INTERINO else "un directivo del cliente"
    mensaje_sistema(db, ticket, f"Reclamación del cliente ({usuario.nombre}, {quien}): {texto}")
    avisos.notificar_varios(db, tenant, avisos.coordinadores(db, tenant.id), f"Reclamación del cliente en {ticket.codigo}",
                            f"{usuario.nombre}: {texto[:300]}", "/escalados#externos", urgente=True, excepto=usuario.id)
    return e


def atender(db: Session, tenant: Tenant, e: Escalado, actor: Usuario, respuesta: str) -> None:
    from app.servicios import avisos
    from app.servicios.marcas import ROLES_SEGUIMIENTO
    from app.servicios.tickets import mensaje_sistema
    if actor.rol not in ROLES_SEGUIMIENTO:
        raise ErrorReclamacion("Las reclamaciones las responden coordinación y el administrador")
    if e.tipo != TIPO or e.atendido_en is not None:
        raise ErrorReclamacion("Esta reclamación ya está respondida")
    respuesta = " ".join((respuesta or "").split())[:2000]
    if len(respuesta) < 5:
        raise ErrorReclamacion("Escribe la respuesta para el cliente")
    e.atendido_en, e.atendido_por_id, e.respuesta = ahora(), actor.id, respuesta
    ticket = db.get(Ticket, e.ticket_id)
    mensaje_sistema(db, ticket, f"Reclamación respondida por {actor.nombre}: {respuesta}")
    quien = db.get(Usuario, e.por_id) if e.por_id else None
    if quien is not None and quien.activo:
        enlace = f"/it-cliente/tickets/{ticket.numero}" if quien.rol == ROL_IT_INTERINO else f"/portal/tickets/{ticket.numero}"
        avisos.notificar(db, tenant, quien, f"Respuesta a tu reclamación de {ticket.codigo}", respuesta[:300], enlace)
