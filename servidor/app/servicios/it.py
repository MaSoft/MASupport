"""Gestión IT: inventario de equipos de los clientes, pedidos, configuración por plantillas y cambios de equipo.

Pedidos (no hay almacén propio: todo se pide para un cliente concreto):
  soporte lo solicita → administración registra el presupuesto → el cliente acepta (o rechaza) → administración lo pide
  al proveedor → soporte recibe el material (los equipos entran en el inventario del cliente) → preparación → entrega.
Presupuesto y compra se hacen en los programas de administración: aquí solo números, fechas y estados, NUNCA importes.

Una asistencia con pedidos pendientes no se puede empezar («Esperando presupuesto» / «Esperando material»).
Con el parte firmado, los equipos «entregados» pasan a en uso y los «retirados» a retirado; la lista de equipos tal como
estaba al firmar forma parte de la huella del parte.

Seguridad: ni contraseñas ni claves de recuperación en notas, pasos o descripciones (se rechazan los textos que lo
parecen). Borrado seguro del equipo que sale con justificante (RGPD art. 32).
"""

from __future__ import annotations

import io
import re
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modelos import (
    DESTINOS_EQUIPO, ESTADOS_EQUIPO, ESTADOS_PEDIDO, METODOS_BORRADO, MOTIVOS_PEDIDO, PAPELES_EQUIPO, TIPOS_EQUIPO,
    Asistencia, AsistenciaEquipo, AsistenciaPedido, CambioEquipo, ConfiguracionEquipo, Contacto, ContadorPedido,
    Empresa, Equipo, EquipoEvento, LineaPedido, Pedido, PlantillaConfig, Tenant, Ticket, TicketEquipo, Usuario,
)
from app.servicios import avisos
from app.vocabulario import es_it
from app.servicios.tickets import mensaje_sistema, siguiente_numero

PENDIENTES = ("solicitado", "presupuestado", "aceptado", "pedido", "parcial")
SIN_PRESUPUESTO = ("solicitado", "presupuestado")
# Lo que ve el cliente en el portal.
NOMBRES_PORTAL = {"solicitado": "En estudio", "presupuestado": "Pendiente de su aprobación", "aceptado": "Aprobado",
                  "rechazado": "No aprobado", "pedido": "Pedido", "parcial": "Recibido en parte", "recibido": "Recibido",
                  "cancelado": "Cancelado"}
MAX_LINEAS = 30

# «contraseña: Abc12345», «PIN = 1234», «BitLocker: 1234-…». «Clave: en el gestor del cliente» sí se admite.
_SECRETO = re.compile(r"(contrase[ñn]a|password|passwd|pwd|clave|pin|bitlocker)\s*[:=]\s*(?=\S*[\d!@#$%^&*_\-.])\S{4,}",
                      re.IGNORECASE)


class ErrorIT(ValueError):
    """Operación no permitida con un mensaje para la persona."""


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def sin_secretos(texto: str) -> str:
    if _SECRETO.search(texto or ""):
        raise ErrorIT("No escribas contraseñas ni claves aquí: indica solo dónde están guardadas")
    return texto


def nombre_equipo(e: Equipo) -> str:
    base = " ".join(x for x in (TIPOS_EQUIPO.get(e.tipo, e.tipo), e.marca, e.modelo) if x).strip()
    return base + (f" · S/N {e.numero_serie}" if e.numero_serie else "")


def evento(db: Session, e: Equipo, tipo: str, texto: str, usuario: Usuario | None = None, ticket_id=None,
           asistencia_id=None) -> None:
    db.add(EquipoEvento(tenant_id=e.tenant_id, equipo_id=e.id, tipo=tipo, texto=texto[:500],
                        usuario_id=usuario.id if usuario else None, usuario_nombre=usuario.nombre if usuario else "MASupport",
                        ticket_id=ticket_id, asistencia_id=asistencia_id))
    e.actualizado = ahora()


def serie_repetida(db: Session, tenant_id, empresa_id, serie: str, excepto=None) -> Equipo | None:
    serie = (serie or "").strip()
    if not serie:
        return None
    cond = [Equipo.tenant_id == tenant_id, Equipo.empresa_id == empresa_id, func.lower(Equipo.numero_serie) == serie.lower(),
            Equipo.estado != "retirado"]
    if excepto is not None:
        cond.append(Equipo.id != excepto)
    # Sin autoflush: el equipo que se está dando de alta no debe encontrarse a sí mismo.
    with db.no_autoflush:
        return db.execute(select(Equipo).where(*cond)).scalars().first()


# ---- Inventario -----------------------------------------------------------------------------------------------

CAMPOS_EQUIPO = ("tipo", "marca", "modelo", "numero_serie", "etiqueta", "nombre", "ubicacion", "proveedor", "notas")
LARGOS = {"tipo": 12, "marca": 60, "modelo": 120, "numero_serie": 80, "etiqueta": 40, "nombre": 80, "ubicacion": 160,
          "proveedor": 160, "notas": 4000}


