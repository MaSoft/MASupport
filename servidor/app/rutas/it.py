"""Gestión IT en la web: inventario, ficha de equipo, configuración, cambios de equipo y pedidos.

Permisos (permisos.py): inventario completo y plantillas → admin y coordinador; ficha de un equipo → quien lo ve;
pedidos → el personal los solicita, administración (y admin) registra presupuesto, aceptación y pedido al proveedor,
y el personal recibe el material. Administración no ve tickets ni asistencias, solo los pedidos.
"""

from __future__ import annotations

import re
import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import func, or_, select

from app.contexto import Sesion, requiere, sesion
from app.modelos import (
    DESTINOS_EQUIPO, ESTADOS_EQUIPO, ESTADOS_PEDIDO, METODOS_BORRADO, MOTIVOS_PEDIDO, PAPELES_EQUIPO, TIPOS_EQUIPO,
    Asistencia, AsistenciaEquipo, AsistenciaPedido, CambioEquipo, ConfiguracionEquipo, Contacto, Empresa, Equipo,
    EquipoEvento, LineaPedido, Pedido, PlantillaConfig, Sede, Ticket, TicketEquipo, Usuario,
)
from app.permisos import (
    ROLES_GESTION, ROLES_STAFF, filtro_asistencias, filtro_equipos, filtro_pedidos, filtro_tickets, gestiona_pedidos,
    puede_editar_ticket,
)
from app.seguridad.sesiones import verificar_csrf
from app.servicios import it
from app.servicios.auditoria import auditar
from app.web import local_a_utc, plantillas, redirigir

from app.servicios.tickets import ABIERTOS as ABIERTOS_T  # noqa: E402

router = APIRouter(dependencies=[Depends(verificar_csrf)])
gestion = requiere(*ROLES_GESTION)
personal = requiere(*ROLES_STAFF)
personal_o_admin = requiere(*ROLES_STAFF, "administracion")
POR_PAGINA = 50


def _uuid(v):
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None


def _int(v, defecto=0) -> int:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return defecto


def _ctx_comun() -> dict:
    return {"TIPOS": TIPOS_EQUIPO, "ESTADOS_EQ": ESTADOS_EQUIPO, "ESTADOS_PED": ESTADOS_PEDIDO, "MOTIVOS": MOTIVOS_PEDIDO,
            "PAPELES": PAPELES_EQUIPO, "METODOS": METODOS_BORRADO, "DESTINOS": DESTINOS_EQUIPO, "nombre_equipo": it.nombre_equipo}


def equipo_visible(s: Sesion, eid) -> Equipo:
    e = s.db.execute(select(Equipo).where(filtro_equipos(s), Equipo.id == _uuid(eid))).scalar_one_or_none()
    if e is None:
        raise HTTPException(404, "Este equipo no existe o no tienes acceso")
    return e


def pedido_visible(s: Sesion, numero: int) -> Pedido:
    p = s.db.execute(select(Pedido).where(filtro_pedidos(s), Pedido.numero == numero)).scalar_one_or_none()
    if p is None:
        raise HTTPException(404, "Este pedido no existe o no tienes acceso")
    return p


def _empresa(s: Sesion, eid) -> Empresa | None:
    from app.servicios import sedes
    if not _uuid(eid):
        return None
    return s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, Empresa.id == _uuid(eid), sedes.ambito_empresa(s))).scalar_one_or_none()


def _contacto(s: Sesion, cid, empresa_id) -> Contacto | None:
    c = s.db.get(Contacto, _uuid(cid)) if cid else None
    if c is None or c.tenant_id != s.tid or c.empresa_id != empresa_id or c.bloqueado_en:
        return None
    return c


def _contactos_de(s: Sesion, empresa_id) -> list[Contacto]:
    return s.db.execute(select(Contacto).where(Contacto.tenant_id == s.tid, Contacto.empresa_id == empresa_id,
                                               Contacto.activo.is_(True), Contacto.bloqueado_en.is_(None)).order_by(Contacto.nombre)).scalars().all()


def _volver(f, defecto: str) -> str:
    v = str(f.get("volver", "") or "")
    return v if v.startswith("/") and not v.startswith("//") else defecto


# ================================================================ INVENTARIO =====================================

AVISOS_INVENTARIO = {"garantia": "Garantía acaba en 30 días", "sin_garantia": "Garantía vencida", "renovar": "Renovación en 90 días"}


def filtro_inventario(s: Sesion, empresa: str = "", tipo: str = "", estado: str = "", q: str = "", nodo: str = "", aviso: str = "") -> dict:
    """Condiciones del inventario (las usan la lista y las etiquetas con QR, para que salgan exactamente los mismos)."""
    from datetime import timedelta

    from app import vocabulario
    from app.servicios import sedes, tiempo
    es_it = vocabulario.es_it(s.tenant)
    con_sedes = vocabulario.sedes_activas(s.tenant)
    cond = [filtro_equipos(s), sedes.vista_columna(s, Equipo.sede_id)]
    emp = _empresa(s, empresa)
    if emp is not None:
        cond.append(Equipo.empresa_id == emp.id)
    cond_cuenta = list(cond)  # recuento por estado: sin el tipo, el estado, el aviso ni el texto
    if tipo in TIPOS_EQUIPO:
        cond.append(Equipo.tipo == tipo)
    if estado in ESTADOS_EQUIPO:
        cond.append(Equipo.estado == estado)
    elif not estado:
        cond.append(Equipo.estado != "retirado")
    hoy = tiempo.hoy_local(s.tenant)
    if es_it and aviso == "garantia":
        cond += [Equipo.garantia_hasta >= hoy, Equipo.garantia_hasta <= hoy + timedelta(days=30)]
    elif es_it and aviso == "sin_garantia":
        cond.append(Equipo.garantia_hasta < hoy)
    elif es_it and aviso == "renovar":
        cond.append(Equipo.renovacion_prevista <= hoy + timedelta(days=90))
    # IT interno (0.23.0): árbol Sede → Departamento → Empleado con lo que hay en cada rama (con los demás filtros).
    arbol = sedes.arbol_inventario(s, cond, con_sedes) if es_it else []
    nodo_f = sedes.nodo_inventario(nodo) if es_it else {}
    cond_nodo = sedes.condicion_nodo(nodo_f, con_sedes)
    cond_cuenta += cond_nodo
    cond = cond + cond_nodo
    texto = q.strip()[:80]
    if texto:
        patron = f"%{texto}%"
        personas = select(Contacto.id).where(Contacto.tenant_id == s.tid, Contacto.nombre.ilike(patron), Contacto.bloqueado_en.is_(None))
        cond.append(or_(Equipo.numero_serie.ilike(patron), Equipo.modelo.ilike(patron), Equipo.marca.ilike(patron),
                        Equipo.etiqueta.ilike(patron), Equipo.nombre.ilike(patron), Equipo.contacto_id.in_(personas)))
    return {"cond": cond, "cond_cuenta": cond_cuenta, "emp": emp, "arbol": arbol, "nodo": nodo_f, "texto": texto, "es_it": es_it,
            "con_sedes": con_sedes, "aviso": aviso if es_it and aviso in AVISOS_INVENTARIO else ""}


