"""Sedes en toda la estructura de IT interno (0.23.0, decisión del usuario del 20/10/2026).

Dos cosas distintas, a propósito:

- ÁMBITO (permiso): las sedes de una persona del equipo (tabla usuarios_sedes). Sin ninguna, o siendo administrador,
  todas. Con sedes, solo ve lo de esas sedes, más lo que aún no tiene sede (para que nada se quede sin nadie que lo vea) y
  lo que se le ha asignado a él. Lo aplica permisos.py en cada consulta, también en la API del móvil.
- VISTA (comodidad): la sede elegida en la cabecera («Todas» o una de su ámbito), guardada en sus preferencias. Solo
  filtra los LISTADOS de la web (tickets, inventario, pedidos, asistencias, inicio, estadísticas…); abrir un ticket o un
  equipo de otra sede por un enlace sigue funcionando si el ámbito lo permite. La API del móvil no la usa.

Todo esto solo existe en IT interno con sedes activadas (vocabulario.sedes_activas); en cualquier otro caso, ámbito y
vista son «todas» y las condiciones no filtran nada.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import select, true

from app.modelos import Empresa, Sede, UsuarioSede
from app.vocabulario import sedes_activas

if TYPE_CHECKING:
    from app.contexto import Sesion

PREFERENCIA = "sede_vista"
# Roles a los que se les pueden poner sedes (el administrador ve siempre todas).
ROLES_CON_SEDE = ("coordinador", "supervisor", "tecnico", "administracion")


def de_usuario(db, tenant_id, usuario_id) -> list[uuid.UUID]:
    return list(db.execute(select(UsuarioSede.sede_id).where(UsuarioSede.tenant_id == tenant_id,
                                                            UsuarioSede.usuario_id == usuario_id)).scalars())


def ambito(s: "Sesion") -> list[uuid.UUID] | None:
    """Sedes que puede ver la persona; None = todas."""
    if not sedes_activas(s.tenant) or s.rol not in ROLES_CON_SEDE:
        return None
    if "sedes_ambito" not in s.extra:
        s.extra["sedes_ambito"] = de_usuario(s.db, s.tid, s.uid) or None
    return s.extra["sedes_ambito"]


def disponibles(s: "Sesion") -> list[Sede]:
    """Sedes activas que la persona puede elegir en la cabecera (las de su ámbito)."""
    if not sedes_activas(s.tenant):
        return []
    cond = [Sede.tenant_id == s.tid, Sede.activa.is_(True)]
    amb = ambito(s)
    if amb is not None:
        cond.append(Sede.id.in_(amb))
    return list(s.db.execute(select(Sede).where(*cond).order_by(Sede.nombre)).scalars())


def vista(s: "Sesion") -> uuid.UUID | None:
    """La sede elegida en la cabecera si sigue siendo válida (activa y dentro de su ámbito); None = todas."""
    if not s.extra.get("web") or not sedes_activas(s.tenant):
        return None
    if "sede_vista" not in s.extra:
        elegida = None
        try:
            elegida = uuid.UUID(str((s.usuario.preferencias or {}).get(PREFERENCIA) or ""))
        except ValueError:
            pass
        if elegida is not None and elegida not in {x.id for x in disponibles(s)}:
            elegida = None
        s.extra["sede_vista"] = elegida
    return s.extra["sede_vista"]


def elegir(s: "Sesion", sede_id: uuid.UUID | None) -> bool:
    """Guarda la sede de la cabecera (None = todas). False si no es una de las suyas."""
    if sede_id is not None and sede_id not in {x.id for x in disponibles(s)}:
        return False
    s.usuario.preferencias = {**(s.usuario.preferencias or {}), PREFERENCIA: str(sede_id) if sede_id else ""}
    s.extra["sede_vista"] = sede_id
    return True


def _deps(s: "Sesion", sedes: list[uuid.UUID]):
    return select(Empresa.id).where(Empresa.tenant_id == s.tid, Empresa.sede_id.in_(sedes))


# ---- Condiciones de ÁMBITO (permisos.py) ---------------------------------------------------------------------------

def ambito_columna(s: "Sesion", columna, asignado=None):
    """Para tablas con sede propia (tickets, equipos): de sus sedes o sin sede (o asignado a él)."""
    amb = ambito(s)
    if amb is None:
        return true()
    cond = columna.in_(amb) | columna.is_(None)
    return cond | (asignado == s.uid) if asignado is not None else cond


def ambito_departamento(s: "Sesion", columna_empresa):
    """Para lo que cuelga de un departamento (pedidos, proyectos): de un departamento de sus sedes o sin sede."""
    amb = ambito(s)
    if amb is None:
        return true()
    sin_sede = select(Empresa.id).where(Empresa.tenant_id == s.tid, Empresa.sede_id.is_(None))
    return columna_empresa.in_(_deps(s, amb)) | columna_empresa.in_(sin_sede) | columna_empresa.is_(None)


# ---- Condiciones de VISTA (listados de la web) ---------------------------------------------------------------------

def vista_columna(s: "Sesion", columna):
    v = vista(s)
    return true() if v is None else columna == v


def vista_departamento(s: "Sesion", columna_empresa):
    v = vista(s)
    return true() if v is None else columna_empresa.in_(_deps(s, [v]))


def nombre_vista(s: "Sesion") -> str:
    v = vista(s)
    if v is None:
        return ""
    sede = s.db.get(Sede, v)
    return sede.nombre if sede else ""


def atienden(db, tenant_id, sede_id) -> set[uuid.UUID]:
    """Personas del equipo que atienden esa sede: las que la tienen asignada y las que no tienen ninguna (todas)."""
    con_sedes = set(db.execute(select(UsuarioSede.usuario_id).where(UsuarioSede.tenant_id == tenant_id)).scalars())
    de_esta = set(db.execute(select(UsuarioSede.usuario_id).where(UsuarioSede.tenant_id == tenant_id,
                                                                 UsuarioSede.sede_id == sede_id)).scalars())
    from app.modelos import Usuario
    todos = set(db.execute(select(Usuario.id).where(Usuario.tenant_id == tenant_id)).scalars())
    return de_esta | (todos - con_sedes)


def de_personas(db, tenant_id) -> dict[uuid.UUID, list[uuid.UUID]]:
    """{usuario: [sedes]} de quien tiene sedes asignadas (el resto, todas)."""
    r: dict = {}
    for uid, sid in db.execute(select(UsuarioSede.usuario_id, UsuarioSede.sede_id).where(UsuarioSede.tenant_id == tenant_id)):
        r.setdefault(uid, []).append(sid)
    return r


def vista_asistencia(s: "Sesion"):
    """Asistencias de los tickets de la sede elegida en la cabecera."""
    v = vista(s)
    if v is None:
        return true()
    from app.modelos import Asistencia, Ticket
    return Asistencia.ticket_id.in_(select(Ticket.id).where(Ticket.tenant_id == s.tid, Ticket.sede_id == v))


# ---- Árbol del inventario de IT interno: Sede → Departamento → Empleado -----------------------------------------------

SIN = "sin"


def nodo_inventario(valor: str) -> dict:
    """«s:<sede>», «d:<sede>:<dep>» o «p:<sede>:<dep>:<empleado>» (cada parte, un id o «sin»). {} si no es válido."""
    partes = (valor or "").split(":")
    claves = {"s": ("sede",), "d": ("sede", "dep"), "p": ("sede", "dep", "persona")}.get(partes[0])
    if not claves or len(partes) != len(claves) + 1:
        return {}
    r = {"nivel": partes[0], "valor": valor}
    for clave, texto in zip(claves, partes[1:]):
        if texto == SIN:
            r[clave] = None
        else:
            try:
                r[clave] = uuid.UUID(texto)
            except ValueError:
                return {}
    return r


def condicion_nodo(nodo: dict, con_sedes: bool) -> list:
    from app.modelos import Equipo
    cond = []
    if not nodo:
        return cond
    if con_sedes:
        cond.append(Equipo.sede_id == nodo["sede"] if nodo["sede"] else Equipo.sede_id.is_(None))
    if nodo.get("dep"):
        cond.append(Equipo.empresa_id == nodo["dep"])
    if "persona" in nodo:
        cond.append(Equipo.contacto_id == nodo["persona"] if nodo["persona"] else Equipo.contacto_id.is_(None))
    return cond


def arbol_inventario(s: "Sesion", cond_base: list, con_sedes: bool) -> list[dict]:
    """[{id, nombre, total, deps: [{id, nombre, total, personas: [{id, nombre, total}]}]}] con lo que la persona ve (y la
    sede de la cabecera). Sin sedes activadas, un único grupo raíz (id «sin») con los departamentos."""
    from sqlalchemy import func
    from app.modelos import Contacto, Equipo
    filas = s.db.execute(select(Equipo.sede_id, Equipo.empresa_id, Equipo.contacto_id, func.count())
                         .where(*cond_base).group_by(Equipo.sede_id, Equipo.empresa_id, Equipo.contacto_id)).all()
    if not filas:
        return []
    deps = {e.id: e.nombre for e in s.db.execute(select(Empresa).where(Empresa.id.in_({f[1] for f in filas}))).scalars()}
    personas = {c.id: ("Empleado suprimido" if c.bloqueado_en else c.nombre) for c in s.db.execute(
        select(Contacto).where(Contacto.id.in_({f[2] for f in filas if f[2]}))).scalars()}
    nombres_sede = {x.id: x.nombre for x in s.db.execute(select(Sede).where(Sede.tenant_id == s.tid)).scalars()} if con_sedes else {}
    arbol: dict = {}
    for sede_id, dep_id, persona_id, n in filas:
        clave_sede = sede_id if con_sedes else None
        rama = arbol.setdefault(clave_sede, {"id": str(clave_sede) if clave_sede else SIN,
                                             "nombre": nombres_sede.get(clave_sede, "Sin sede"), "total": 0, "deps": {}})
        rama["total"] += n
        d = rama["deps"].setdefault(dep_id, {"id": str(dep_id), "nombre": deps.get(dep_id, "—"), "total": 0, "personas": {}})
        d["total"] += n
        nombre_p = personas.get(persona_id, "Sin persona asignada") if persona_id else "Sin persona asignada"
        p = d["personas"].setdefault(persona_id, {"id": str(persona_id) if persona_id else SIN, "nombre": nombre_p, "total": 0})
        p["total"] += n
    salida = []
    for rama in sorted(arbol.values(), key=lambda r: (r["id"] == SIN, r["nombre"].lower())):
        rama["deps"] = sorted(rama["deps"].values(), key=lambda d: d["nombre"].lower())
        for d in rama["deps"]:
            d["personas"] = sorted(d["personas"].values(), key=lambda p: (p["id"] == SIN, p["nombre"].lower()))
        salida.append(rama)
    return salida


def titulo_nodo(arbol: list, nodo: dict) -> str:
    """«Hotel Norte › Recepción › Ana Pérez» del nodo elegido en el árbol."""
    if not nodo:
        return ""
    partes = nodo["valor"].split(":")[1:]
    for rama in arbol:
        if rama["id"] != partes[0]:
            continue
        nombres = [rama["nombre"]] if rama["id"] != SIN or len(arbol) > 1 else []
        for d in (rama["deps"] if len(partes) > 1 else []):
            if d["id"] == partes[1]:
                nombres.append(d["nombre"])
                for p in (d["personas"] if len(partes) > 2 else []):
                    if p["id"] == partes[2]:
                        nombres.append(p["nombre"])
        return " › ".join(nombres)
    return ""



def ambito_empresa(s: "Sesion"):
    """Departamentos que ve la persona: los de sus sedes y los que no tienen sede."""
    amb = ambito(s)
    return true() if amb is None else (Empresa.sede_id.in_(amb) | Empresa.sede_id.is_(None))


def vista_empresa(s: "Sesion"):
    v = vista(s)
    return true() if v is None else Empresa.sede_id == v


def resumen(s: "Sesion") -> dict:
    """Por sede: personas asignadas, equipos (sin retirados) y tickets abiertos. Para la tabla de Sedes."""
    from sqlalchemy import func
    from app.modelos import Equipo, Ticket
    from app.servicios.tickets import ABIERTOS
    personas: dict = {}
    for sid, n in s.db.execute(select(UsuarioSede.sede_id, func.count()).where(UsuarioSede.tenant_id == s.tid).group_by(UsuarioSede.sede_id)):
        personas[sid] = n
    equipos = dict(s.db.execute(select(Equipo.sede_id, func.count()).where(Equipo.tenant_id == s.tid, Equipo.estado != "retirado",
                                                                          Equipo.sede_id.is_not(None)).group_by(Equipo.sede_id)).all())
    abiertos = dict(s.db.execute(select(Ticket.sede_id, func.count()).where(Ticket.tenant_id == s.tid, Ticket.estado.in_(ABIERTOS),
                                                                           Ticket.sede_id.is_not(None)).group_by(Ticket.sede_id)).all())
    return {"personas": personas, "equipos": equipos, "abiertos": abiertos}


def mover_departamento(db, dep: Empresa, sede_antes) -> tuple[int, int]:
    """Un departamento cambia de sede: sus tickets ABIERTOS y sus equipos que seguían en la sede de antes pasan a la nueva.
    Lo cerrado se queda donde ocurrió (estadísticas e informes de cada sede). Devuelve (tickets, equipos) movidos."""
    from sqlalchemy import update
    from app.modelos import Equipo, Ticket
    from app.servicios.tickets import ABIERTOS

    def misma(col):
        return col.is_(None) if sede_antes is None else col == sede_antes
    t = db.execute(update(Ticket).where(Ticket.tenant_id == dep.tenant_id, Ticket.empresa_id == dep.id, Ticket.estado.in_(ABIERTOS),
                                        misma(Ticket.sede_id)).values(sede_id=dep.sede_id)).rowcount
    e = db.execute(update(Equipo).where(Equipo.tenant_id == dep.tenant_id, Equipo.empresa_id == dep.id,
                                        misma(Equipo.sede_id)).values(sede_id=dep.sede_id)).rowcount
    return t, e



def fuera_por_sede(db, tenant_id, personas) -> dict:
    """{sede: [personas que NO la atienden]} para ordenar los menús de asignar de una lista (los de otra sede, al final)."""
    sedes_de = de_personas(db, tenant_id)
    todas = {x.id for x in db.execute(select(Sede).where(Sede.tenant_id == tenant_id)).scalars()}
    return {sid: [p.id for p in personas if p.rol != "admin" and p.id in sedes_de and sid not in sedes_de[p.id]] for sid in todas}


def nombres(db, tenant_id) -> dict:
    return {x.id: x.nombre for x in db.execute(select(Sede).where(Sede.tenant_id == tenant_id)).scalars()}