def _fecha(texto: str | None) -> date | None:
    try:
        return date.fromisoformat(str(texto).strip()) if texto else None
    except ValueError:
        return None


def aplicar_datos(db: Session, e: Equipo, datos: dict, contacto: Contacto | None, actor: Usuario) -> list[str]:
    """Copia los datos del formulario al equipo y devuelve qué ha cambiado (para el historial)."""
    cambios = []
    for campo in CAMPOS_EQUIPO:
        if campo not in datos:
            continue
        valor = str(datos.get(campo) or "").strip()[:LARGOS[campo]]
        if campo == "tipo" and valor not in TIPOS_EQUIPO:
            valor = "otro"
        if campo == "notas":
            sin_secretos(valor)
        if getattr(e, campo) != valor:
            cambios.append(campo)
            setattr(e, campo, valor)
    for campo in ("fecha_compra", "garantia_hasta"):
        if campo in datos:
            valor = _fecha(datos.get(campo))
            if getattr(e, campo) != valor:
                cambios.append(campo)
                setattr(e, campo, valor)
    if e.numero_serie and serie_repetida(db, e.tenant_id, e.empresa_id, e.numero_serie, excepto=e.id):
        raise ErrorIT(f"El número de serie {e.numero_serie} ya está en el inventario de este cliente")
    nuevo_contacto = contacto.id if contacto else None
    if "contacto_id" in datos and e.contacto_id != nuevo_contacto:
        e.contacto_id = nuevo_contacto
        cambios.append("persona")
    return cambios


def crear_equipo(db: Session, empresa: Empresa, datos: dict, contacto: Contacto | None, actor: Usuario,
                 estado: str = "en_uso") -> Equipo:
    e = Equipo(id=uuid.uuid4(), tenant_id=empresa.tenant_id, empresa_id=empresa.id, estado=estado if estado in ESTADOS_EQUIPO else "en_uso")
    aplicar_datos(db, e, datos | {"contacto_id": contacto.id if contacto else ""}, contacto, actor)
    db.add(e)
    db.flush()
    evento(db, e, "alta", "Alta en el inventario", actor)
    return e


def cambiar_estado_equipo(db: Session, e: Equipo, estado: str, actor: Usuario, motivo: str = "") -> None:
    if estado not in ESTADOS_EQUIPO:
        raise ErrorIT("Estado no válido")
    if e.estado == estado:
        return
    evento(db, e, "estado", f"{ESTADOS_EQUIPO[e.estado]} → {ESTADOS_EQUIPO[estado]}" + (f": {motivo}" if motivo else ""), actor)
    e.estado = estado


# ---- Pedidos --------------------------------------------------------------------------------------------------

def usuarios_administracion(db: Session, tenant_id) -> list[Usuario]:
    lista = list(db.execute(select(Usuario).where(Usuario.tenant_id == tenant_id, Usuario.activo.is_(True),
                                                  Usuario.rol == "administracion")).scalars())
    if not lista:
        lista = list(db.execute(select(Usuario).where(Usuario.tenant_id == tenant_id, Usuario.activo.is_(True),
                                                      Usuario.rol == "admin")).scalars())
    return lista


def lineas_de(db: Session, p: Pedido) -> list[LineaPedido]:
    return list(db.execute(select(LineaPedido).where(LineaPedido.pedido_id == p.id).order_by(LineaPedido.orden)).scalars())


def leer_lineas(filas: list[tuple[str, str, str]]) -> list[tuple[int, str, str]]:
    """[(cantidad, descripción, tipo de equipo)] del formulario → lista limpia (sin filas vacías)."""
    salida = []
    for cant, desc, tipo in filas[:MAX_LINEAS]:
        desc = (desc or "").strip()[:300]
        if not desc:
            continue
        try:
            n = int(str(cant or "1").strip() or "1")
        except ValueError:
            n = 1
        salida.append((max(1, min(n, 999)), sin_secretos(desc), tipo if tipo in TIPOS_EQUIPO else ""))
    return salida


def _avisar(db: Session, tenant: Tenant, p: Pedido, titulo: str, texto: str = "", actor: Usuario | None = None,
            a_administracion: bool = False, urgente: bool = False, tambien_administracion: bool = False) -> None:
    """Avisa a coordinación y a quien lo pidió o, con ``a_administracion``, solo a administración. Con
    ``tambien_administracion`` a los dos (0.25.2: la decisión del cliente en el portal tiene que llegar a quien pide al
    proveedor). Una sola llamada: nadie recibe el mismo aviso dos veces (un administrador puede estar en las dos listas)."""
    coordinacion = avisos.coordinadores(db, tenant.id) + ([db.get(Usuario, p.solicitado_por_id)] if p.solicitado_por_id else [])
    if a_administracion:
        destinatarios = usuarios_administracion(db, tenant.id)
    elif tambien_administracion:
        destinatarios = coordinacion + usuarios_administracion(db, tenant.id)
    else:
        destinatarios = coordinacion
    avisos.notificar_varios(db, tenant, destinatarios, titulo, texto, f"/pedidos/{p.numero}", urgente=urgente,
                            excepto=actor.id if actor else None)