@router.get("/inventario", response_class=HTMLResponse)
def inventario(request: Request, empresa: str = "", tipo: str = "", estado: str = "", q: str = "", pagina: int = 1, nodo: str = "",
               aviso: str = "", s: Sesion = Depends(personal)):
    if s.rol not in ROLES_GESTION and s.tenant.tipo != "it_interno":  # en soporte multicliente, solo gestión
        raise HTTPException(403, "No tienes permiso para esto")
    from urllib.parse import urlencode

    from app.servicios import sedes
    fi = filtro_inventario(s, empresa, tipo, estado, q, nodo, aviso)
    cond, emp, nodo_f, texto = fi["cond"], fi["emp"], fi["nodo"], fi["texto"]
    total = s.db.execute(select(func.count()).select_from(Equipo).where(*cond)).scalar()
    pagina = max(1, pagina)
    lista = s.db.execute(select(Equipo).where(*cond).order_by(Equipo.actualizado.desc()).offset((pagina - 1) * POR_PAGINA).limit(POR_PAGINA)).scalars().all()
    empresas = s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, Empresa.activo.is_(True)).order_by(Empresa.nombre)).scalars().all()
    contactos = {c.id: c for c in s.db.execute(select(Contacto).where(Contacto.id.in_({e.contacto_id for e in lista if e.contacto_id}))).scalars()}
    cuenta = dict(s.db.execute(select(Equipo.estado, func.count()).where(*fi["cond_cuenta"]).group_by(Equipo.estado)).all())
    consulta = {"empresa": emp.id if emp else "", "tipo": tipo, "estado": estado, "q": texto, "nodo": nodo_f.get("valor", ""), "aviso": fi["aviso"]}
    url = "/inventario?" + urlencode(consulta) + "&"
    nombres_sede = sedes.nombres(s.db, s.tid) if fi["con_sedes"] else {}
    return plantillas.respuesta(request, "it/inventario.html", _ctx_comun() | {
        "lista": lista, "total": total, "pagina": pagina, "por_pagina": POR_PAGINA, "url": url, "empresas": empresas,
        "nombres_empresa": {e.id: e.nombre for e in empresas}, "contactos": contactos, "cuenta": cuenta,
        "arbol": fi["arbol"], "es_it": fi["es_it"], "con_sedes": fi["con_sedes"], "nombres_sede": nombres_sede,
        "titulo_nodo": sedes.titulo_nodo(fi["arbol"], nodo_f), "AVISOS_INV": AVISOS_INVENTARIO,
        "url_etiquetas": "/inventario/etiquetas.pdf?" + urlencode(consulta), "gestiona": s.rol in ROLES_GESTION,
        "f": {"empresa": emp, "tipo": tipo, "estado": estado, "q": texto, "nodo": nodo_f.get("valor", ""), "aviso": fi["aviso"]}})


@router.get("/inventario/nuevo", response_class=HTMLResponse)
def form_equipo(request: Request, empresa: str = "", s: Sesion = Depends(gestion)):
    emp = _empresa(s, empresa)
    from app.servicios import sedes
    empresas = s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, Empresa.activo.is_(True), sedes.ambito_empresa(s),
                                                  sedes.vista_empresa(s)).order_by(Empresa.nombre)).scalars().all()
    return plantillas.respuesta(request, "it/equipo_nuevo.html", _ctx_comun() | {
        "empresa": emp, "empresas": empresas, "contactos": _contactos_de(s, emp.id) if emp else [], "sedes": sedes.disponibles(s),
        "sede_vista": sedes.vista(s)})


@router.post("/inventario/nuevo")
async def crear_equipo(request: Request, s: Sesion = Depends(gestion)):
    f = await request.form()
    emp = _empresa(s, f.get("empresa_id"))
    if emp is None:
        return redirigir("/inventario/nuevo", request, ("peligro", "Elige el cliente"))
    try:
        e = it.crear_equipo(s.db, emp, {k: f.get(k) for k in (*it.CAMPOS_EQUIPO, "fecha_compra", "garantia_hasta")},
                            _contacto(s, f.get("contacto_id"), emp.id), s.usuario, estado=str(f.get("estado", "en_uso")))
        from app.servicios import sedes
        if _uuid(f.get("sede_id")) and _uuid(f.get("sede_id")) in {x.id for x in sedes.disponibles(s)}:
            e.sede_id = _uuid(f.get("sede_id"))  # IT interno con sedes: elegida a mano (si no, la del departamento)
    except it.ErrorIT as ex:
        s.db.rollback()
        return redirigir(f"/inventario/nuevo?empresa={emp.id}", request, ("peligro", str(ex)))
    auditar(s, "equipo_alta", "equipo", e.id, empresa=emp.nombre, serie=e.numero_serie)
    s.db.commit()
    return redirigir(f"/equipos/{e.id}", request, ("ok", "Equipo dado de alta"))


@router.get("/equipos/{eid}", response_class=HTMLResponse)
def ficha_equipo(eid: str, request: Request, s: Sesion = Depends(sesion)):
    if s.rol == "it_interino":  # su vista de solo consulta
        return RedirectResponse(f"/it-cliente/equipos/{eid}", status_code=303)
    if s.cliente or s.rol == "administracion":
        raise HTTPException(404)
    e = equipo_visible(s, eid)
    empresa = s.db.get(Empresa, e.empresa_id)
    contacto = s.db.get(Contacto, e.contacto_id) if e.contacto_id else None
    eventos = s.db.execute(select(EquipoEvento).where(EquipoEvento.equipo_id == e.id).order_by(EquipoEvento.creado.desc()).limit(100)).scalars().all()
    confs = it.configuraciones_de(s.db, e)
    t_ids = select(TicketEquipo.ticket_id).where(TicketEquipo.equipo_id == e.id)
    tickets = s.db.execute(select(Ticket).where(filtro_tickets(s), Ticket.id.in_(t_ids)).order_by(Ticket.numero.desc()).limit(30)).scalars().all() if s.staff else []
    a_ids = select(AsistenciaEquipo.asistencia_id).where(AsistenciaEquipo.equipo_id == e.id)
    asistencias = s.db.execute(select(Asistencia).where(filtro_asistencias(s), Asistencia.id.in_(a_ids)).order_by(Asistencia.numero.desc()).limit(30)).scalars().all()
    cambios = s.db.execute(select(CambioEquipo).where(CambioEquipo.tenant_id == s.tid, or_(CambioEquipo.equipo_sale_id == e.id,
                                                                                           CambioEquipo.equipo_entra_id == e.id))
                           .order_by(CambioEquipo.creado.desc())).scalars().all()
    pedido = s.db.get(Pedido, e.pedido_id) if e.pedido_id else None
    es_gestion = s.rol in ROLES_GESTION
    return plantillas.respuesta(request, "it/equipo.html", _ctx_comun() | _organizacion_equipo(s, e, es_gestion) | {
        "e": e, "empresa": empresa, "contacto": contacto, "eventos": eventos, "confs": confs, "tickets": tickets,
        "tecnicos_conf": s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.activo.is_(True), Usuario.rol.in_(ROLES_STAFF))
                                      .order_by(Usuario.nombre)).scalars().all() if es_gestion else [],
        "nombres_conf": {u.id: u.nombre for u in s.db.execute(select(Usuario).where(Usuario.id.in_({c.tecnico_id for c in confs if c.tecnico_id}))).scalars()}
        if confs else {},
        "asistencias": asistencias, "cambios": cambios, "pedido": pedido, "gestiona": es_gestion,
        "contactos": _contactos_de(s, e.empresa_id) if es_gestion else [],
        "plantillas_disp": it.plantillas_para(s.db, e) if (s.staff or s.externo) and e.estado != "retirado" else [],
        "otros": s.db.execute(select(Equipo).where(Equipo.tenant_id == s.tid, Equipo.empresa_id == e.empresa_id, Equipo.id != e.id,
                                                   Equipo.estado.in_(("por_preparar", "preparando", "en_uso")))
                              .order_by(Equipo.tipo, Equipo.modelo)).scalars().all() if es_gestion and e.estado != "retirado" else []})


