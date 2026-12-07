"""Quién ve qué. «Cada uno ve solo lo suyo» se decide AQUÍ, en el servidor, para cada consulta.

- admin, coordinador: todo lo de su empresa de soporte.
- supervisor: los tickets de los grupos que supervisa y los asignados a él.
- tecnico: los tickets asignados a él y aquellos en los que tiene una asistencia (y la cola sin asignar solo si la
  empresa lo permite en Ajustes).
- externo_responsable: las asistencias de su empresa externa; externo_tecnico: solo las suyas. Nunca la conversación
  completa del ticket.
- cliente: sus tickets, aquellos en los que le han puesto en copia y los de su empresa si el contacto tiene «ve los
  tickets de su empresa». Pedidos y equipos solo con nivel «autorizado» o «directivo» (el nivel «usuario» solo tickets).
- it_interino: el IT propio de UNA empresa cliente (usuarios.empresa_id). Ve todos los tickets y el inventario de esa
  empresa, sin cambiar nada: lo único que hace es añadir notas para el equipo (moradas). No está en ninguna lista de
  roles del personal, así que todo lo del equipo se le niega en el servidor sin tocar cada ruta.
- administracion: solo la bandeja de pedidos (presupuesto, aceptación, pedido al proveedor). Ni tickets ni asistencias.

IT interno con sedes (0.23.0, servicios/sedes.py): a quien tiene sedes asignadas (coordinador, supervisor, técnico,
administración) todo lo anterior se le limita además a esas sedes, más lo que aún no tiene sede y lo que se le asigna a él.
El administrador ve siempre todas.

Gestión IT: el inventario completo lo ven admin y coordinador; el resto del personal y los externos, los equipos de sus
tickets, asistencias y pedidos; el cliente, los suyos (o los de su empresa con «ve los tickets de su empresa»); el IT
interino, los de su empresa (solo consulta).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import false, or_, select

from app.modelos import (
    Asistencia, AsistenciaEquipo, AsistenciaPedido, ConfiguracionEquipo, Equipo, GrupoMiembro, Pedido, Proyecto, ProyectoTecnico, Ticket,
    TicketCopia, TicketEquipo,
)

from app.servicios import sedes as _sedes

if TYPE_CHECKING:
    from app.contexto import Sesion

ROLES_STAFF = ("admin", "coordinador", "supervisor", "tecnico")
ROLES_GESTION = ("admin", "coordinador")
ROLES_EXTERNOS = ("externo_responsable", "externo_tecnico")
ROL_CLIENTE = "cliente"
ROL_ADMINISTRACION = "administracion"
ROL_IT_INTERINO = "it_interino"
# Personal propio (página «Equipo» de Administración): técnicos y administración.
ROLES_EQUIPO = ROLES_STAFF + (ROL_ADMINISTRACION,)
# Control horario de todo el personal (ver, exportar para la gestoría, resolver correcciones, enlace de la Inspección):
# administrador, coordinación y Administración (petición del usuario, 21/10/2026).
ROLES_JORNADA = ROLES_GESTION + (ROL_ADMINISTRACION,)
TODOS_LOS_ROLES = ROLES_EQUIPO + ROLES_EXTERNOS + (ROL_CLIENTE, ROL_IT_INTERINO)
# Doble factor obligatorio de partida: NINGÚN rol (decisión del usuario, 18/10/2026). Se activa o se quita por cuenta en
# Administración › Doble factor, también en la del administrador. El superadministrador de la plataforma va aparte.
ROLES_2FA_OBLIGATORIO: tuple[str, ...] = ()

from app.vocabulario import SegunTipo  # noqa: E402

NOMBRES_ROL = SegunTipo({
    "admin": "Administrador", "coordinador": "Coordinador", "supervisor": "Supervisor", "tecnico": "Técnico",
    "externo_responsable": "Responsable externo", "externo_tecnico": "Técnico externo", "cliente": "Cliente",
    "administracion": "Administración", "it_interno": "IT interino",
}, {"cliente": "Empleado"})


def exige_2fa(u) -> bool:
    """¿Esta cuenta tiene que activar el doble factor? Lo decide el administrador en cada cuenta (de partida, no)."""
    if u.exige_2fa is not None:
        return bool(u.exige_2fa)
    return u.rol in ROLES_2FA_OBLIGATORIO


def es_staff(rol: str) -> bool:
    return rol in ROLES_STAFF


def es_gestion(rol: str) -> bool:
    return rol in ROLES_GESTION


def gestiona_jornada(rol: str) -> bool:
    return rol in ROLES_JORNADA


def es_externo(rol: str) -> bool:
    return rol in ROLES_EXTERNOS


def es_cliente(rol: str) -> bool:
    return rol == ROL_CLIENTE


def es_administracion(rol: str) -> bool:
    return rol == ROL_ADMINISTRACION


def gestiona_pedidos(rol: str) -> bool:
    """Registra presupuesto, aceptación del cliente y pedido al proveedor."""
    return rol in ("admin", ROL_ADMINISTRACION)


def grupos_supervisados(s: "Sesion") -> list:
    return list(s.db.execute(select(GrupoMiembro.grupo_id).where(
        GrupoMiembro.tenant_id == s.tid, GrupoMiembro.usuario_id == s.uid, GrupoMiembro.supervisa.is_(True))).scalars())


def filtro_tickets(s: "Sesion"):
    """Condición SQL de los tickets que puede ver la persona (siempre dentro de su empresa de soporte)."""
    base = (Ticket.tenant_id == s.tid) & _sedes.ambito_columna(s, Ticket.sede_id, Ticket.asignado_id)
    rol = s.rol
    if rol in ROLES_GESTION:
        return base
    if rol in ("supervisor", "tecnico"):
        con_asistencia = select(Asistencia.ticket_id).where(Asistencia.tenant_id == s.tid, Asistencia.ejecutor_id == s.uid)
        # Los técnicos asignados a un proyecto (y su responsable) ven los tickets del proyecto.
        mis_proyectos = select(ProyectoTecnico.proyecto_id).where(ProyectoTecnico.tenant_id == s.tid, ProyectoTecnico.usuario_id == s.uid) \
            .union(select(Proyecto.id).where(Proyecto.tenant_id == s.tid, Proyecto.responsable_id == s.uid))
        opciones = [Ticket.asignado_id == s.uid, Ticket.id.in_(con_asistencia), Ticket.proyecto_id.in_(mis_proyectos)]
        if rol == "supervisor":
            grupos = grupos_supervisados(s)
            if grupos:
                opciones.append(Ticket.grupo_id.in_(grupos))
        if rol == "tecnico" and s.tenant.ajustes.get("tecnicos_ven_cola"):
            opciones.append(Ticket.asignado_id.is_(None))
        return base & or_(*opciones)
    if rol == ROL_IT_INTERINO:
        return base & (Ticket.empresa_id == s.usuario.empresa_id) if s.usuario.empresa_id else false()
    if rol == ROL_CLIENTE and s.contacto is not None:
        en_copia = Ticket.id.in_(select(TicketCopia.ticket_id).where(TicketCopia.tenant_id == s.tid, TicketCopia.contacto_id == s.contacto.id))
        if s.contacto.ve_tickets_empresa and s.contacto.empresa_id:
            return base & or_(Ticket.contacto_id == s.contacto.id, Ticket.empresa_id == s.contacto.empresa_id, en_copia)
        return base & or_(Ticket.contacto_id == s.contacto.id, en_copia)
    return false()


def es_it_interino(s: "Sesion") -> bool:
    """IT propio de una empresa cliente: ve sus tickets y su inventario y solo añade notas para el equipo de soporte."""
    return s.rol == ROL_IT_INTERINO and s.usuario.empresa_id is not None


def puede_pedir(s: "Sesion") -> bool:
    """Cliente con nivel autorizado o directivo: pide material, acepta presupuestos y ve pedidos y equipos."""
    return bool(s.cliente and s.contacto is not None and s.contacto.nivel in ("autorizado", "directivo"))


def filtro_asistencias(s: "Sesion"):
    base = Asistencia.tenant_id == s.tid
    if _sedes.ambito(s) is not None:  # las de los tickets de sus sedes (o las que hace él)
        base = base & (Asistencia.ticket_id.in_(select(Ticket.id).where(Ticket.tenant_id == s.tid,
                                                                         _sedes.ambito_columna(s, Ticket.sede_id)))
                       | (Asistencia.ejecutor_id == s.uid))
    rol = s.rol
    if rol in ROLES_GESTION:
        return base
    if rol == "externo_responsable" and s.usuario.externa_id:
        return base & (Asistencia.externa_id == s.usuario.externa_id)
    if rol in ("externo_tecnico", "tecnico", "supervisor"):
        cond = Asistencia.ejecutor_id == s.uid
        if rol == "supervisor":
            grupos = grupos_supervisados(s)
            if grupos:
                cond = cond | Asistencia.ticket_id.in_(select(Ticket.id).where(Ticket.tenant_id == s.tid, Ticket.grupo_id.in_(grupos)))
        return base & cond
    return false()


def puede_ver_ticket(s: "Sesion", ticket: Ticket) -> bool:
    if ticket.tenant_id != s.tid:
        return False
    return s.db.execute(select(Ticket.id).where(filtro_tickets(s), Ticket.id == ticket.id)).first() is not None


def puede_ver_asistencia(s: "Sesion", a: Asistencia) -> bool:
    if a.tenant_id != s.tid:
        return False
    return s.db.execute(select(Asistencia.id).where(filtro_asistencias(s), Asistencia.id == a.id)).first() is not None


def puede_asignar(s: "Sesion", ticket: Ticket) -> bool:
    if s.rol in ROLES_GESTION:
        return True
    return s.rol == "supervisor" and ticket.grupo_id in grupos_supervisados(s)


# A quién puede asignar cada rol (además de a sí mismo): orden jerárquico decidido por el usuario (18/10/2026).
ASIGNA_A = {"admin": ("admin", "coordinador", "supervisor", "tecnico"), "coordinador": ("supervisor", "tecnico"), "supervisor": ("tecnico",)}


def puede_asignar_a(s: "Sesion", usuario) -> bool:
    """El administrador a cualquiera; el coordinador a supervisores y técnicos; el supervisor solo a técnicos; todos a sí
    mismos. ``usuario`` None = dejar sin asignar (solo quien reparte)."""
    if usuario is None:
        return s.rol in ASIGNA_A
    if usuario.id == s.uid:
        return s.rol in ROLES_STAFF
    return usuario.activo and usuario.tenant_id == s.tid and usuario.rol in ASIGNA_A.get(s.rol, ())


def puede_editar_ticket(s: "Sesion", ticket: Ticket) -> bool:
    """Cambiar estado, prioridad, notas internas, tiempo: personal que lo ve."""
    return s.staff and puede_ver_ticket(s, ticket)


# ---- Gestión IT -------------------------------------------------------------------------------------------------

def _asistencias_visibles(s: "Sesion"):
    return select(Asistencia.id).where(filtro_asistencias(s))


def filtro_pedidos(s: "Sesion"):
    base = (Pedido.tenant_id == s.tid) & _sedes.ambito_departamento(s, Pedido.empresa_id)
    rol = s.rol
    if rol in ROLES_GESTION or rol == ROL_ADMINISTRACION:
        return base
    de_asistencias = select(AsistenciaPedido.pedido_id).where(AsistenciaPedido.asistencia_id.in_(_asistencias_visibles(s)))
    if rol in ("supervisor", "tecnico"):
        return base & or_(Pedido.solicitado_por_id == s.uid, Pedido.ticket_id.in_(select(Ticket.id).where(filtro_tickets(s))),
                          Pedido.id.in_(de_asistencias))
    if rol in ROLES_EXTERNOS:
        return base & Pedido.id.in_(de_asistencias)
    if rol == ROL_CLIENTE and s.contacto is not None:
        if not puede_pedir(s):
            return false()
        if s.contacto.ve_tickets_empresa and s.contacto.empresa_id:
            return base & (Pedido.empresa_id == s.contacto.empresa_id)
        return base & (Pedido.contacto_id == s.contacto.id)
    return false()


def filtro_equipos(s: "Sesion"):
    base = (Equipo.tenant_id == s.tid) & _sedes.ambito_columna(s, Equipo.sede_id)
    rol = s.rol
    if rol in ROLES_GESTION:
        return base
    de_asistencias = select(AsistenciaEquipo.equipo_id).where(AsistenciaEquipo.asistencia_id.in_(_asistencias_visibles(s)))
    if rol in ("supervisor", "tecnico") and getattr(s.tenant, "tipo", "") == "it_interno":
        # IT interno (0.25.0): el técnico ve todo el inventario de su empresa (o de sus sedes): escanea la etiqueta de
        # cualquier equipo, entrega equipos y hace firmar las actas. Lo cambian administrador y coordinación.
        return base
    if rol in ("supervisor", "tecnico"):
        de_tickets = select(TicketEquipo.equipo_id).where(TicketEquipo.ticket_id.in_(select(Ticket.id).where(filtro_tickets(s))))
        de_pedidos = select(Pedido.id).where(filtro_pedidos(s))
        # Y los equipos con una configuración en curso a su cargo (se la asigna coordinación).
        de_config = select(ConfiguracionEquipo.equipo_id).where(ConfiguracionEquipo.tenant_id == s.tid, ConfiguracionEquipo.tecnico_id == s.uid,
                                                                ConfiguracionEquipo.estado == "en_curso")
        return base & or_(Equipo.id.in_(de_tickets), Equipo.id.in_(de_asistencias), Equipo.pedido_id.in_(de_pedidos), Equipo.id.in_(de_config))
    if rol in ROLES_EXTERNOS:
        return base & Equipo.id.in_(de_asistencias)
    if rol == ROL_IT_INTERINO:
        return base & (Equipo.empresa_id == s.usuario.empresa_id) if s.usuario.empresa_id else false()
    if rol == ROL_CLIENTE and s.contacto is not None:
        if not puede_pedir(s):
            return false()
        if s.contacto.ve_tickets_empresa and s.contacto.empresa_id:
            return base & (Equipo.empresa_id == s.contacto.empresa_id)
        return base & (Equipo.contacto_id == s.contacto.id)
    return false()


def puede_ver_pedido(s: "Sesion", p: Pedido) -> bool:
    if p.tenant_id != s.tid:
        return False
    return s.db.execute(select(Pedido.id).where(filtro_pedidos(s), Pedido.id == p.id)).first() is not None


def puede_ver_equipo(s: "Sesion", e: Equipo) -> bool:
    if e.tenant_id != s.tid:
        return False
    return s.db.execute(select(Equipo.id).where(filtro_equipos(s), Equipo.id == e.id)).first() is not None