def _en_ticket(db: Session, p: Pedido, texto: str) -> None:
    if p.ticket_id:
        t = db.get(Ticket, p.ticket_id)
        if t is not None:
            mensaje_sistema(db, t, texto)


def crear_pedido(db: Session, tenant: Tenant, actor: Usuario, empresa: Empresa, *, contacto: Contacto | None,
                 ticket: Ticket | None, motivo: str, descripcion: str, lineas: list[tuple[int, str, str]],
                 asistencia: Asistencia | None = None) -> Pedido:
    if not lineas:
        raise ErrorIT("Añade al menos una línea con lo que hace falta")
    p = Pedido(tenant_id=tenant.id, numero=siguiente_numero(db, tenant.id, ContadorPedido), empresa_id=empresa.id,
               contacto_id=contacto.id if contacto else None, ticket_id=ticket.id if ticket else None,
               motivo=motivo if motivo in MOTIVOS_PEDIDO else "material", descripcion=sin_secretos(descripcion.strip()[:4000]),
               solicitado_por_id=actor.id)
    db.add(p)
    db.flush()
    for i, (n, desc, tipo) in enumerate(lineas):
        db.add(LineaPedido(tenant_id=tenant.id, pedido_id=p.id, orden=i, descripcion=desc, cantidad=n, tipo_equipo=tipo))
    if asistencia is not None:
        db.add(AsistenciaPedido(tenant_id=tenant.id, asistencia_id=asistencia.id, pedido_id=p.id))
    _en_ticket(db, p, f"Pedido {p.numero} solicitado a administración ({actor.nombre})")
    _avisar(db, tenant, p, f"Pedido {p.numero} para presupuestar", empresa.nombre, actor, a_administracion=True)
    return p


def _exigir(p: Pedido, *estados: str) -> None:
    if p.estado not in estados:
        raise ErrorIT(f"El pedido está «{ESTADOS_PEDIDO.get(p.estado, p.estado)}»: no se puede hacer eso ahora")


def presupuestar(db: Session, tenant: Tenant, p: Pedido, numero: str, actor: Usuario) -> None:
    _exigir(p, "solicitado", "presupuestado")
    numero = numero.strip()[:60]
    if not numero:
        raise ErrorIT("Indica el número de presupuesto")
    p.numero_presupuesto, p.presupuestado_en, p.estado, p.actualizado = numero, ahora(), "presupuestado", ahora()
    a_quien, de_quien = ("al departamento", "del departamento") if es_it(tenant) else ("al cliente", "del cliente")
    _en_ticket(db, p, f"Pedido {p.numero}: presupuesto {numero} enviado {a_quien}")
    _avisar(db, tenant, p, f"Pedido {p.numero}: presupuesto enviado", f"Presupuesto {numero}, pendiente {de_quien}", actor)


def aceptar(db: Session, tenant: Tenant, p: Pedido, por: str, cuando: datetime | None, actor: Usuario,
            numero_presupuesto: str = "") -> None:
    _exigir(p, "solicitado", "presupuestado")
    por = por.strip()[:160]
    if not por:
        raise ErrorIT("Indica quién lo aprobó en el departamento" if es_it(tenant) else "Indica quién lo aceptó en el cliente")
    if numero_presupuesto.strip() and not p.numero_presupuesto:
        p.numero_presupuesto = numero_presupuesto.strip()[:60]
    p.estado, p.aceptado_por, p.aceptado_en, p.actualizado = "aceptado", por, cuando or ahora(), ahora()
    hecho = "aprobado por el departamento" if es_it(tenant) else "aceptado por el cliente"
    _en_ticket(db, p, f"Pedido {p.numero} {hecho} ({por})")
    _avisar(db, tenant, p, f"Pedido {p.numero} {hecho}", por, actor, tambien_administracion=True)


def rechazar(db: Session, tenant: Tenant, p: Pedido, motivo: str, actor: Usuario) -> None:
    _exigir(p, "solicitado", "presupuestado")
    motivo = motivo.strip()[:500]
    if not motivo:
        raise ErrorIT("Indica el motivo")
    p.estado, p.motivo_rechazo, p.actualizado = "rechazado", motivo, ahora()
    _en_ticket(db, p, f"Pedido {p.numero} rechazado por el cliente: {motivo}")
    _avisar(db, tenant, p, f"Pedido {p.numero} rechazado por el cliente", motivo, actor, urgente=True, tambien_administracion=True)
    _avisar_asistencias(db, tenant, p, f"El cliente ha rechazado el pedido {p.numero}", motivo)