def _organizacion_equipo(s: Sesion, e: Equipo, gestiona: bool) -> dict:
    """IT interno (0.23.0): dónde está el equipo (sede › departamento › persona) y, para quien gestiona, las opciones del
    diálogo «Trasladar o reasignar» (departamentos por sede y empleados por departamento)."""
    from app import vocabulario
    from app.servicios import sedes
    if not vocabulario.es_it(s.tenant):
        return {"org": None}
    con_sedes = vocabulario.sedes_activas(s.tenant)
    org = {"con_sedes": con_sedes, "sede": s.db.get(Sede, e.sede_id) if e.sede_id and con_sedes else None}
    # 0.25.0: ciclo de vida, actas de entrega y licencias del equipo.
    from app.modelos import ActaEntrega, Licencia, LicenciaAsignacion
    from app.servicios import tiempo
    org["hoy"] = tiempo.hoy_local(s.tenant)
    org["actas"] = s.db.execute(select(ActaEntrega).where(ActaEntrega.tenant_id == s.tid, ActaEntrega.equipo_id == e.id)
                                .order_by(ActaEntrega.numero.desc())).scalars().all()
    org["licencias"] = s.db.execute(select(Licencia).join(LicenciaAsignacion, LicenciaAsignacion.licencia_id == Licencia.id)
                                    .where(LicenciaAsignacion.equipo_id == e.id).order_by(Licencia.producto)).scalars().all()
    # 0.26.0: sus accesos guardados en la bóveda (solo el título, que va en claro; la contraseña se descifra en la bóveda).
    from app.modelos import Credencial
    org["accesos"] = s.db.execute(select(Credencial).where(Credencial.tenant_id == s.tid, Credencial.equipo_id == e.id,
                                                           sedes.ambito_columna(s, Credencial.sede_id)).order_by(Credencial.titulo)).scalars().all()
    org["boveda"] = s.rol == "admin" or bool(s.usuario.acceso_boveda)
    if gestiona and e.estado != "retirado":
        deps = s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, Empresa.activo.is_(True), sedes.ambito_empresa(s))
                            .order_by(Empresa.nombre)).scalars().all()
        nombres_sede = sedes.nombres(s.db, s.tid) if con_sedes else {}
        por_sede: dict = {}
        for d in deps:
            por_sede.setdefault(nombres_sede.get(d.sede_id, "Sin sede") if con_sedes else "", []).append(d)
        empleados = s.db.execute(select(Contacto).where(Contacto.tenant_id == s.tid, Contacto.activo.is_(True), Contacto.bloqueado_en.is_(None),
                                                        Contacto.empresa_id.in_([d.id for d in deps])).order_by(Contacto.nombre)).scalars().all()
        por_dep: dict = {}
        for c in empleados:
            por_dep.setdefault(c.empresa_id, []).append(c)
        org |= {"deps_por_sede": sorted(por_sede.items(), key=lambda x: (x[0] == "Sin sede", x[0].lower())),
                "empleados_por_dep": [(d, por_dep[d.id]) for d in deps if d.id in por_dep],
                "sedes": sedes.disponibles(s) if con_sedes else []}
    return {"org": org}


@router.post("/equipos/{eid}/traslado")
async def traslado_equipo(eid: str, request: Request, s: Sesion = Depends(gestion)):
    """IT interno: cambiar la persona, el departamento y/o la sede del equipo. Si se elige una persona de otro departamento,
    el equipo pasa a su departamento; sin sede elegida, la de su departamento. Todo queda en el historial."""
    from app import vocabulario
    from app.servicios import sedes
    if not vocabulario.es_it(s.tenant):
        raise HTTPException(404)
    e = equipo_visible(s, eid)
    if e.estado == "retirado":
        return redirigir(f"/equipos/{e.id}", request, ("aviso", "Un equipo retirado no se traslada"))
    f = await request.form()
    dep = s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, Empresa.id == _uuid(f.get("empresa_id")), sedes.ambito_empresa(s))
                       ).scalar_one_or_none() or s.db.get(Empresa, e.empresa_id)
    persona = None
    if _uuid(f.get("contacto_id")):
        persona = s.db.execute(select(Contacto).where(Contacto.tenant_id == s.tid, Contacto.id == _uuid(f.get("contacto_id")),
                                                      Contacto.bloqueado_en.is_(None), sedes.ambito_departamento(s, Contacto.empresa_id))
                               ).scalar_one_or_none()
        if persona is None:
            return redirigir(f"/equipos/{e.id}", request, ("peligro", "Esa persona no existe o no es de tus sedes"))
        if persona.empresa_id and persona.empresa_id != dep.id:
            dep = s.db.get(Empresa, persona.empresa_id)
    sede_id = e.sede_id
    if vocabulario.sedes_activas(s.tenant):
        elegida = _uuid(f.get("sede_id"))
        if elegida is not None and elegida not in {x.id for x in sedes.disponibles(s)}:
            return redirigir(f"/equipos/{e.id}", request, ("aviso", "Esa sede no es de las tuyas"))
        sede_id = elegida or dep.sede_id
    nombres_sede = sedes.nombres(s.db, s.tid)

    def donde(sid, d):
        return " › ".join(x for x in (nombres_sede.get(sid, "") if vocabulario.sedes_activas(s.tenant) else "", d.nombre if d else "") if x)
    antes_dep, antes_sede, antes_persona = s.db.get(Empresa, e.empresa_id), e.sede_id, e.contacto_id
    textos = []
    if dep.id != e.empresa_id or sede_id != e.sede_id:
        textos.append(f"Trasladado: {donde(antes_sede, antes_dep)} → {donde(sede_id, dep)}")
    e.empresa_id, e.sede_id = dep.id, sede_id
    nueva_persona = persona.id if persona else None
    if nueva_persona != antes_persona:
        e.contacto_id = nueva_persona
        it.evento(s.db, e, "asignado", f"Ahora lo usa {persona.nombre}" if persona else "Sin persona asignada", s.usuario)
    if textos:
        it.evento(s.db, e, "traslado", textos[0], s.usuario)
    if not textos and nueva_persona == antes_persona:
        return redirigir(f"/equipos/{e.id}", request, ("info", "Sin cambios"))
    from datetime import datetime, timezone
    e.actualizado = datetime.now(timezone.utc)
    auditar(s, "equipo_trasladado", "equipo", e.id, departamento=str(dep.id), sede=str(sede_id or ""), persona=str(nueva_persona or ""))
    s.db.commit()
    return redirigir(f"/equipos/{e.id}", request, ("ok", "Equipo trasladado" if textos else "Persona cambiada"))


