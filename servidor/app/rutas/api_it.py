"""API de la APK para Gestión IT: equipos de la asistencia, configuración por pasos y recepción de pedidos.

Mismos permisos que la web y misma idempotencia que el resto de la API (operaciones repetidas sin cobertura).
Se registra ANTES que api.py: «/asistencias/{n}/equipos» no debe caer en «/asistencias/{n}/{accion}».
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy import select

from app.contexto import Sesion
from app.modelos import (
    ESTADOS_EQUIPO, ESTADOS_PEDIDO, PAPELES_EQUIPO, TIPOS_EQUIPO, Asistencia, AsistenciaPedido, ConfiguracionEquipo, Contacto,
    Empresa, Equipo, Pedido, PlantillaConfig, Ticket,
)
from app.permisos import filtro_asistencias, filtro_equipos, filtro_pedidos
from app.rutas.api import guardar_op, idempotente, sesion_api
from app.servicios import it
from app.servicios.auditoria import auditar

router = APIRouter(prefix="/api/v1")


def _uuid(v):
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None


def _asistencia(s: Sesion, numero: int) -> Asistencia:
    a = s.db.execute(select(Asistencia).where(filtro_asistencias(s), Asistencia.numero == numero)).scalar_one_or_none()
    if a is None:
        raise HTTPException(404, "Asistencia no encontrada")
    return a


def _equipo(s: Sesion, eid) -> Equipo:
    e = s.db.execute(select(Equipo).where(filtro_equipos(s), Equipo.id == _uuid(eid))).scalar_one_or_none()
    if e is None:
        raise HTTPException(404, "Equipo no encontrado")
    return e


def _e_json(e: Equipo) -> dict:
    return {"id": str(e.id), "nombre": it.nombre_equipo(e), "tipo": e.tipo, "tipo_texto": TIPOS_EQUIPO.get(e.tipo, e.tipo),
            "marca": e.marca, "modelo": e.modelo, "numero_serie": e.numero_serie, "etiqueta": e.etiqueta,
            "estado": e.estado, "estado_texto": ESTADOS_EQUIPO.get(e.estado, e.estado)}


def _c_json(c: ConfiguracionEquipo) -> dict:
    return {"id": str(c.id), "nombre": c.nombre, "estado": c.estado,
            "pasos": [{"texto": p.get("texto", ""), "hecho": bool(p.get("hecho")), "por": p.get("por", ""), "nota": p.get("nota", "")}
                      for p in (c.pasos or [])]}


def it_de_asistencia(s: Sesion, a: Asistencia) -> dict:
    """Lo que la APK muestra en la asistencia: material, equipos y equipos del cliente para añadir."""
    ids = select(AsistenciaPedido.pedido_id).where(AsistenciaPedido.asistencia_id == a.id)
    pedidos = s.db.execute(select(Pedido).where(Pedido.id.in_(ids)).order_by(Pedido.numero)).scalars().all()
    equipos = it.equipos_de_asistencia(s.db, a)
    puede = (a.ejecutor_id == s.uid or (s.rol == "externo_responsable" and a.externa_id == s.usuario.externa_id)) \
        and a.estado in ("propuesta", "aceptada", "en_curso", "devuelta")
    del_cliente = []
    if puede:
        t = s.db.get(Ticket, a.ticket_id)
        ya = {e.id for _, e in equipos}
        if t is not None and t.empresa_id:
            del_cliente = [_e_json(e) for e in s.db.execute(select(Equipo).where(Equipo.tenant_id == s.tid, Equipo.empresa_id == t.empresa_id,
                                                                                Equipo.estado != "retirado").order_by(Equipo.tipo, Equipo.modelo)
                                                           .limit(300)).scalars() if e.id not in ya]
    return {"espera": it.espera([p for p in pedidos if p.estado in it.PENDIENTES]),
            "pedidos": [{"numero": p.numero, "estado": p.estado, "estado_texto": ESTADOS_PEDIDO.get(p.estado, p.estado),
                         "recibir": s.staff and p.estado in ("aceptado", "pedido", "parcial")} for p in pedidos],
            "equipos": [_e_json(e) | {"papel": ae.papel, "papel_texto": PAPELES_EQUIPO[ae.papel]} for ae, e in equipos],
            "equipos_cliente": del_cliente, "cambia_equipos": puede}


@router.get("/asistencias/{numero}/it")
def asistencia_it(numero: int, s: Sesion = Depends(sesion_api)):
    return it_de_asistencia(s, _asistencia(s, numero))


@router.post("/asistencias/{numero}/equipos")
async def asistencia_equipos(numero: int, request: Request, idempotency_key: str | None = Header(None), s: Sesion = Depends(sesion_api)):
    if (r := idempotente(s, idempotency_key)) is not None:
        return r
    a = _asistencia(s, numero)
    if not (a.ejecutor_id == s.uid or (s.rol == "externo_responsable" and a.externa_id == s.usuario.externa_id)):
        raise HTTPException(403, "No es una asistencia tuya")
    datos = await request.json()
    t = s.db.get(Ticket, a.ticket_id)
    e = s.db.get(Equipo, _uuid(datos.get("equipo"))) if datos.get("equipo") else None
    if e is None and datos.get("serie") and t is not None and t.empresa_id:
        e = it.serie_repetida(s.db, s.tid, t.empresa_id, str(datos.get("serie")))
    if e is None or e.tenant_id != s.tid:
        raise HTTPException(404, "Ese número de serie no está en el inventario del cliente")
    try:
        if datos.get("quitar"):
            it.quitar_de_asistencia(s.db, a, e)
        else:
            it.vincular_asistencia(s.db, a, e, str(datos.get("papel", "afectado")), s.usuario)
    except it.ErrorIT as ex:
        raise HTTPException(409, str(ex))
    auditar(s, "asistencia_equipo", "asistencia", a.numero, equipo=str(e.id), desde="movil")
    s.db.flush()
    return guardar_op(s, idempotency_key, it_de_asistencia(s, a))


@router.get("/equipos/{eid}")
def equipo(eid: str, s: Sesion = Depends(sesion_api)):
    e = _equipo(s, eid)
    empresa = s.db.get(Empresa, e.empresa_id)
    contacto = s.db.get(Contacto, e.contacto_id) if e.contacto_id else None
    return _e_json(e) | {
        "cliente": empresa.nombre if empresa else None, "nombre_red": e.nombre, "ubicacion": e.ubicacion,
        "persona": None if contacto is None or contacto.bloqueado_en else contacto.nombre,
        "persona_id": None if contacto is None or contacto.bloqueado_en else str(contacto.id),
        "garantia": e.garantia_hasta.isoformat() if e.garantia_hasta else None,
        # IT interno (0.25.0): la APK ofrece el acta de entrega o devolución firmada en el móvil.
        "actas": s.tenant.tipo == "it_interno" and s.staff and e.estado != "retirado",
        "configuraciones": [_c_json(c) for c in it.configuraciones_de(s.db, e)],
        "plantillas": [{"id": str(p.id), "nombre": p.nombre} for p in it.plantillas_para(s.db, e)] if e.estado != "retirado" else []}


@router.post("/equipos/{eid}/configurar")
async def configurar(eid: str, request: Request, idempotency_key: str | None = Header(None), s: Sesion = Depends(sesion_api)):
    if (r := idempotente(s, idempotency_key)) is not None:
        return r
    e = _equipo(s, eid)
    datos = await request.json()
    pl = s.db.get(PlantillaConfig, _uuid(datos.get("plantilla")))
    if pl is None:
        raise HTTPException(400, "Elige la plantilla")
    a = s.db.execute(select(Asistencia).where(filtro_asistencias(s), Asistencia.numero == int(datos.get("asistencia") or 0))).scalar_one_or_none() \
        if datos.get("asistencia") else None
    try:
        c = it.iniciar_config(s.db, e, pl, s.usuario, asistencia=a)
    except it.ErrorIT as ex:
        raise HTTPException(409, str(ex))
    s.db.flush()
    return guardar_op(s, idempotency_key, _c_json(c))


@router.post("/configuraciones/{cid}/paso")
async def paso(cid: str, request: Request, idempotency_key: str | None = Header(None), s: Sesion = Depends(sesion_api)):
    if (r := idempotente(s, idempotency_key)) is not None:
        return r
    c = s.db.get(ConfiguracionEquipo, _uuid(cid))
    if c is None or c.tenant_id != s.tid:
        raise HTTPException(404, "Configuración no encontrada")
    _equipo(s, c.equipo_id)
    datos = await request.json()
    try:
        it.marcar_paso(s.db, c, int(datos.get("indice", -1)), bool(datos.get("hecho")), datos.get("nota"), s.usuario)
    except (it.ErrorIT, ValueError, TypeError) as ex:
        raise HTTPException(400, str(ex) or "Paso no válido")
    return guardar_op(s, idempotency_key, _c_json(c))


def _pedido(s: Sesion, numero: int) -> Pedido:
    if not s.staff:
        raise HTTPException(403, "Solo para el personal")
    p = s.db.execute(select(Pedido).where(filtro_pedidos(s), Pedido.numero == numero)).scalar_one_or_none()
    if p is None:
        raise HTTPException(404, "Pedido no encontrado")
    return p


def _p_json(s: Sesion, p: Pedido) -> dict:
    empresa = s.db.get(Empresa, p.empresa_id)
    return {"numero": p.numero, "estado": p.estado, "estado_texto": ESTADOS_PEDIDO.get(p.estado, p.estado),
            "cliente": empresa.nombre if empresa else None, "proveedor": p.proveedor,
            "entrega_prevista": p.entrega_prevista.isoformat() if p.entrega_prevista else None,
            "recibir": p.estado in ("aceptado", "pedido", "parcial"),
            "lineas": [{"id": str(l.id), "descripcion": l.descripcion, "cantidad": l.cantidad, "recibidas": l.recibidas,
                        "equipo": bool(l.tipo_equipo), "tipo_texto": TIPOS_EQUIPO.get(l.tipo_equipo, "")} for l in it.lineas_de(s.db, p)]}


@router.get("/pedidos/{numero}")
def pedido(numero: int, s: Sesion = Depends(sesion_api)):
    return _p_json(s, _pedido(s, numero))


@router.post("/pedidos/{numero}/recibir")
async def recibir(numero: int, request: Request, idempotency_key: str | None = Header(None), s: Sesion = Depends(sesion_api)):
    if (r := idempotente(s, idempotency_key)) is not None:
        return r
    p = _pedido(s, numero)
    datos = await request.json()
    recepcion = {}
    for l in datos.get("lineas") or []:
        try:
            recepcion[str(l.get("id"))] = (int(l.get("unidades") or 0), [str(x) for x in (l.get("series") or [])][:999])
        except (TypeError, ValueError, AttributeError):
            raise HTTPException(400, "Datos de recepción no válidos")
    try:
        nuevos = it.recibir(s.db, s.tenant, p, recepcion, s.usuario)
    except it.ErrorIT as ex:
        raise HTTPException(409, str(ex))
    auditar(s, "pedido_recibir", "pedido", p.numero, estado=p.estado, equipos=len(nuevos), desde="movil")
    s.db.flush()
    return guardar_op(s, idempotency_key, _p_json(s, p) | {"equipos_nuevos": len(nuevos)})




# ---- Acta de entrega firmada en el móvil (IT interno, 0.25.0) --------------------------------------------------------

@router.get("/equipos/{eid}/acta")
def datos_acta(eid: str, s: Sesion = Depends(sesion_api)):
    """Empleados a los que se puede entregar el equipo (los de sus sedes), agrupados por departamento."""
    if s.tenant.tipo != "it_interno" or not s.staff:
        raise HTTPException(404)
    from app.servicios import sedes
    e = _equipo(s, eid)
    deps = {d.id: d.nombre for d in s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid)).scalars()}
    gente = s.db.execute(select(Contacto).where(Contacto.tenant_id == s.tid, Contacto.bloqueado_en.is_(None), Contacto.activo.is_(True),
                                                sedes.ambito_departamento(s, Contacto.empresa_id)).order_by(Contacto.nombre).limit(3000)).scalars().all()
    return {"equipo": _e_json(e), "persona_id": str(e.contacto_id) if e.contacto_id else None,
            "empleados": [{"id": str(c.id), "nombre": c.nombre, "departamento": deps.get(c.empresa_id, "")} for c in gente]}


@router.post("/equipos/{eid}/acta")
async def firmar_acta(eid: str, request: Request, idempotency_key: str | None = Header(None), s: Sesion = Depends(sesion_api)):
    """La misma acta que la web (servicios/ciclo_vida.crear_acta): firma PNG en base64 («data:image/png;base64,…»)."""
    if (r := idempotente(s, idempotency_key)) is not None:
        return r
    if s.tenant.tipo != "it_interno" or not s.staff:
        raise HTTPException(404)
    from app.servicios import ciclo_vida
    from app.servicios.asistencias import leer_firma
    e = _equipo(s, eid)
    datos = await request.json()
    contacto = s.db.execute(select(Contacto).where(Contacto.tenant_id == s.tid, Contacto.id == _uuid(datos.get("contacto_id")),
                                                   Contacto.bloqueado_en.is_(None))).scalar_one_or_none()
    if contacto is None:
        raise HTTPException(400, "Elige el empleado")
    firma = None
    if datos.get("firma"):
        try:
            firma = leer_firma(str(datos["firma"]))
        except ValueError as ex:
            raise HTTPException(400, str(ex)) from None
    try:
        a = ciclo_vida.crear_acta(s.db, s.tenant, e, contacto, str(datos.get("tipo", "entrega")), datos, firma, s.usuario)
    except ciclo_vida.ErrorCiclo as ex:
        raise HTTPException(400, str(ex)) from None
    if a.tipo == "entrega" and e.contacto_id != contacto.id:
        e.contacto_id = contacto.id
        if contacto.empresa_id and contacto.empresa_id != e.empresa_id:
            dep = s.db.get(Empresa, contacto.empresa_id)
            e.empresa_id, e.sede_id = contacto.empresa_id, (dep.sede_id if dep else e.sede_id)
        it.evento(s.db, e, "asignado", f"Ahora lo usa {contacto.nombre}", s.usuario)
    elif a.tipo == "devolucion" and e.contacto_id is not None:
        e.contacto_id = None
        it.evento(s.db, e, "asignado", "Sin persona asignada (devuelto)", s.usuario)
    auditar(s, "acta_firmada", "equipo", e.id, acta=a.numero, tipo=a.tipo, firmada=bool(firma), desde="movil")
    s.db.flush()
    return guardar_op(s, idempotency_key, {"numero": a.numero, "texto": f"{ciclo_vida.TIPOS_ACTA[a.tipo]} nº {a.numero} guardada"})