def pedir(db: Session, tenant: Tenant, p: Pedido, proveedor: str, numero: str, entrega: date | None, actor: Usuario) -> None:
    _exigir(p, "aceptado", "pedido")
    proveedor = proveedor.strip()[:160]
    if not proveedor:
        raise ErrorIT("Indica el proveedor")
    p.proveedor, p.numero_pedido_proveedor, p.entrega_prevista = proveedor, numero.strip()[:60], entrega
    if p.estado == "aceptado":
        p.pedido_en = ahora()
    p.estado, p.actualizado = "pedido", ahora()
    cuando = f", entrega prevista {entrega.strftime('%d/%m/%Y')}" if entrega else ""
    _en_ticket(db, p, f"Pedido {p.numero} pedido a {proveedor}{cuando}")
    _avisar(db, tenant, p, f"Pedido {p.numero} pedido al proveedor", f"{proveedor}{cuando}", actor)


def cancelar(db: Session, tenant: Tenant, p: Pedido, motivo: str, actor: Usuario) -> None:
    _exigir(p, "solicitado", "presupuestado", "aceptado", "pedido")
    motivo = motivo.strip()[:500]
    if not motivo:
        raise ErrorIT("Indica el motivo")
    p.estado, p.motivo_cancelacion, p.actualizado = "cancelado", motivo, ahora()
    _en_ticket(db, p, f"Pedido {p.numero} cancelado: {motivo}")
    _avisar(db, tenant, p, f"Pedido {p.numero} cancelado", motivo, actor, tambien_administracion=True)
    _avisar_asistencias(db, tenant, p, f"Pedido {p.numero} cancelado", motivo)


def asistencias_de(db: Session, p: Pedido) -> list[Asistencia]:
    ids = select(AsistenciaPedido.asistencia_id).where(AsistenciaPedido.pedido_id == p.id)
    return list(db.execute(select(Asistencia).where(Asistencia.id.in_(ids)).order_by(Asistencia.numero)).scalars())


def _avisar_asistencias(db: Session, tenant: Tenant, p: Pedido, titulo: str, texto: str) -> None:
    for a in asistencias_de(db, p):
        if a.estado in ("propuesta", "aceptada", "devuelta") and a.ejecutor_id:
            avisos.notificar(db, tenant, db.get(Usuario, a.ejecutor_id), titulo, texto, f"/asistencias/{a.numero}")


def recibir(db: Session, tenant: Tenant, p: Pedido, recepcion: dict, actor: Usuario) -> list[Equipo]:
    """``recepcion`` = {id de línea: (unidades, [números de serie])}. Cada unidad de una línea con tipo de equipo entra
    en el inventario del cliente («Por preparar»)."""
    _exigir(p, "aceptado", "pedido", "parcial")
    lineas = {str(l.id): l for l in lineas_de(db, p)}
    nuevos: list[Equipo] = []
    total = 0
    series_vistas: set[str] = set()
    for lid, (unidades, series) in recepcion.items():
        linea = lineas.get(str(lid))
        if linea is None:
            continue
        series = [s.strip()[:80] for s in series if s and s.strip()]
        n = max(int(unidades or 0), len(series))
        if n <= 0:
            continue
        pendiente = linea.cantidad - linea.recibidas
        if n > pendiente:
            raise ErrorIT(f"«{linea.descripcion}»: faltan {pendiente} y se están recibiendo {n}")
        if not linea.tipo_equipo and series:
            series = []
        for s in series:
            clave = s.lower()
            if clave in series_vistas or serie_repetida(db, tenant.id, p.empresa_id, s):
                raise ErrorIT(f"El número de serie {s} ya está en el inventario de este cliente")
            series_vistas.add(clave)
        if linea.tipo_equipo:
            for i in range(n):
                e = Equipo(tenant_id=tenant.id, empresa_id=p.empresa_id, tipo=linea.tipo_equipo, modelo=linea.descripcion[:120],
                           numero_serie=series[i] if i < len(series) else "", contacto_id=p.contacto_id, estado="por_preparar",
                           proveedor=p.proveedor, fecha_compra=date.today(), pedido_id=p.id)
                db.add(e)
                db.flush()
                evento(db, e, "alta", f"Recibido con el pedido {p.numero}", actor, ticket_id=p.ticket_id)
                nuevos.append(e)
        linea.recibidas += n
        total += n
    if total == 0:
        raise ErrorIT("Indica cuántas unidades han llegado")
    completo = all(l.recibidas >= l.cantidad for l in lineas.values())
    p.estado, p.actualizado = ("recibido" if completo else "parcial"), ahora()
    if completo:
        p.recibido_en = ahora()
        _en_ticket(db, p, f"Pedido {p.numero}: material recibido")
        _avisar(db, tenant, p, f"Material del pedido {p.numero} recibido", "Ya se puede programar la asistencia", actor)
        _avisar_asistencias(db, tenant, p, f"Ya ha llegado el material del pedido {p.numero}", "Puedes hacer la asistencia")
    else:
        _en_ticket(db, p, f"Pedido {p.numero}: recibido en parte")
    return nuevos


