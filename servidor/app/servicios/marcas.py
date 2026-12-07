"""Escalado de tickets a coordinación y marcas personales en los tickets (destacados y seguimiento).

- Escalado: cualquiera del equipo que vea el ticket lo escala con un tipo y un motivo; el aviso va a coordinación
  (coordinadores y administradores) y, si es «para administración», también al rol Administración, que puede ver ese
  ticket mientras siga escalado. Uno abierto como mucho por ticket; queda en el historial del ticket.
- Destacados: cada persona marca los suyos con sus observaciones (nadie más los ve).
- Seguimiento: solo admin y coordinación. Cada mensaje nuevo del ticket (del cliente, del equipo, nota interna o cambio
  anotado por el sistema) crea una novedad para quien lo sigue, salvo para quien hizo el cambio.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.modelos import Escalado, Mensaje, Tenant, Ticket, TicketMarca, TicketNovedad, Usuario

TIPOS_ESCALADO = {"apoyo": "Necesito apoyo técnico", "administracion": "Ticket para administración",
                  "externo": "Ticket para soporte externo", "conflicto": "Situación de conflicto", "otros": "Otros"}
# Para pintar cualquier escalado (también la reclamación del cliente, que el equipo no puede elegir al escalar).
NOMBRES_ESCALADO = TIPOS_ESCALADO | {"reclamacion": "Reclamación del cliente"}
TIPOS_MARCA = ("destacado", "seguimiento")
ROLES_SEGUIMIENTO = ("admin", "coordinador")


class ErrorMarca(ValueError):
    pass


def ahora() -> datetime:
    return datetime.now(timezone.utc)


# ---- Escalado ----------------------------------------------------------------------------------------------------

def escalado_abierto(db: Session, ticket: Ticket) -> Escalado | None:
    """El escalado del EQUIPO abierto (las reclamaciones del cliente van aparte: servicios/reclamaciones.py)."""
    return db.execute(select(Escalado).where(Escalado.ticket_id == ticket.id, Escalado.atendido_en.is_(None),
                                             Escalado.tipo != "reclamacion")
                      .order_by(Escalado.creado.desc())).scalars().first()


def escalar(db: Session, tenant: Tenant, ticket: Ticket, autor: Usuario, tipo: str, motivo: str) -> Escalado:
    from app.servicios import avisos
    from app.servicios.tickets import mensaje_sistema
    motivo = " ".join((motivo or "").split())[:2000]
    if tipo not in TIPOS_ESCALADO:
        raise ErrorMarca("Elige el tipo de escalado")
    if not motivo:
        raise ErrorMarca("Explica el motivo del escalado" if tipo != "otros" else "Escribe de qué se trata")
    if escalado_abierto(db, ticket) is not None:
        raise ErrorMarca("Este ticket ya está escalado: espera a que coordinación lo atienda")
    e = Escalado(tenant_id=tenant.id, ticket_id=ticket.id, tipo=tipo, motivo=motivo, por_id=autor.id, respuesta="")
    db.add(e)
    if tipo == "conflicto":
        # Aviso permanente para el administrador (aunque se atienda, se resuelva o se borre el ticket).
        from app.servicios import conflictos
        conflictos.crear(db, tenant, ticket, e, autor)
    mensaje_sistema(db, ticket, f"Escalado: {TIPOS_ESCALADO[tipo].lower()} · {motivo} ({autor.nombre})")
    destino = avisos.coordinadores(db, tenant.id, ticket.sede_id)
    if tipo == "administracion":
        destino += list(db.execute(select(Usuario).where(Usuario.tenant_id == tenant.id, Usuario.activo.is_(True),
                                                         Usuario.rol == "administracion")).scalars())
    avisos.notificar_varios(db, tenant, destino, f"Escalado {ticket.codigo}: {TIPOS_ESCALADO[tipo]}", f"{autor.nombre}: {motivo[:300]}",
                            f"/tickets/{ticket.numero}" if tipo != "administracion" else f"/escalados/{ticket.numero}", excepto=autor.id)
    return e


def puede_atender(rol: str, e: Escalado) -> bool:
    return rol in ROLES_SEGUIMIENTO or (rol == "administracion" and e.tipo == "administracion")


def atender(db: Session, tenant: Tenant, ticket: Ticket, e: Escalado, actor: Usuario, respuesta: str = "") -> None:
    from app.servicios import avisos
    from app.servicios.tickets import mensaje_sistema
    if not puede_atender(actor.rol, e):
        raise ErrorMarca("No puedes dar por atendido este escalado")
    e.atendido_en, e.atendido_por_id, e.respuesta = ahora(), actor.id, " ".join((respuesta or "").split())[:2000]
    mensaje_sistema(db, ticket, f"Escalado atendido por {actor.nombre}" + (f": {e.respuesta}" if e.respuesta else ""))
    if e.por_id and e.por_id != actor.id:
        avisos.notificar(db, tenant, db.get(Usuario, e.por_id), f"Escalado atendido en {ticket.codigo}",
                         e.respuesta or f"Lo ha atendido {actor.nombre}", f"/tickets/{ticket.numero}")


def ve_por_escalado(db: Session, rol: str, ticket: Ticket) -> bool:
    """Administración solo ve los tickets que tiene escalados (mientras sigan abiertos)."""
    e = escalado_abierto(db, ticket)
    return rol == "administracion" and e is not None and e.tipo == "administracion"


# ---- Destacados y seguimiento --------------------------------------------------------------------------------------

def marca(db: Session, usuario_id, ticket: Ticket, tipo: str) -> TicketMarca | None:
    return db.execute(select(TicketMarca).where(TicketMarca.usuario_id == usuario_id, TicketMarca.ticket_id == ticket.id,
                                                TicketMarca.tipo == tipo)).scalar_one_or_none()


def marcar(db: Session, usuario: Usuario, ticket: Ticket, tipo: str, nota: str = "") -> TicketMarca:
    if tipo not in TIPOS_MARCA:
        raise ErrorMarca("Marca no válida")
    if tipo == "seguimiento" and usuario.rol not in ROLES_SEGUIMIENTO:
        raise ErrorMarca("El seguimiento es para coordinación y administración")
    m = marca(db, usuario.id, ticket, tipo)
    if m is None:
        m = TicketMarca(tenant_id=ticket.tenant_id, usuario_id=usuario.id, ticket_id=ticket.id, tipo=tipo, nota="", archivado=False)
        db.add(m)
    m.nota = (nota or "").strip()[:4000] if tipo == "destacado" else ""
    m.archivado = False
    return m


def hay(db: Session, usuario_id, tipo: str) -> bool:
    """La sección (Destacados o Seguimiento) solo sale si la persona tiene alguno, aunque esté archivado."""
    return db.execute(select(TicketMarca.id).where(TicketMarca.usuario_id == usuario_id, TicketMarca.tipo == tipo).limit(1)).first() is not None


def _texto_novedad(m: Mensaje) -> str:
    cuerpo = " ".join((m.cuerpo or "").split())
    if m.tipo == "sistema":
        return cuerpo[:300]
    if m.tipo == "it":
        return f"Nota del IT del cliente ({m.autor_nombre}): {cuerpo}"[:300]
    if m.tipo == "interno":
        return f"Nota interna de {m.autor_nombre}: {cuerpo}"[:300]
    if m.autor_contacto_id or not m.autor_usuario_id:
        return f"Mensaje de {m.autor_nombre or 'el cliente'}: {cuerpo}"[:300]
    return f"Respuesta de {m.autor_nombre}: {cuerpo}"[:300]


@event.listens_for(Session, "before_flush")
def _novedades_de_seguimiento(sesion: Session, _contexto, _instancias) -> None:
    nuevos = [o for o in sesion.new if isinstance(o, Mensaje)]
    if not nuevos:
        return
    with sesion.no_autoflush:
        seguidores: dict = {}
        for m in nuevos:
            if m.ticket_id not in seguidores:
                seguidores[m.ticket_id] = list(sesion.execute(select(TicketMarca.usuario_id).where(
                    TicketMarca.ticket_id == m.ticket_id, TicketMarca.tipo == "seguimiento")).scalars())
            for uid in seguidores[m.ticket_id]:
                if uid != m.autor_usuario_id:
                    sesion.add(TicketNovedad(tenant_id=m.tenant_id, usuario_id=uid, ticket_id=m.ticket_id, texto=_texto_novedad(m), leida=False))