@router.post("/equipos/{eid}")
async def guardar_equipo(eid: str, request: Request, s: Sesion = Depends(gestion)):
    e = equipo_visible(s, eid)
    f = await request.form()
    antes = e.contacto_id
    try:
        cambios = it.aplicar_datos(s.db, e, {k: f.get(k) for k in (*it.CAMPOS_EQUIPO, "fecha_compra", "garantia_hasta", "contacto_id")},
                                   _contacto(s, f.get("contacto_id"), e.empresa_id), s.usuario)
    except it.ErrorIT as ex:
        s.db.rollback()
        return redirigir(f"/equipos/{e.id}", request, ("peligro", str(ex)))
    if cambios:
        if "persona" in cambios:
            nuevo = s.db.get(Contacto, e.contacto_id) if e.contacto_id else None
            it.evento(s.db, e, "asignado", f"Ahora lo usa {nuevo.nombre}" if nuevo else "Sin persona asignada", s.usuario)
        otros = [c for c in cambios if c != "persona"]
        if otros:
            it.evento(s.db, e, "datos", "Datos cambiados: " + ", ".join(otros), s.usuario)
        auditar(s, "equipo_modificado", "equipo", e.id, campos=cambios, persona_antes=str(antes or ""))
    s.db.commit()
    return redirigir(f"/equipos/{e.id}", request, ("ok", "Guardado"))


@router.post("/equipos/{eid}/estado")
async def estado_equipo(eid: str, request: Request, s: Sesion = Depends(gestion)):
    e = equipo_visible(s, eid)
    f = await request.form()
    try:
        it.cambiar_estado_equipo(s.db, e, str(f.get("estado", "")), s.usuario, str(f.get("motivo", "")).strip()[:200])
    except it.ErrorIT as ex:
        return redirigir(f"/equipos/{e.id}", request, ("peligro", str(ex)))
    auditar(s, "equipo_estado", "equipo", e.id, estado=e.estado)
    s.db.commit()
    return redirigir(f"/equipos/{e.id}", request, ("ok", f"Estado: {ESTADOS_EQUIPO[e.estado]}"))


@router.post("/equipos/{eid}/nota")
async def nota_equipo(eid: str, request: Request, s: Sesion = Depends(sesion)):
    if not (s.staff or s.externo):
        raise HTTPException(404)
    e = equipo_visible(s, eid)
    texto = str((await request.form()).get("texto", "")).strip()[:500]
    if not texto:
        return redirigir(f"/equipos/{e.id}", request, ("aviso", "Escribe la nota"))
    try:
        it.sin_secretos(texto)
    except it.ErrorIT as ex:
        return redirigir(f"/equipos/{e.id}", request, ("peligro", str(ex)))
    it.evento(s.db, e, "nota", texto, s.usuario)
    s.db.commit()
    return redirigir(f"/equipos/{e.id}", request, ("ok", "Nota añadida al historial"))


# ---- Configuración -------------------------------------------------------------------------------------------

def _conf_visible(s: Sesion, cid) -> tuple[ConfiguracionEquipo, Equipo]:
    c = s.db.get(ConfiguracionEquipo, _uuid(cid))
    if c is None or c.tenant_id != s.tid:
        raise HTTPException(404, "Configuración no encontrada")
    return c, equipo_visible(s, c.equipo_id)


@router.post("/equipos/{eid}/configurar")
async def configurar(eid: str, request: Request, s: Sesion = Depends(sesion)):
    if not (s.staff or s.externo):
        raise HTTPException(404)
    e = equipo_visible(s, eid)
    f = await request.form()
    pl = s.db.get(PlantillaConfig, _uuid(f.get("plantilla")))
    a = s.db.execute(select(Asistencia).where(filtro_asistencias(s), Asistencia.numero == _int(f.get("asistencia")))).scalar_one_or_none() if f.get("asistencia") else None
    if pl is None:
        return redirigir(_volver(f, f"/equipos/{e.id}"), request, ("aviso", "Elige la plantilla"))
    tecnico = None
    if s.rol in ROLES_GESTION and f.get("tecnico"):
        tecnico = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.id == _uuid(f.get("tecnico")),
                                                     Usuario.activo.is_(True), Usuario.rol.in_(ROLES_STAFF))).scalar_one_or_none()
        if tecnico is None:
            return redirigir(_volver(f, f"/equipos/{e.id}"), request, ("aviso", "Elige un técnico del equipo"))
    try:
        c = it.iniciar_config(s.db, e, pl, s.usuario, asistencia=a, tecnico=tecnico)
    except it.ErrorIT as ex:
        return redirigir(_volver(f, f"/equipos/{e.id}"), request, ("peligro", str(ex)))
    s.db.commit()
    texto = f"Configuración «{c.nombre}» asignada a {tecnico.nombre}" if tecnico and tecnico.id != s.uid else f"Configuración «{c.nombre}» empezada"
    return redirigir(_volver(f, f"/equipos/{e.id}") + f"#conf-{c.id}", request, ("ok", texto))


@router.post("/configuraciones/{cid}/paso")
async def paso(cid: str, request: Request, s: Sesion = Depends(sesion)):
    if not (s.staff or s.externo):
        raise HTTPException(404)
    c, e = _conf_visible(s, cid)
    f = await request.form()
    try:
        it.marcar_paso(s.db, c, _int(f.get("indice"), -1), f.get("hecho") == "1", str(f.get("nota", "")) if "nota" in f else None, s.usuario)
    except it.ErrorIT as ex:
        return redirigir(_volver(f, f"/equipos/{e.id}"), request, ("peligro", str(ex)))
    s.db.commit()
    return redirigir(_volver(f, f"/equipos/{e.id}") + f"#conf-{c.id}", request)


# ---- Plantillas ----------------------------------------------------------------------------------------------

@router.get("/inventario/plantillas", response_class=HTMLResponse)
def plantillas_config(request: Request, editar: str = "", s: Sesion = Depends(gestion)):
    lista = s.db.execute(select(PlantillaConfig).where(PlantillaConfig.tenant_id == s.tid).order_by(PlantillaConfig.activa.desc(),
                                                                                                    PlantillaConfig.nombre)).scalars().all()
    empresas = s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, Empresa.activo.is_(True)).order_by(Empresa.nombre)).scalars().all()
    actual = next((p for p in lista if str(p.id) == editar), None)
    return plantillas.respuesta(request, "it/plantillas.html", _ctx_comun() | {
        "lista": lista, "empresas": empresas, "nombres_empresa": {e.id: e.nombre for e in empresas}, "actual": actual})