def pendientes_de(db: Session, a: Asistencia) -> list[Pedido]:
    ids = select(AsistenciaPedido.pedido_id).where(AsistenciaPedido.asistencia_id == a.id)
    return list(db.execute(select(Pedido).where(Pedido.id.in_(ids), Pedido.estado.in_(PENDIENTES)).order_by(Pedido.numero)).scalars())


def espera(pedidos: list[Pedido]) -> str:
    if any(p.estado in SIN_PRESUPUESTO for p in pedidos):
        return "Esperando presupuesto"
    return "Esperando material" if pedidos else ""


def esperas(db: Session, asistencias: list[Asistencia]) -> dict:
    """{id de asistencia: «Esperando…»} para listas (una consulta)."""
    if not asistencias:
        return {}
    filas = db.execute(select(AsistenciaPedido.asistencia_id, Pedido.estado).join(Pedido, Pedido.id == AsistenciaPedido.pedido_id)
                       .where(AsistenciaPedido.asistencia_id.in_([a.id for a in asistencias]), Pedido.estado.in_(PENDIENTES))).all()
    salida: dict = {}
    for aid, estado in filas:
        if estado in SIN_PRESUPUESTO:
            salida[aid] = "Esperando presupuesto"
        else:
            salida.setdefault(aid, "Esperando material")
    return salida


def bloqueo_inicio(db: Session, a: Asistencia) -> str | None:
    pend = pendientes_de(db, a)
    if not pend:
        return None
    return "Falta material: " + ", ".join(f"pedido {p.numero} ({ESTADOS_PEDIDO[p.estado].lower()})" for p in pend)


def vincular_pedido(db: Session, a: Asistencia, p: Pedido) -> None:
    if a.estado not in ("propuesta", "aceptada", "devuelta"):
        raise ErrorIT("La asistencia ya ha empezado")
    ya = db.execute(select(AsistenciaPedido).where(AsistenciaPedido.asistencia_id == a.id, AsistenciaPedido.pedido_id == p.id)).scalar_one_or_none()
    if ya is None:
        db.add(AsistenciaPedido(tenant_id=a.tenant_id, asistencia_id=a.id, pedido_id=p.id))


def desvincular_pedido(db: Session, a: Asistencia, p: Pedido) -> None:
    ya = db.execute(select(AsistenciaPedido).where(AsistenciaPedido.asistencia_id == a.id, AsistenciaPedido.pedido_id == p.id)).scalar_one_or_none()
    if ya is not None:
        db.delete(ya)


# ---- Equipos en tickets y asistencias -------------------------------------------------------------------------

def empresa_de_ticket(db: Session, t: Ticket) -> Empresa | None:
    return db.get(Empresa, t.empresa_id) if t.empresa_id else None


def vincular_ticket(db: Session, t: Ticket, e: Equipo, actor: Usuario) -> None:
    if t.empresa_id != e.empresa_id:
        raise ErrorIT("El equipo es de otro cliente")
    ya = db.execute(select(TicketEquipo).where(TicketEquipo.ticket_id == t.id, TicketEquipo.equipo_id == e.id)).scalar_one_or_none()
    if ya is None:
        db.add(TicketEquipo(tenant_id=t.tenant_id, ticket_id=t.id, equipo_id=e.id))
        evento(db, e, "ticket", f"Ticket {t.codigo}: {t.asunto}", actor, ticket_id=t.id)


def equipos_de_asistencia(db: Session, a: Asistencia) -> list[tuple[AsistenciaEquipo, Equipo]]:
    return list(db.execute(select(AsistenciaEquipo, Equipo).join(Equipo, Equipo.id == AsistenciaEquipo.equipo_id)
                           .where(AsistenciaEquipo.asistencia_id == a.id).order_by(AsistenciaEquipo.papel, Equipo.tipo)).all())


def vincular_asistencia(db: Session, a: Asistencia, e: Equipo, papel: str, actor: Usuario) -> None:
    if a.estado not in ("propuesta", "aceptada", "en_curso", "devuelta"):
        raise ErrorIT("El parte ya está firmado: no se pueden cambiar los equipos")
    t = db.get(Ticket, a.ticket_id)
    if t is None or t.empresa_id != e.empresa_id:
        raise ErrorIT("El equipo es de otro cliente")
    if papel not in PAPELES_EQUIPO:
        papel = "afectado"
    ya = db.execute(select(AsistenciaEquipo).where(AsistenciaEquipo.asistencia_id == a.id, AsistenciaEquipo.equipo_id == e.id)).scalar_one_or_none()
    if ya is None:
        db.add(AsistenciaEquipo(tenant_id=a.tenant_id, asistencia_id=a.id, equipo_id=e.id, papel=papel))
        evento(db, e, "asistencia", f"Asistencia {a.numero}: {PAPELES_EQUIPO[papel].lower()}", actor, asistencia_id=a.id, ticket_id=a.ticket_id)
    elif ya.papel != papel:
        ya.papel = papel


def quitar_de_asistencia(db: Session, a: Asistencia, e: Equipo) -> None:
    if a.estado not in ("propuesta", "aceptada", "en_curso", "devuelta"):
        raise ErrorIT("El parte ya está firmado: no se pueden cambiar los equipos")
    ya = db.execute(select(AsistenciaEquipo).where(AsistenciaEquipo.asistencia_id == a.id, AsistenciaEquipo.equipo_id == e.id)).scalar_one_or_none()
    if ya is not None:
        db.delete(ya)


def texto_equipos_parte(db: Session, a: Asistencia) -> str:
    """Lo que entra en la huella del parte: papel y equipo (texto fijo en el momento de la firma)."""
    return "\n".join(f"{PAPELES_EQUIPO[ae.papel]}: {nombre_equipo(e)}" for ae, e in equipos_de_asistencia(db, a))


def al_firmar(db: Session, a: Asistencia, actor: Usuario) -> None:
    """Parte firmado: entregados → en uso, retirados → retirado; cambios de la asistencia → entregados."""
    for ae, e in equipos_de_asistencia(db, a):
        if ae.papel == "instalado" and e.estado != "en_uso":
            cambiar_estado_equipo(db, e, "en_uso", actor, f"entregado en la asistencia {a.numero}")
        elif ae.papel == "retirado" and e.estado != "retirado":
            cambiar_estado_equipo(db, e, "retirado", actor, f"retirado en la asistencia {a.numero}")
    for c in db.execute(select(CambioEquipo).where(CambioEquipo.asistencia_id == a.id, CambioEquipo.estado == "abierto",
                                                   CambioEquipo.entregado_en.is_(None))).scalars():
        marcar_entregado(db, c, actor, f"conforme en el parte de la asistencia {a.numero}")


# ---- Configuración --------------------------------------------------------------------------------------------

def plantillas_para(db: Session, e: Equipo) -> list[PlantillaConfig]:
    return list(db.execute(select(PlantillaConfig).where(
        PlantillaConfig.tenant_id == e.tenant_id, PlantillaConfig.activa.is_(True),
        (PlantillaConfig.tipo_equipo == "") | (PlantillaConfig.tipo_equipo == e.tipo),
        PlantillaConfig.empresa_id.is_(None) | (PlantillaConfig.empresa_id == e.empresa_id))).scalars())


def leer_pasos(texto: str) -> list[str]:
    pasos = [sin_secretos(l.strip().lstrip("-•*").strip()[:300]) for l in (texto or "").splitlines()]
    pasos = [p for p in pasos if p]
    if not pasos:
        raise ErrorIT("Escribe al menos un paso (uno por línea)")
    if len(pasos) > 80:
        raise ErrorIT("Como máximo 80 pasos")
    return pasos


def iniciar_config(db: Session, e: Equipo, plantilla: PlantillaConfig, actor: Usuario, asistencia: Asistencia | None = None,
                   tecnico: Usuario | None = None) -> ConfiguracionEquipo:
    """Empieza la configuración con la plantilla. «tecnico»: coordinación se la asigna a otra persona (le llega un aviso
    y ve el equipo hasta terminarla); si no, queda a cargo de quien la empieza."""
    if plantilla.tenant_id != e.tenant_id or not plantilla.activa:
        raise ErrorIT("Plantilla no válida")
    if plantilla.empresa_id and plantilla.empresa_id != e.empresa_id:
        raise ErrorIT("Esa plantilla es de otro cliente")
    abierta = db.execute(select(ConfiguracionEquipo).where(ConfiguracionEquipo.equipo_id == e.id, ConfiguracionEquipo.plantilla_id == plantilla.id,
                                                           ConfiguracionEquipo.estado == "en_curso")).scalars().first()
    if abierta is not None:
        return abierta
    c = ConfiguracionEquipo(tenant_id=e.tenant_id, equipo_id=e.id, plantilla_id=plantilla.id, nombre=plantilla.nombre,
                            pasos=[{"texto": p, "hecho": False, "por": "", "en": None, "nota": ""} for p in plantilla.pasos],
                            tecnico_id=(tecnico or actor).id, asistencia_id=asistencia.id if asistencia else None)
    db.add(c)
    db.flush()
    if e.estado == "por_preparar":
        cambiar_estado_equipo(db, e, "preparando", actor)
    asignada = tecnico is not None and tecnico.id != actor.id
    evento(db, e, "configuracion", f"Configuración «{plantilla.nombre}» " + (f"asignada a {tecnico.nombre}" if asignada else "empezada"),
           actor, asistencia_id=c.asistencia_id)
    if asignada:
        from app.servicios import avisos
        tenant = db.get(Tenant, e.tenant_id)
        avisos.notificar(db, tenant, tecnico, f"Configuración asignada: {plantilla.nombre}",
                         " ".join(x for x in (e.tipo, e.marca, e.modelo, e.numero_serie) if x)[:300], f"/equipos/{e.id}#conf-{c.id}")
    return c