@router.post("/inventario/plantillas")
async def guardar_plantilla(request: Request, s: Sesion = Depends(gestion)):
    f = await request.form()
    pl = s.db.get(PlantillaConfig, _uuid(f.get("id"))) if f.get("id") else None
    if pl is not None and pl.tenant_id != s.tid:
        raise HTTPException(404)
    nombre = str(f.get("nombre", "")).strip()[:120]
    if not nombre:
        return redirigir("/inventario/plantillas", request, ("peligro", "Escribe el nombre"))
    try:
        pasos = it.leer_pasos(str(f.get("pasos", "")))
    except it.ErrorIT as ex:
        return redirigir("/inventario/plantillas" + (f"?editar={pl.id}" if pl else ""), request, ("peligro", str(ex)))
    if pl is None:
        pl = PlantillaConfig(tenant_id=s.tid, nombre=nombre)
        s.db.add(pl)
    tipo = str(f.get("tipo_equipo", ""))
    emp = _empresa(s, f.get("empresa_id"))
    pl.nombre, pl.pasos, pl.tipo_equipo, pl.empresa_id = nombre, pasos, tipo if tipo in TIPOS_EQUIPO else "", emp.id if emp else None
    pl.activa = f.get("activa", "1") == "1"
    s.db.flush()
    auditar(s, "plantilla_config_guardada", "plantilla", pl.id, nombre=nombre, pasos=len(pasos))
    s.db.commit()
    return redirigir("/inventario/plantillas", request, ("ok", f"Plantilla «{nombre}» guardada"))


# ---- Cambios de equipo ---------------------------------------------------------------------------------------

def _cambio(s: Sesion, cid) -> CambioEquipo:
    c = s.db.get(CambioEquipo, _uuid(cid))
    if c is None or c.tenant_id != s.tid:
        raise HTTPException(404, "Cambio no encontrado")
    # Lo ve quien ve alguno de los dos equipos.
    visibles = s.db.execute(select(Equipo.id).where(filtro_equipos(s), Equipo.id.in_([x for x in (c.equipo_sale_id, c.equipo_entra_id) if x]))).first()
    if visibles is None and s.rol not in ROLES_GESTION:
        raise HTTPException(404, "Cambio no encontrado")
    return c


@router.post("/cambios/nuevo")
async def nuevo_cambio(request: Request, s: Sesion = Depends(gestion)):
    f = await request.form()
    sale = equipo_visible(s, f.get("sale"))
    entra = equipo_visible(s, f.get("entra"))
    a = s.db.execute(select(Asistencia).where(filtro_asistencias(s), Asistencia.numero == _int(f.get("asistencia")))).scalar_one_or_none() if f.get("asistencia") else None
    try:
        c = it.crear_cambio(s.db, s.tenant, sale, entra, s.usuario, asistencia=a)
    except it.ErrorIT as ex:
        s.db.rollback()
        return redirigir(f"/equipos/{sale.id}", request, ("peligro", str(ex)))
    auditar(s, "cambio_equipo_creado", "cambio", c.id, sale=sale.numero_serie, entra=entra.numero_serie)
    s.db.commit()
    return redirigir(f"/cambios/{c.id}", request, ("ok", "Cambio de equipo abierto"))


@router.get("/cambios/{cid}", response_class=HTMLResponse)
def ficha_cambio(cid: str, request: Request, s: Sesion = Depends(sesion)):
    if not (s.staff or s.externo):
        raise HTTPException(404)
    c = _cambio(s, cid)
    sale = s.db.get(Equipo, c.equipo_sale_id) if c.equipo_sale_id else None
    entra = s.db.get(Equipo, c.equipo_entra_id) if c.equipo_entra_id else None
    a = s.db.get(Asistencia, c.asistencia_id) if c.asistencia_id else None
    asistencias = s.db.execute(select(Asistencia).where(filtro_asistencias(s), Asistencia.estado.in_(("propuesta", "aceptada", "en_curso", "devuelta")),
                                                        Asistencia.ticket_id.in_(select(Ticket.id).where(Ticket.empresa_id == c.empresa_id))))\
        .scalars().all() if s.rol in ROLES_GESTION and c.estado == "abierto" else []
    return plantillas.respuesta(request, "it/cambio.html", _ctx_comun() | {
        "c": c, "sale": sale, "entra": entra, "a": a, "empresa": s.db.get(Empresa, c.empresa_id),
        "contacto": s.db.get(Contacto, c.contacto_id) if c.contacto_id else None, "asistencias": asistencias,
        "puede": s.staff and c.estado == "abierto"})


@router.post("/cambios/{cid}/{paso}")
async def paso_cambio(cid: str, paso: str, request: Request, s: Sesion = Depends(personal)):
    c = _cambio(s, cid)
    f = await request.form()
    try:
        if paso == "datos":
            it.marcar_datos(s.db, c, str(f.get("nota", "")), s.usuario)
        elif paso == "entregado":
            it.marcar_entregado(s.db, c, s.usuario)
        elif paso == "borrado":
            it.registrar_borrado(s.db, c, str(f.get("metodo", "")), str(f.get("nota", "")), s.usuario)
        elif paso == "terminar":
            it.terminar_cambio(s.db, c, str(f.get("destino", "")), s.usuario)
        elif paso == "anular" and s.rol in ROLES_GESTION:
            it.anular_cambio(s.db, c, s.usuario)
        elif paso == "asistencia" and s.rol in ROLES_GESTION:
            a = s.db.execute(select(Asistencia).where(filtro_asistencias(s), Asistencia.numero == _int(f.get("asistencia")))).scalar_one_or_none()
            if a is None:
                raise it.ErrorIT("Elige la asistencia")
            c.asistencia_id = a.id
            for eid, papel in ((c.equipo_sale_id, "retirado"), (c.equipo_entra_id, "instalado")):
                e = s.db.get(Equipo, eid) if eid else None
                if e is not None:
                    it.vincular_asistencia(s.db, a, e, papel, s.usuario)
        else:
            raise HTTPException(404)
    except it.ErrorIT as ex:
        s.db.rollback()
        return redirigir(f"/cambios/{c.id}", request, ("peligro", str(ex)))
    auditar(s, f"cambio_equipo_{paso}", "cambio", c.id, metodo=c.borrado_metodo, destino=c.destino)
    s.db.commit()
    return redirigir(f"/cambios/{c.id}", request, ("ok", "Hecho"))


@router.get("/cambios/{cid}/borrado.pdf")
def pdf_borrado(cid: str, s: Sesion = Depends(personal)):
    c = _cambio(s, cid)
    if c.borrado_en is None:
        raise HTTPException(404, "El borrado aún no está registrado")
    pdf = it.pdf_borrado(s.db, s.tenant, c)
    auditar(s, "justificante_borrado_descargado", "cambio", c.id)
    s.db.commit()
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": 'attachment; filename="justificante_borrado.pdf"'})


# ---- Equipos en tickets y asistencias -------------------------------------------------------------------------

@router.post("/tickets/{numero}/equipos")
async def ticket_equipo(numero: int, request: Request, s: Sesion = Depends(personal)):
    t = s.db.execute(select(Ticket).where(filtro_tickets(s), Ticket.numero == numero)).scalar_one_or_none()
    if t is None or not puede_editar_ticket(s, t):
        raise HTTPException(404, "Ticket no encontrado")
    f = await request.form()
    e = s.db.get(Equipo, _uuid(f.get("equipo")))
    if e is None or e.tenant_id != s.tid or e.empresa_id != t.empresa_id:
        return redirigir(f"/tickets/{numero}", request, ("aviso", "Elige un equipo de este cliente"))
    if f.get("quitar") == "1":
        fila = s.db.execute(select(TicketEquipo).where(TicketEquipo.ticket_id == t.id, TicketEquipo.equipo_id == e.id)).scalar_one_or_none()
        if fila is not None:
            s.db.delete(fila)
        texto = "Equipo quitado del ticket"
    else:
        it.vincular_ticket(s.db, t, e, s.usuario)
        texto = "Equipo añadido al ticket"
    s.db.commit()
    return redirigir(f"/tickets/{numero}", request, ("ok", texto))


@router.post("/asistencias/{numero}/equipos")
async def asistencia_equipo(numero: int, request: Request, s: Sesion = Depends(sesion)):
    a = s.db.execute(select(Asistencia).where(filtro_asistencias(s), Asistencia.numero == numero)).scalar_one_or_none()
    if a is None:
        raise HTTPException(404, "Asistencia no encontrada")
    es_ejecutor = a.ejecutor_id == s.uid or (s.rol == "externo_responsable" and a.externa_id == s.usuario.externa_id)
    if not (es_ejecutor or s.rol in ("admin", "coordinador", "supervisor")):
        raise HTTPException(403, "Sin permiso")
    f = await request.form()
    t = s.db.get(Ticket, a.ticket_id)
    e = s.db.get(Equipo, _uuid(f.get("equipo"))) if f.get("equipo") else None
    if e is None and f.get("serie") and t is not None and t.empresa_id:
        e = it.serie_repetida(s.db, s.tid, t.empresa_id, str(f.get("serie")))
    if e is None or e.tenant_id != s.tid:
        return redirigir(f"/asistencias/{numero}", request, ("aviso", "No se encuentra ese equipo en el inventario del cliente"))
    try:
        if f.get("quitar") == "1":
            it.quitar_de_asistencia(s.db, a, e)
        else:
            it.vincular_asistencia(s.db, a, e, str(f.get("papel", "afectado")), s.usuario)
    except it.ErrorIT as ex:
        return redirigir(f"/asistencias/{numero}", request, ("peligro", str(ex)))
    auditar(s, "asistencia_equipo", "asistencia", a.numero, equipo=str(e.id), papel=str(f.get("papel", "")), quitar=f.get("quitar") == "1")
    s.db.commit()
    return redirigir(f"/asistencias/{numero}#equipos", request, ("ok", "Equipos actualizados"))


@router.post("/asistencias/{numero}/pedidos")
async def asistencia_pedido(numero: int, request: Request, s: Sesion = Depends(requiere("admin", "coordinador", "supervisor"))):
    a = s.db.execute(select(Asistencia).where(filtro_asistencias(s), Asistencia.numero == numero)).scalar_one_or_none()
    if a is None:
        raise HTTPException(404, "Asistencia no encontrada")
    f = await request.form()
    p = pedido_visible(s, _int(f.get("pedido")))
    t = s.db.get(Ticket, a.ticket_id)
    if t is None or t.empresa_id != p.empresa_id:
        return redirigir(f"/asistencias/{numero}", request, ("aviso", "El pedido es de otro cliente"))
    try:
        if f.get("quitar") == "1":
            it.desvincular_pedido(s.db, a, p)
        else:
            it.vincular_pedido(s.db, a, p)
    except it.ErrorIT as ex:
        return redirigir(f"/asistencias/{numero}", request, ("peligro", str(ex)))
    auditar(s, "asistencia_pedido", "asistencia", a.numero, pedido=p.numero, quitar=f.get("quitar") == "1")
    s.db.commit()
    return redirigir(f"/asistencias/{numero}#material", request, ("ok", "Material actualizado"))


# ================================================================ PEDIDOS ========================================

@router.get("/pedidos", response_class=HTMLResponse)
def pedidos(request: Request, estado: str = "", empresa: str = "", pagina: int = 1, s: Sesion = Depends(personal_o_admin)):
    from app.servicios import sedes
    cond = [filtro_pedidos(s), sedes.vista_departamento(s, Pedido.empresa_id)]
    if estado in ESTADOS_PEDIDO:
        cond.append(Pedido.estado == estado)
    elif estado == "todos":
        pass
    else:
        cond.append(Pedido.estado.in_(it.PENDIENTES))
    emp = _empresa(s, empresa)
    if emp is not None:
        cond.append(Pedido.empresa_id == emp.id)
    total = s.db.execute(select(func.count()).select_from(Pedido).where(*cond)).scalar()
    pagina = max(1, pagina)
    lista = s.db.execute(select(Pedido).where(*cond).order_by(Pedido.actualizado.desc()).offset((pagina - 1) * POR_PAGINA).limit(POR_PAGINA)).scalars().all()
    empresas = {e.id: e.nombre for e in s.db.execute(select(Empresa).where(Empresa.id.in_({p.empresa_id for p in lista}))).scalars()}
    cuenta = dict(s.db.execute(select(Pedido.estado, func.count()).where(filtro_pedidos(s), sedes.vista_departamento(s, Pedido.empresa_id))
                               .group_by(Pedido.estado)).all())
    lineas = {}
    for l in s.db.execute(select(LineaPedido).where(LineaPedido.pedido_id.in_([p.id for p in lista])).order_by(LineaPedido.orden)).scalars():
        lineas.setdefault(l.pedido_id, []).append(l)
    return plantillas.respuesta(request, "it/pedidos.html", _ctx_comun() | {
        "lista": lista, "total": total, "pagina": pagina, "por_pagina": POR_PAGINA, "empresas": empresas, "cuenta": cuenta,
        "estado": estado, "empresa": emp, "lineas": lineas, "url": f"/pedidos?estado={estado}&empresa={emp.id if emp else ''}&",
        "administra": gestiona_pedidos(s.rol)})


@router.get("/pedidos/nuevo", response_class=HTMLResponse)
def form_pedido(request: Request, ticket: int = 0, asistencia: int = 0, empresa: str = "", motivo: str = "", s: Sesion = Depends(personal)):
    t = s.db.execute(select(Ticket).where(filtro_tickets(s), Ticket.numero == ticket)).scalar_one_or_none() if ticket else None
    a = s.db.execute(select(Asistencia).where(filtro_asistencias(s), Asistencia.numero == asistencia)).scalar_one_or_none() if asistencia else None
    if a is not None and t is None:
        t = s.db.get(Ticket, a.ticket_id)
    emp = s.db.get(Empresa, t.empresa_id) if t is not None and t.empresa_id else _empresa(s, empresa)
    empresas = [] if emp else s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, Empresa.activo.is_(True)).order_by(Empresa.nombre)).scalars().all()
    if emp is None and not empresas:
        return redirigir("/pedidos", request, ("aviso", "Primero da de alta el cliente"))
    return plantillas.respuesta(request, "it/pedido_nuevo.html", _ctx_comun() | {
        "t": t, "a": a, "empresa": emp, "empresas": empresas, "contactos": _contactos_de(s, emp.id) if emp else [],
        "contacto_ticket": t.contacto_id if t else None, "motivo": motivo if motivo in MOTIVOS_PEDIDO else "material",
        "filas": range(6)})