def marcar_paso(db: Session, c: ConfiguracionEquipo, indice: int, hecho: bool, nota: str, actor: Usuario) -> None:
    pasos = [dict(p) for p in (c.pasos or [])]
    if not 0 <= indice < len(pasos):
        raise ErrorIT("Paso no válido")
    p = pasos[indice]
    p["hecho"] = bool(hecho)
    p["por"] = actor.nombre if hecho else ""
    p["en"] = ahora().isoformat() if hecho else None
    if nota is not None:
        p["nota"] = sin_secretos(nota.strip()[:300])
    c.pasos = pasos
    e = db.get(Equipo, c.equipo_id)
    if all(x["hecho"] for x in pasos):
        if c.estado != "terminada":
            c.estado, c.terminada_en = "terminada", ahora()
            evento(db, e, "configuracion", f"Configuración «{c.nombre}» terminada", actor, asistencia_id=c.asistencia_id)
    elif c.estado == "terminada":
        c.estado, c.terminada_en = "en_curso", None


def configuraciones_de(db: Session, e: Equipo) -> list[ConfiguracionEquipo]:
    return list(db.execute(select(ConfiguracionEquipo).where(ConfiguracionEquipo.equipo_id == e.id)
                           .order_by(ConfiguracionEquipo.iniciada.desc())).scalars())


# ---- Cambios de equipo ----------------------------------------------------------------------------------------

def crear_cambio(db: Session, tenant: Tenant, sale: Equipo, entra: Equipo, actor: Usuario, *, asistencia: Asistencia | None = None,
                 ticket: Ticket | None = None) -> CambioEquipo:
    if sale.id == entra.id:
        raise ErrorIT("El equipo que sale y el que entra no pueden ser el mismo")
    if sale.empresa_id != entra.empresa_id:
        raise ErrorIT("Los dos equipos tienen que ser del mismo cliente")
    if entra.estado == "retirado":
        raise ErrorIT("El equipo que entra está retirado")
    abierto = db.execute(select(CambioEquipo).where(CambioEquipo.tenant_id == tenant.id, CambioEquipo.estado == "abierto",
                                                    (CambioEquipo.equipo_sale_id == sale.id) | (CambioEquipo.equipo_entra_id == entra.id))).scalars().first()
    if abierto is not None:
        raise ErrorIT("Uno de los equipos ya está en otro cambio abierto")
    c = CambioEquipo(tenant_id=tenant.id, empresa_id=sale.empresa_id, contacto_id=sale.contacto_id or entra.contacto_id,
                     equipo_sale_id=sale.id, equipo_entra_id=entra.id, asistencia_id=asistencia.id if asistencia else None,
                     ticket_id=ticket.id if ticket else (asistencia.ticket_id if asistencia else None), creado_por_id=actor.id)
    db.add(c)
    db.flush()
    evento(db, sale, "cambio", f"Se sustituye por {nombre_equipo(entra)}", actor, asistencia_id=c.asistencia_id)
    evento(db, entra, "cambio", f"Sustituye a {nombre_equipo(sale)}", actor, asistencia_id=c.asistencia_id)
    if asistencia is not None:
        vincular_asistencia(db, asistencia, sale, "retirado", actor)
        vincular_asistencia(db, asistencia, entra, "instalado", actor)
    return c


def _abierto(c: CambioEquipo) -> None:
    if c.estado != "abierto":
        raise ErrorIT("El cambio ya está cerrado")


def marcar_datos(db: Session, c: CambioEquipo, nota: str, actor: Usuario) -> None:
    _abierto(c)
    c.datos_copiados_en, c.datos_copiados_por, c.datos_nota = ahora(), actor.nombre, sin_secretos(nota.strip()[:500])
    sale = db.get(Equipo, c.equipo_sale_id) if c.equipo_sale_id else None
    if sale is not None:
        evento(db, sale, "cambio", "Datos copiados al equipo nuevo", actor)


def marcar_entregado(db: Session, c: CambioEquipo, actor: Usuario, detalle: str = "") -> None:
    _abierto(c)
    c.entregado_en, c.entregado_por = ahora(), actor.nombre
    entra = db.get(Equipo, c.equipo_entra_id) if c.equipo_entra_id else None
    if entra is not None:
        if c.contacto_id and entra.contacto_id != c.contacto_id:
            entra.contacto_id = c.contacto_id
        if entra.estado != "en_uso":
            cambiar_estado_equipo(db, entra, "en_uso", actor, "entregado" + (f" ({detalle})" if detalle else ""))