@router.post("/pedidos/nuevo")
async def crear_pedido(request: Request, s: Sesion = Depends(personal)):
    f = await request.form()
    t = s.db.execute(select(Ticket).where(filtro_tickets(s), Ticket.numero == _int(f.get("ticket")))).scalar_one_or_none() if f.get("ticket") else None
    a = s.db.execute(select(Asistencia).where(filtro_asistencias(s), Asistencia.numero == _int(f.get("asistencia")))).scalar_one_or_none() if f.get("asistencia") else None
    emp = s.db.get(Empresa, t.empresa_id) if t is not None and t.empresa_id else _empresa(s, f.get("empresa_id"))
    if emp is None:
        return redirigir("/pedidos/nuevo", request, ("peligro", "Elige el cliente"))
    filas = list(zip(f.getlist("cantidad"), f.getlist("descripcion"), f.getlist("tipo_equipo")))
    try:
        lineas = it.leer_lineas(filas)
        p = it.crear_pedido(s.db, s.tenant, s.usuario, emp, contacto=_contacto(s, f.get("contacto_id"), emp.id), ticket=t,
                            motivo=str(f.get("motivo", "material")), descripcion=str(f.get("descripcion_general", "")), lineas=lineas,
                            asistencia=a if a is not None and s.rol in ("admin", "coordinador", "supervisor") and a.estado in ("propuesta", "aceptada", "devuelta") else None)
    except it.ErrorIT as ex:
        s.db.rollback()
        q = f"?ticket={t.numero}" if t else (f"?empresa={emp.id}")
        return redirigir(f"/pedidos/nuevo{q}", request, ("peligro", str(ex)))
    auditar(s, "pedido_solicitado", "pedido", p.numero, empresa=emp.nombre, lineas=len(lineas))
    s.db.commit()
    return redirigir(f"/pedidos/{p.numero}", request, ("ok", f"Pedido {p.numero} enviado a administración"))


@router.get("/pedidos/{numero}", response_class=HTMLResponse)
def ficha_pedido(numero: int, request: Request, s: Sesion = Depends(personal_o_admin)):
    p = pedido_visible(s, numero)
    lineas = it.lineas_de(s.db, p)
    t = s.db.get(Ticket, p.ticket_id) if p.ticket_id and s.staff else None
    if t is not None and s.db.execute(select(Ticket.id).where(filtro_tickets(s), Ticket.id == t.id)).first() is None:
        t = None
    asistencias = [a for a in it.asistencias_de(s.db, p)] if s.staff else []
    equipos = s.db.execute(select(Equipo).where(Equipo.pedido_id == p.id).order_by(Equipo.creado)).scalars().all() if s.staff else []
    solicitante = s.db.get(Usuario, p.solicitado_por_id) if p.solicitado_por_id else None
    contacto = s.db.get(Contacto, p.contacto_id) if p.contacto_id else None
    return plantillas.respuesta(request, "it/pedido.html", _ctx_comun() | {
        "p": p, "lineas": lineas, "t": t, "asistencias": asistencias, "equipos": equipos, "solicitante": solicitante,
        "contacto": contacto, "empresa": s.db.get(Empresa, p.empresa_id), "administra": gestiona_pedidos(s.rol),
        "recibe": s.staff and p.estado in ("aceptado", "pedido", "parcial"),
        "puede_cancelar": (gestiona_pedidos(s.rol) or s.rol in ROLES_GESTION or p.solicitado_por_id == s.uid)
                          and p.estado in ("solicitado", "presupuestado", "aceptado", "pedido")})


@router.post("/pedidos/{numero}/{accion}")
async def accion_pedido(numero: int, accion: str, request: Request, s: Sesion = Depends(personal_o_admin)):
    p = pedido_visible(s, numero)
    f = await request.form()
    administra = gestiona_pedidos(s.rol)
    try:
        if accion == "presupuesto" and administra:
            it.presupuestar(s.db, s.tenant, p, str(f.get("numero_presupuesto", "")), s.usuario)
            texto = "Presupuesto registrado"
        elif accion == "aceptar" and administra:
            cuando = local_a_utc(str(f.get("fecha", "")), "12:00", request) if f.get("fecha") else None
            it.aceptar(s.db, s.tenant, p, str(f.get("aceptado_por", "")), cuando, s.usuario, str(f.get("numero_presupuesto", "")))
            texto = "Aceptación registrada"
        elif accion == "rechazar" and administra:
            it.rechazar(s.db, s.tenant, p, str(f.get("motivo", "")), s.usuario)
            texto = "Rechazo registrado"
        elif accion == "pedir" and administra:
            entrega = None
            if f.get("entrega_prevista"):
                try:
                    entrega = date.fromisoformat(str(f.get("entrega_prevista")))
                except ValueError:
                    entrega = None
            it.pedir(s.db, s.tenant, p, str(f.get("proveedor", "")), str(f.get("numero_pedido", "")), entrega, s.usuario)
            texto = "Pedido al proveedor registrado"
        elif accion == "cancelar" and (administra or s.rol in ROLES_GESTION or p.solicitado_por_id == s.uid):
            it.cancelar(s.db, s.tenant, p, str(f.get("motivo", "")), s.usuario)
            texto = "Pedido cancelado"
        elif accion == "recibir" and s.staff:
            recepcion = {}
            for l in it.lineas_de(s.db, p):
                unidades = _int(f.get(f"unidades_{l.id}"), 0)
                series = [x for x in str(f.get(f"series_{l.id}", "")).replace(",", "\n").splitlines()]
                if unidades or any(x.strip() for x in series):
                    recepcion[str(l.id)] = (unidades, series)
            nuevos = it.recibir(s.db, s.tenant, p, recepcion, s.usuario)
            texto = "Recepción registrada" + (f": {len(nuevos)} equipos en el inventario" if nuevos else "")
        elif accion == "lineas" and s.staff and p.estado == "solicitado":
            filas = list(zip(f.getlist("cantidad"), f.getlist("descripcion"), f.getlist("tipo_equipo")))
            lineas = it.leer_lineas(filas)
            if not lineas:
                raise it.ErrorIT("Añade al menos una línea")
            for l in it.lineas_de(s.db, p):
                s.db.delete(l)
            s.db.flush()
            for i, (n, desc, tipo) in enumerate(lineas):
                s.db.add(LineaPedido(tenant_id=s.tid, pedido_id=p.id, orden=i, descripcion=desc, cantidad=n, tipo_equipo=tipo))
            p.descripcion = it.sin_secretos(str(f.get("descripcion_general", "")).strip()[:4000])
            texto = "Pedido actualizado"
        else:
            raise HTTPException(403, "No tienes permiso para esto")
    except it.ErrorIT as ex:
        s.db.rollback()
        return redirigir(f"/pedidos/{numero}", request, ("peligro", str(ex)))
    auditar(s, f"pedido_{accion}", "pedido", p.numero, estado=p.estado)
    s.db.commit()
    return redirigir(f"/pedidos/{numero}", request, ("ok", texto))


# ================================================================ PORTAL DEL CLIENTE =============================

cliente = requiere("cliente")


def _autorizado(s: Sesion) -> None:
    from app.permisos import puede_pedir
    if not puede_pedir(s):
        raise HTTPException(403, "Pedidos y equipos son para contactos autorizados: pídelo a tu empresa")


@router.get("/portal/pedidos", response_class=HTMLResponse)
def portal_pedidos(request: Request, s: Sesion = Depends(cliente)):
    _autorizado(s)
    lista = s.db.execute(select(Pedido).where(filtro_pedidos(s)).order_by(Pedido.creado.desc()).limit(200)).scalars().all()
    lineas = {}
    for l in s.db.execute(select(LineaPedido).where(LineaPedido.pedido_id.in_([p.id for p in lista])).order_by(LineaPedido.orden)).scalars():
        lineas.setdefault(l.pedido_id, []).append(l)
    abiertos = s.db.execute(select(Ticket).where(filtro_tickets(s), Ticket.estado.in_(ABIERTOS_T))
                            .order_by(Ticket.numero.desc()).limit(50)).scalars().all()
    return plantillas.respuesta(request, "portal/pedidos.html", {"lista": lista, "lineas": lineas, "NOMBRES": it.NOMBRES_PORTAL,
                                                                "abiertos": abiertos})


@router.post("/portal/pedidos/nuevo")
async def portal_pedir(request: Request, s: Sesion = Depends(cliente)):
    """Contacto autorizado o directivo: pide material. Va a administración para presupuestar."""
    _autorizado(s)
    f = await request.form()
    empresa = s.db.get(Empresa, s.contacto.empresa_id) if s.contacto.empresa_id else None
    if empresa is None:
        return redirigir("/portal/pedidos", request, ("peligro", "Tu contacto no tiene empresa asignada: avisa al soporte"))
    # «2 x Ratón» → (2, «Ratón»); sin cantidad, 1. El filtro de secretos y los límites, los de siempre (it.leer_lineas).
    filas = []
    for fila in str(f.get("lineas", "")).splitlines():
        fila = fila.strip()
        if fila:
            m = re.match(r"^(\d{1,3})\s*[x×*]?\s+(.+)$", fila, re.I)
            filas.append((m.group(1), m.group(2), "") if m else ("1", fila, ""))
    ticket = None
    if str(f.get("ticket", "")).isdigit():
        ticket = s.db.execute(select(Ticket).where(filtro_tickets(s), Ticket.numero == int(f["ticket"]))).scalar_one_or_none()
    try:
        lineas = it.leer_lineas(filas)
        if not lineas:
            raise it.ErrorIT("Escribe al menos un artículo")
        p = it.crear_pedido(s.db, s.tenant, s.usuario, empresa, contacto=s.contacto, ticket=ticket, motivo="material",
                            descripcion=str(f.get("descripcion", ""))[:400], lineas=lineas)
    except it.ErrorIT as e:
        return redirigir("/portal/pedidos", request, ("peligro", str(e)))
    auditar(s, "pedido_solicitado_portal", "pedido", p.numero)
    s.db.commit()
    return redirigir("/portal/pedidos", request, ("ok", f"Pedido {p.numero} enviado: te enviaremos el presupuesto"))


@router.post("/portal/pedidos/{numero}/{decision}")
async def portal_decidir(numero: int, decision: str, request: Request, s: Sesion = Depends(cliente)):
    """Aprobar o no el presupuesto desde el portal (contacto autorizado o directivo)."""
    _autorizado(s)
    if decision not in ("aceptar", "rechazar"):
        raise HTTPException(404)
    p = s.db.execute(select(Pedido).where(filtro_pedidos(s), Pedido.numero == numero)).scalar_one_or_none()
    if p is None:
        raise HTTPException(404, "Pedido no encontrado")
    f = await request.form()
    try:
        if decision == "aceptar":
            it.aceptar(s.db, s.tenant, p, f"{s.contacto.nombre} (portal)", None, s.usuario)
        else:
            it.rechazar(s.db, s.tenant, p, str(f.get("motivo", "")) or "No aprobado desde el portal", s.usuario)
    except it.ErrorIT as e:
        return redirigir("/portal/pedidos", request, ("aviso", str(e)))
    auditar(s, "pedido_" + ("aceptado" if decision == "aceptar" else "rechazado") + "_portal", "pedido", p.numero)
    s.db.commit()
    return redirigir("/portal/pedidos", request, ("ok", f"Pedido {p.numero} " + ("aprobado" if decision == "aceptar" else "no aprobado")))


@router.get("/portal/equipos", response_class=HTMLResponse)
def portal_equipos(request: Request, s: Sesion = Depends(cliente)):
    _autorizado(s)
    lista = s.db.execute(select(Equipo).where(filtro_equipos(s), Equipo.estado != "retirado").order_by(Equipo.tipo, Equipo.modelo).limit(500)).scalars().all()
    personas = {c.id: c for c in s.db.execute(select(Contacto).where(Contacto.id.in_({e.contacto_id for e in lista if e.contacto_id}))).scalars()}
    return plantillas.respuesta(request, "portal/equipos.html", _ctx_comun() | {"lista": lista, "personas": personas, "hoy": date.today()})


# Para los listados de pedidos en otras páginas (ticket, asistencia, empresa).
def pedidos_de_ticket(s: Sesion, t: Ticket) -> list[Pedido]:
    return s.db.execute(select(Pedido).where(filtro_pedidos(s), Pedido.ticket_id == t.id).order_by(Pedido.numero.desc())).scalars().all()


def contexto_asistencia(s: Sesion, a: Asistencia, t: Ticket | None) -> dict:
    """Material y equipos para la ficha de la asistencia."""
    ids = select(AsistenciaPedido.pedido_id).where(AsistenciaPedido.asistencia_id == a.id)
    pedidos_a = s.db.execute(select(Pedido).where(Pedido.id.in_(ids)).order_by(Pedido.numero)).scalars().all()
    equipos_a = it.equipos_de_asistencia(s.db, a)
    coordina = s.rol in ("admin", "coordinador", "supervisor")
    libres = []
    if coordina and t is not None and t.empresa_id and a.estado in ("propuesta", "aceptada", "devuelta"):
        ya = {p.id for p in pedidos_a}
        libres = [p for p in s.db.execute(select(Pedido).where(filtro_pedidos(s), Pedido.empresa_id == t.empresa_id,
                                                                  Pedido.estado.in_(it.PENDIENTES + ("recibido",))).order_by(Pedido.numero.desc()).limit(30)).scalars()
                  if p.id not in ya]
    del_cliente = []
    if t is not None and t.empresa_id and a.estado in ("propuesta", "aceptada", "en_curso", "devuelta"):
        ya_e = {e.id for _, e in equipos_a}
        del_cliente = [e for e in s.db.execute(select(Equipo).where(Equipo.tenant_id == s.tid, Equipo.empresa_id == t.empresa_id,
                                                                     Equipo.estado != "retirado").order_by(Equipo.tipo, Equipo.modelo).limit(300)).scalars()
                       if e.id not in ya_e]
    return {"pedidos_a": pedidos_a, "equipos_a": equipos_a, "pedidos_libres": libres, "equipos_cliente": del_cliente,
            "espera": it.espera([p for p in pedidos_a if p.estado in it.PENDIENTES]), "ESTADOS_PED": ESTADOS_PEDIDO,
            "PAPELES": PAPELES_EQUIPO, "nombre_equipo": it.nombre_equipo}