def registrar_borrado(db: Session, c: CambioEquipo, metodo: str, nota: str, actor: Usuario) -> None:
    _abierto(c)
    if metodo not in METODOS_BORRADO:
        raise ErrorIT("Elige cómo se han borrado los datos")
    c.borrado_metodo, c.borrado_en, c.borrado_por, c.borrado_nota = metodo, ahora(), actor.nombre, sin_secretos(nota.strip()[:500])
    sale = db.get(Equipo, c.equipo_sale_id) if c.equipo_sale_id else None
    if sale is not None:
        evento(db, sale, "borrado", f"Datos borrados: {METODOS_BORRADO[metodo]}", actor)


def terminar_cambio(db: Session, c: CambioEquipo, destino: str, actor: Usuario) -> None:
    _abierto(c)
    if c.entregado_en is None:
        raise ErrorIT("Falta entregar el equipo nuevo")
    if c.borrado_en is None:
        raise ErrorIT("Falta registrar el borrado de los datos del equipo que sale")
    if destino not in DESTINOS_EQUIPO:
        raise ErrorIT("Elige qué se hace con el equipo que sale")
    c.destino, c.estado, c.terminado_en = destino, "terminado", ahora()
    sale = db.get(Equipo, c.equipo_sale_id) if c.equipo_sale_id else None
    if sale is not None:
        if destino == "reutilizacion":
            sale.contacto_id = None
            cambiar_estado_equipo(db, sale, "por_preparar", actor, DESTINOS_EQUIPO[destino])
        else:
            cambiar_estado_equipo(db, sale, "retirado", actor, DESTINOS_EQUIPO[destino])


def anular_cambio(db: Session, c: CambioEquipo, actor: Usuario) -> None:
    _abierto(c)
    c.estado, c.terminado_en = "anulado", ahora()
    for eid in (c.equipo_sale_id, c.equipo_entra_id):
        e = db.get(Equipo, eid) if eid else None
        if e is not None:
            evento(db, e, "cambio", "Cambio de equipo anulado", actor)


def pdf_borrado(db: Session, tenant: Tenant, c: CambioEquipo) -> bytes:
    """Justificante del borrado de datos del equipo que sale (para el cliente y su registro de seguridad), con la maqueta
    de los informes (informes_pdf)."""
    from zoneinfo import ZoneInfo

    from app.servicios import informes_pdf as pdf
    from app.vocabulario import es_it

    zona = ZoneInfo(tenant.zona_horaria or "Europe/Madrid")

    def f(d):
        return d.astimezone(zona).strftime("%d/%m/%Y %H:%M") if d else "—"

    empresa = db.get(Empresa, c.empresa_id)
    sale = db.get(Equipo, c.equipo_sale_id) if c.equipo_sale_id else None
    est = pdf.estilos(tenant)
    h: list = [pdf.ficha([("Departamento" if es_it(tenant) else "Cliente", empresa.nombre if empresa else "—"),
                          ("Equipo", nombre_equipo(sale) if sale else "—"), ("Etiqueta", (sale.etiqueta if sale else "") or "—"),
                          ("Método de borrado", METODOS_BORRADO.get(c.borrado_metodo, "—")),
                          ("Fecha del borrado", f(c.borrado_en)), ("Técnico", c.borrado_por or "—"),
                          ("Destino del equipo", DESTINOS_EQUIPO.get(c.destino, "Pendiente"))], est, ancho_et=34 * pdf.mm)]
    if c.borrado_nota:
        h += pdf.seccion("Observaciones", est) + [pdf.p(c.borrado_nota, est["normal"])]
    h += pdf.seccion("Declaración", est)
    h.append(pdf.p("Se deja constancia de que los datos del equipo indicado se han eliminado con el método descrito antes de su salida, "
                   "como medida de seguridad del tratamiento.", est["normal"]))
    h += pdf.seccion("Firmas", est)
    h.append(pdf.juntos(pdf.firmas([("Técnico", None, c.borrado_por or "", f(c.borrado_en) if c.borrado_en else ""),
                                    ("Recibí conforme", None, "", "")], est)))
    h += pdf.nota_legal("Reglamento (UE) 2016/679 (RGPD), art. 32: seguridad del tratamiento.", est)
    destino = empresa.nombre if empresa else ""
    return pdf.documento(tenant, "Justificante de borrado de datos", f"{destino + ' · ' if destino else ''}{nombre_equipo(sale) if sale else ''}",
                         f"Equipo {sale.etiqueta}" if sale and sale.etiqueta else "Borrado de datos", h, destino)

