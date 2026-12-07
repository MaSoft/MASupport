"""Empresas cliente, contactos (acceso al portal, exportar y suprimir datos) y bandeja «Por revisar».

En IT interno (Tenant.tipo) son departamentos, sedes opcionales y empleados: mismas tablas (app/vocabulario.py)."""

from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import delete, func, or_, select

from app.contexto import Sesion, requiere, sesion
from app.modelos import (
    PRIORIDADES, Adjunto, CodigoRecuperacion, Contacto, CorreoPendiente, Empresa, PoliticaSla, Sede, Ticket, Usuario,
)
from app import vocabulario
from app.rutas.acceso import enviar_invitacion
from app.seguridad.sesiones import verificar_csrf
from app.servicios import rgpd, tiempo
from app.servicios import tickets as svc
from app.servicios.auditoria import auditar
from app.web import plantillas, redirigir

router = APIRouter(dependencies=[Depends(verificar_csrf)])
gestion = requiere("admin", "coordinador")


def _uuid(v) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None


def _empresa(s: Sesion, empresa_id: str) -> Empresa:
    from app.servicios import sedes as sedes_svc
    e = s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, Empresa.id == _uuid(empresa_id),
                                           sedes_svc.ambito_empresa(s))).scalar_one_or_none()
    if e is None:
        raise HTTPException(404, vocabulario.de(s.tenant).empresa_no_encontrada)
    return e


def _contacto(s: Sesion, contacto_id: str) -> Contacto:
    from app.servicios import sedes as sedes_svc
    c = s.db.execute(select(Contacto).where(Contacto.tenant_id == s.tid, Contacto.id == _uuid(contacto_id),
                                            sedes_svc.ambito_departamento(s, Contacto.empresa_id))).scalar_one_or_none()
    if c is None or c.bloqueado_en is not None:
        raise HTTPException(404, vocabulario.de(s.tenant).contacto_no_encontrado)
    return c


def _entero(v, defecto=0) -> int:
    try:
        return max(0, int(str(v).strip() or defecto))
    except ValueError:
        return defecto



# ---- Empresas ---------------------------------------------------------------------------------------------------

@router.get("/empresas", response_class=HTMLResponse)
def empresas(request: Request, q: str = "", s: Sesion = Depends(gestion)):
    from app.servicios import sedes as sedes_svc
    cond = [Empresa.tenant_id == s.tid, sedes_svc.ambito_empresa(s), sedes_svc.vista_empresa(s)]
    if q.strip():
        patron = f"%{q.strip()[:60]}%"
        cond.append(or_(Empresa.nombre.ilike(patron), Empresa.nif.ilike(patron), Empresa.dominios_correo.ilike(patron)))
    lista = s.db.execute(select(Empresa).where(*cond).order_by(Empresa.activo.desc(), Empresa.nombre)).scalars().all()
    abiertos = dict(s.db.execute(select(Ticket.empresa_id, func.count()).where(Ticket.tenant_id == s.tid, Ticket.estado.in_(svc.ABIERTOS))
                                 .group_by(Ticket.empresa_id)).all())
    contactos = dict(s.db.execute(select(Contacto.empresa_id, func.count()).where(Contacto.tenant_id == s.tid, Contacto.bloqueado_en.is_(None))
                                  .group_by(Contacto.empresa_id)).all())
    sedes = _sedes(s, todas=True)
    amb = sedes_svc.ambito(s)
    return plantillas.respuesta(request, "clientes/empresas.html", {"empresas": lista, "abiertos": abiertos, "contactos": contactos, "q": q,
                                                                    "sedes": [x for x in sedes if amb is None or x.id in amb],
                                                                    "sede_de": {x.id: x.nombre for x in sedes},
                                                                    "resumen_sedes": sedes_svc.resumen(s) if sedes else {},
                                                                    "gestiona_sedes": s.rol == "admin" or amb is None})


@router.get("/empresas/nueva", response_class=HTMLResponse)
def form_empresa_nueva(request: Request, s: Sesion = Depends(gestion)):
    return plantillas.respuesta(request, "clientes/empresa_form.html", {"e": None, "slas": _slas(s), "sedes": _sedes(s)})


def _sedes(s: Sesion, todas: bool = False) -> list[Sede]:
    """Sedes de la empresa (IT interno con sedes activadas); vacío en cualquier otro caso."""
    if not vocabulario.sedes_activas(s.tenant):
        return []
    cond = [Sede.tenant_id == s.tid] + ([] if todas else [Sede.activa.is_(True)])
    return s.db.execute(select(Sede).where(*cond).order_by(Sede.activa.desc(), Sede.nombre)).scalars().all()


def _slas(s: Sesion):
    return s.db.execute(select(PoliticaSla).where(PoliticaSla.tenant_id == s.tid).order_by(PoliticaSla.nombre)).scalars().all()


def _rellenar_empresa(s: Sesion, e: Empresa, f) -> str | None:
    nombre = str(f.get("nombre", "")).strip()[:160]
    if not nombre:
        return "Escribe el nombre"
    e.nombre = nombre
    it_interno = vocabulario.es_it(s.tenant)
    if not it_interno:  # un departamento no tiene NIF ni dominios de correo propios (todos comparten el de la empresa)
        e.nif = str(f.get("nif", "")).strip().upper()[:20]
        dominios = [d.strip().lower().lstrip("@") for d in str(f.get("dominios_correo", "")).replace(";", ",").split(",") if d.strip()]
        e.dominios_correo = ",".join(dict.fromkeys(dominios))[:500]
    if vocabulario.sedes_activas(s.tenant):
        sede = _uuid(f.get("sede_id"))
        e.sede_id = sede if sede and s.db.execute(select(Sede.id).where(Sede.tenant_id == s.tid, Sede.id == sede)).first() else None
    e.direccion = str(f.get("direccion", "")).strip()[:300]
    e.telefono = str(f.get("telefono", "")).strip()[:40]
    e.notas = str(f.get("notas", "")).strip()[:5000]
    sla = _uuid(f.get("sla_id"))
    e.sla_id = sla if sla and s.db.get(PoliticaSla, sla) else None
    p = str(f.get("prioridad_minima", ""))
    e.prioridad_minima = p if p in PRIORIDADES else ""
    if not it_interno:  # bolsa de horas, mínimo y redondeo: solo para clientes (en IT interno no se ven)
        e.bolsa_minutos = _entero(f.get("bolsa_horas", 0)) * 60
        e.bolsa_periodo = str(f.get("bolsa_periodo", "mensual")) if f.get("bolsa_periodo") in ("mensual", "anual", "total") else "mensual"
        e.minimo_facturable = _entero(f.get("minimo_facturable", 0))
        e.redondeo_minutos = _entero(f.get("redondeo_minutos", 0))
    e.activo = f.get("activo", "1") == "1"
    return None


@router.post("/empresas/nueva")
async def crear_empresa(request: Request, s: Sesion = Depends(gestion)):
    f = await request.form()
    from app.servicios import plan
    try:
        plan.comprobar_empresas(s.db, s.tenant)
    except plan.LimitePlan as e:
        return redirigir("/empresas", request, ("aviso", str(e)))
    e = Empresa(tenant_id=s.tid, nombre="")
    error = _rellenar_empresa(s, e, f)
    if error:
        return redirigir("/empresas/nueva", request, ("peligro", error))
    s.db.add(e)
    s.db.flush()
    auditar(s, "empresa_creada", "empresa", e.id, nombre=e.nombre)
    s.db.commit()
    return redirigir(f"/empresas/{e.id}", request, ("ok", vocabulario.de(s.tenant).empresa_creada))


@router.get("/empresas/{empresa_id}", response_class=HTMLResponse)
def ficha_empresa(empresa_id: str, request: Request, s: Sesion = Depends(gestion)):
    e = _empresa(s, empresa_id)
    contactos = s.db.execute(select(Contacto).where(Contacto.tenant_id == s.tid, Contacto.empresa_id == e.id, Contacto.bloqueado_en.is_(None))
                             .order_by(Contacto.nombre)).scalars().all()
    con_portal = {u.contacto_id: u for u in s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.contacto_id.in_([c.id for c in contactos]))).scalars()}
    tickets = s.db.execute(select(Ticket).where(Ticket.tenant_id == s.tid, Ticket.empresa_id == e.id).order_by(Ticket.actualizado.desc()).limit(15)).scalars().all()
    bolsa = tiempo.consumo_bolsa(s.db, s.tenant, e) if e.bolsa_minutos and not vocabulario.es_it(s.tenant) else None
    from app.servicios import intune
    cfg = intune.configuracion(e)
    return plantillas.respuesta(request, "clientes/empresa.html", {"e": e, "contactos": contactos, "con_portal": con_portal,
                                                                   "tickets": tickets, "bolsa": bolsa, "slas": _slas(s), "sedes": _sedes(s),
                                                                   "intune": {"inquilino": cfg.get("entra_tenant_id", ""), "aplicacion": cfg.get("client_id", ""),
                                                                              "con_secreto": bool(cfg.get("client_secret"))}})


@router.post("/empresas/{empresa_id}/intune")
async def intune_empresa(empresa_id: str, request: Request, s: Sesion = Depends(gestion)):
    """Conexión con el Intune del cliente (guardar, importar ahora o quitar)."""
    from app.servicios import intune
    e = _empresa(s, empresa_id)
    f = await request.form()
    accion = str(f.get("accion", ""))
    destino = f"/empresas/{e.id}#intune"
    try:
        if accion == "guardar":
            intune.guardar_configuracion(e, str(f.get("inquilino", "")), str(f.get("aplicacion", "")), str(f.get("secreto", "")))
            auditar(s, "intune_configurado", "empresa", e.id)
            aviso = ("ok", "Conexión con Intune guardada")
        elif accion == "importar":
            c = intune.importar(s.db, s.tenant, e, s.usuario)
            auditar(s, "intune_importado", "empresa", e.id, **c)
            aviso = ("ok", f"Intune: {c['total']} dispositivos, {c['nuevos']} nuevos y {c['actualizados']} actualizados")
        elif accion == "quitar":
            e.intune_cifrado = ""
            auditar(s, "intune_quitado", "empresa", e.id)
            aviso = ("ok", "Conexión con Intune quitada (los equipos importados se quedan)")
        else:
            raise HTTPException(404)
    except intune.ErrorIntune as err:
        s.db.rollback()
        return redirigir(destino, request, ("peligro", str(err)))
    s.db.commit()
    return redirigir(destino, request, aviso)


@router.post("/empresas/{empresa_id}")
async def guardar_empresa(empresa_id: str, request: Request, s: Sesion = Depends(gestion)):
    e = _empresa(s, empresa_id)
    f = await request.form()
    sede_antes = e.sede_id
    error = _rellenar_empresa(s, e, f)
    if error:
        return redirigir(f"/empresas/{e.id}", request, ("peligro", error))
    movidos = ""
    if e.sede_id != sede_antes:  # 0.23.0: sus tickets abiertos y sus equipos van con él a la sede nueva
        from app.servicios import sedes as sedes_svc
        s.db.flush()
        t, q = sedes_svc.mover_departamento(s.db, e, sede_antes)
        movidos = f". Pasan a la sede nueva {t} {'ticket abierto' if t == 1 else 'tickets abiertos'} y {q} {'equipo' if q == 1 else 'equipos'}"
        auditar(s, "departamento_cambia_sede", "empresa", e.id, antes=str(sede_antes or ""), despues=str(e.sede_id or ""), tickets=t, equipos=q)
    auditar(s, "empresa_modificada", "empresa", e.id)
    s.db.commit()
    return redirigir(f"/empresas/{e.id}", request, ("ok", "Guardado" + movidos))


# ---- Sedes (IT interno, opcional) ------------------------------------------------------------------------------

@router.post("/sedes")
async def guardar_sede(request: Request, s: Sesion = Depends(gestion)):
    """Crea o cambia una sede (con «id»), o la da de baja/alta («accion=activa»). Una sede de baja no se ofrece al
    elegir la de un departamento, pero los que ya la tienen la conservan."""
    if not vocabulario.sedes_activas(s.tenant):
        raise HTTPException(404)
    from app.servicios import sedes as sedes_svc
    if s.rol != "admin" and sedes_svc.ambito(s) is not None:
        raise HTTPException(403, "Las sedes las cambia el administrador")
    f = await request.form()
    sid = _uuid(f.get("id"))
    sede = s.db.execute(select(Sede).where(Sede.tenant_id == s.tid, Sede.id == sid)).scalar_one_or_none() if sid else None
    if sid and sede is None:
        raise HTTPException(404, "Sede no encontrada")
    if sede is not None and f.get("accion") == "activa":
        sede.activa = not sede.activa
        auditar(s, "sede_" + ("activada" if sede.activa else "baja"), "sede", sede.id)
        s.db.commit()
        return redirigir("/empresas#sedes", request, ("ok", "Sede activada" if sede.activa else "Sede dada de baja"))
    nombre = str(f.get("nombre", "")).strip()[:160]
    if not nombre:
        return redirigir("/empresas#sedes", request, ("peligro", "Escribe el nombre de la sede"))
    cond = [Sede.tenant_id == s.tid, func.lower(Sede.nombre) == nombre.lower()]
    if sede is not None:
        cond.append(Sede.id != sede.id)
    if s.db.execute(select(Sede.id).where(*cond)).first():
        return redirigir("/empresas#sedes", request, ("aviso", "Ya hay una sede con ese nombre"))
    if sede is None:
        sede = Sede(tenant_id=s.tid, nombre=nombre)
        s.db.add(sede)
    sede.nombre = nombre
    sede.direccion = str(f.get("direccion", "")).strip()[:300]
    sede.telefono = str(f.get("telefono", "")).strip()[:40]
    s.db.flush()
    auditar(s, "sede_guardada", "sede", sede.id, nombre=nombre)
    s.db.commit()
    return redirigir("/empresas#sedes", request, ("ok", "Sede guardada"))


@router.get("/sedes/{sede_id}", response_class=HTMLResponse)
def ficha_sede(sede_id: str, request: Request, s: Sesion = Depends(gestion)):
    """Ficha de una sede (0.23.0): sus departamentos, quién la atiende, sus equipos y sus tickets abiertos."""
    from app.modelos import Equipo, UsuarioSede
    from app.permisos import ROLES_EQUIPO
    from app.servicios import sedes as sedes_svc
    if not vocabulario.sedes_activas(s.tenant):
        raise HTTPException(404)
    sede = s.db.execute(select(Sede).where(Sede.tenant_id == s.tid, Sede.id == _uuid(sede_id))).scalar_one_or_none()
    amb = sedes_svc.ambito(s)
    if sede is None or (amb is not None and sede.id not in amb):
        raise HTTPException(404, "Sede no encontrada")
    deps = s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, Empresa.sede_id == sede.id).order_by(Empresa.activo.desc(), Empresa.nombre)).scalars().all()
    abiertos = dict(s.db.execute(select(Ticket.empresa_id, func.count()).where(Ticket.tenant_id == s.tid, Ticket.sede_id == sede.id,
                                                                              Ticket.estado.in_(svc.ABIERTOS)).group_by(Ticket.empresa_id)).all())
    equipos_dep = dict(s.db.execute(select(Equipo.empresa_id, func.count()).where(Equipo.tenant_id == s.tid, Equipo.sede_id == sede.id,
                                                                                 Equipo.estado != "retirado").group_by(Equipo.empresa_id)).all())
    empleados = dict(s.db.execute(select(Contacto.empresa_id, func.count()).where(Contacto.tenant_id == s.tid, Contacto.bloqueado_en.is_(None),
                                                                                 Contacto.empresa_id.in_([d.id for d in deps])).group_by(Contacto.empresa_id)).all()) if deps else {}
    por_estado = dict(s.db.execute(select(Equipo.estado, func.count()).where(Equipo.tenant_id == s.tid, Equipo.sede_id == sede.id)
                                   .group_by(Equipo.estado)).all())
    tickets = s.db.execute(select(Ticket).where(Ticket.tenant_id == s.tid, Ticket.sede_id == sede.id, Ticket.estado.in_(svc.ABIERTOS))
                           .order_by(Ticket.actualizado.desc()).limit(15)).scalars().all()
    equipo = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.activo.is_(True), Usuario.rol.in_(ROLES_EQUIPO))
                          .order_by(Usuario.nombre)).scalars().all()
    sedes_de = sedes_svc.de_personas(s.db, s.tid)
    asignadas = {uid for uid, lista in sedes_de.items() if sede.id in lista}
    from app.modelos import ESTADOS_EQUIPO
    from app.permisos import NOMBRES_ROL
    return plantillas.respuesta(request, "clientes/sede.html", {
        "sede": sede, "deps": deps, "abiertos": abiertos, "equipos_dep": equipos_dep, "empleados": empleados,
        "por_estado": por_estado, "ESTADOS_EQ": ESTADOS_EQUIPO, "tickets": tickets, "NOMBRES_ROL": NOMBRES_ROL,
        "asignadas": [u for u in equipo if u.id in asignadas],
        "todas": [u for u in equipo if u.id not in sedes_de and u.rol in sedes_svc.ROLES_CON_SEDE],
        "candidatas": [u for u in equipo if u.rol in sedes_svc.ROLES_CON_SEDE],
        "admins": [u for u in equipo if u.rol == "admin"], "puede_asignar": s.rol == "admin",
        "es_vista": sedes_svc.vista(s) == sede.id})


@router.post("/sedes/{sede_id}/equipo")
async def equipo_de_sede(sede_id: str, request: Request, s: Sesion = Depends(requiere("admin"))):
    """Quién atiende la sede: añade o quita esta sede a las personas marcadas (sus otras sedes no se tocan)."""
    from app.modelos import UsuarioSede
    from app.servicios import sedes as sedes_svc
    if not vocabulario.sedes_activas(s.tenant):
        raise HTTPException(404)
    sede = s.db.execute(select(Sede).where(Sede.tenant_id == s.tid, Sede.id == _uuid(sede_id))).scalar_one_or_none()
    if sede is None:
        raise HTTPException(404, "Sede no encontrada")
    f = await request.form()
    marcadas = {_uuid(x) for x in f.getlist("personas")} - {None}
    validas = {u.id for u in s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.rol.in_(sedes_svc.ROLES_CON_SEDE))).scalars()}
    marcadas &= validas
    actuales = set(s.db.execute(select(UsuarioSede.usuario_id).where(UsuarioSede.tenant_id == s.tid, UsuarioSede.sede_id == sede.id)).scalars())
    for uid in marcadas - actuales:
        s.db.add(UsuarioSede(tenant_id=s.tid, usuario_id=uid, sede_id=sede.id))
    quitar = (actuales - marcadas) & validas
    if quitar:
        s.db.execute(delete(UsuarioSede).where(UsuarioSede.tenant_id == s.tid, UsuarioSede.sede_id == sede.id, UsuarioSede.usuario_id.in_(quitar)))
    auditar(s, "sede_equipo_cambiado", "sede", sede.id, entran=len(marcadas - actuales), salen=len(quitar))
    s.db.commit()
    return redirigir(f"/sedes/{sede.id}", request, ("ok", "Equipo de la sede guardado"))


@router.post("/sede-activa")
async def sede_activa(request: Request, s: Sesion = Depends(sesion)):
    """Selector de sede de la cabecera (IT interno con sedes, 0.23.0): se guarda en sus preferencias y filtra los listados."""
    from app.servicios import sedes as sedes_svc
    f = await request.form()
    volver = str(f.get("volver", "/inicio"))
    if not volver.startswith("/") or volver.startswith("//") or "\\" in volver:
        volver = "/inicio"
    if not vocabulario.sedes_activas(s.tenant) or s.cliente or s.externo:
        return redirigir(volver, request)
    if not sedes_svc.elegir(s, _uuid(f.get("sede"))):
        return redirigir(volver, request, ("aviso", "Esa sede no es de las tuyas"))
    s.db.commit()
    # La página vuelve a la primera hoja: el número de resultados cambia con la sede.
    from urllib.parse import parse_qsl, urlencode, urlsplit
    partes = urlsplit(volver)
    consulta = [(k, v) for k, v in parse_qsl(partes.query, keep_blank_values=True) if k != "pagina"]
    return redirigir(partes.path + ("?" + urlencode(consulta) if consulta else ""), request)


# ---- Contactos ------------------------------------------------------------------------------------------------

@router.get("/contactos", response_class=HTMLResponse)
def contactos(request: Request, q: str = "", empresa: str = "", s: Sesion = Depends(gestion)):
    """Contactos con búsqueda y filtro por empresa (también desde el número de contactos de Empresas; 21/10/2026)."""
    from app.servicios import sedes as sedes_svc
    base = [Contacto.tenant_id == s.tid, Contacto.bloqueado_en.is_(None), sedes_svc.ambito_departamento(s, Contacto.empresa_id),
            sedes_svc.vista_departamento(s, Contacto.empresa_id)]
    cond = list(base)
    if q.strip():
        patron = f"%{q.strip()[:60]}%"
        cond.append(or_(Contacto.nombre.ilike(patron), Contacto.email.ilike(patron), Contacto.telefono.ilike(patron)))
    empresa_id = _uuid(empresa)
    if empresa == "sin":
        cond.append(Contacto.empresa_id.is_(None))
    elif empresa_id:
        cond.append(Contacto.empresa_id == empresa_id)
    lista = s.db.execute(select(Contacto).where(*cond).order_by(Contacto.nombre).limit(500)).scalars().all()
    empresas = {e.id: e for e in s.db.execute(select(Empresa).where(Empresa.id.in_({c.empresa_id for c in lista if c.empresa_id}))).scalars()}
    portal = set(s.db.execute(select(Usuario.contacto_id).where(Usuario.tenant_id == s.tid, Usuario.activo.is_(True), Usuario.contacto_id.is_not(None))).scalars())
    todas = s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, Empresa.activo.is_(True)).order_by(Empresa.nombre)).scalars().all()
    # Árbol del filtro: cada empresa con su número de contactos (las de baja, solo si tienen alguno).
    cuenta = dict(s.db.execute(select(Contacto.empresa_id, func.count()).where(*base).group_by(Contacto.empresa_id)).all())
    filtro = [e for e in s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, sedes_svc.ambito_empresa(s), sedes_svc.vista_empresa(s))
                                      .order_by(Empresa.nombre)).scalars() if e.activo or cuenta.get(e.id)]
    elegida = next((e for e in filtro if e.id == empresa_id), None)
    return plantillas.respuesta(request, "clientes/contactos.html", {
        "contactos": lista, "empresas": empresas, "portal": portal, "q": q, "todas": todas, "filtro_empresas": filtro, "cuenta": cuenta,
        "sin_empresa": cuenta.get(None, 0), "f_empresa": "sin" if empresa == "sin" else (str(elegida.id) if elegida else ""), "elegida": elegida})


@router.post("/contactos/nuevo")
async def crear_contacto(request: Request, s: Sesion = Depends(gestion)):
    f = await request.form()
    nombre = str(f.get("nombre", "")).strip()[:120]
    if not nombre:
        return redirigir("/contactos", request, ("peligro", "Escribe el nombre"))
    empresa_id = _uuid(f.get("empresa_id"))
    c = Contacto(tenant_id=s.tid, nombre=nombre, email=str(f.get("email", "")).strip().lower()[:254],
                 telefono=str(f.get("telefono", "")).strip()[:40], cargo=str(f.get("cargo", "")).strip()[:80],
                 empresa_id=empresa_id if empresa_id and s.db.get(Empresa, empresa_id) else None)
    s.db.add(c)
    s.db.flush()
    auditar(s, "contacto_creado", "contacto", c.id)
    s.db.commit()
    destino = str(f.get("volver", ""))
    return redirigir(destino if destino.startswith("/empresas/") else f"/contactos/{c.id}", request, ("ok", vocabulario.de(s.tenant).contacto_creado))


@router.get("/contactos/{contacto_id}", response_class=HTMLResponse)
def ficha_contacto(contacto_id: str, request: Request, s: Sesion = Depends(gestion)):
    c = _contacto(s, contacto_id)
    usuario = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.contacto_id == c.id)).scalar_one_or_none()
    tickets = s.db.execute(select(Ticket).where(Ticket.tenant_id == s.tid, Ticket.contacto_id == c.id).order_by(Ticket.actualizado.desc()).limit(20)).scalars().all()
    todas = s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid).order_by(Empresa.nombre)).scalars().all()
    extra = {}
    if vocabulario.es_it(s.tenant):
        # IT interno (0.24.0): su inventario (equipos que usa) y sus cuentas, en su ficha.
        from app.modelos import ESTADOS_CUENTA, ESTADOS_EQUIPO, TIPOS_CUENTA, TIPOS_EQUIPO, Credencial, Cuenta, Equipo
        cuentas = s.db.execute(select(Cuenta).where(Cuenta.tenant_id == s.tid, Cuenta.contacto_id == c.id).order_by(Cuenta.servicio)).scalars().all()
        sus_equipos = s.db.execute(select(Equipo).where(Equipo.tenant_id == s.tid, Equipo.contacto_id == c.id, Equipo.estado != "retirado")
                                   .order_by(Equipo.tipo, Equipo.modelo)).scalars().all()
        extra = {"equipos": sus_equipos,
                 # 0.26.0: equipos con accesos guardados en la bóveda (candado junto a cada uno).
                 "eq_con_clave": set(s.db.execute(select(Credencial.equipo_id).where(Credencial.tenant_id == s.tid, Credencial.equipo_id.in_(
                     [x.id for x in sus_equipos]))).scalars()) if sus_equipos else set(),
                 "cuentas": cuentas, "TIPOS_EQ": TIPOS_EQUIPO, "ESTADOS_EQ": ESTADOS_EQUIPO, "TIPOS_CU": TIPOS_CUENTA, "ESTADOS_CU": ESTADOS_CUENTA,
                 "con_clave": set(s.db.execute(select(Credencial.cuenta_id).where(Credencial.tenant_id == s.tid,
                                                                                 Credencial.cuenta_id.in_([x.id for x in cuentas]))).scalars()) if cuentas else set(),
                 "boveda": s.rol == "admin" or bool(s.usuario.acceso_boveda)}
    return plantillas.respuesta(request, "clientes/contacto.html", {"c": c, "usuario": usuario, "tickets": tickets, "todas": todas} | extra)


@router.post("/contactos/{contacto_id}")
async def guardar_contacto(contacto_id: str, request: Request, s: Sesion = Depends(gestion)):
    c = _contacto(s, contacto_id)
    f = await request.form()
    nombre = str(f.get("nombre", "")).strip()[:120]
    if not nombre:
        return redirigir(f"/contactos/{c.id}", request, ("peligro", "Escribe el nombre"))
    c.nombre = nombre
    nuevo_email = str(f.get("email", "")).strip().lower()[:254]
    c.telefono = str(f.get("telefono", "")).strip()[:40]
    c.cargo = str(f.get("cargo", "")).strip()[:80]
    empresa_id = _uuid(f.get("empresa_id"))
    c.empresa_id = empresa_id if empresa_id and s.db.get(Empresa, empresa_id) else None
    c.ve_tickets_empresa = f.get("ve_tickets_empresa") == "1"
    c.recibe_informes = f.get("recibe_informes") == "1"
    from app.modelos import NIVELES_CONTACTO
    nivel = str(f.get("nivel", c.nivel))
    if nivel in NIVELES_CONTACTO and nivel != c.nivel:
        auditar(s, "contacto_nivel", "contacto", c.id, antes=c.nivel, despues=nivel)
        c.nivel = nivel
    usuario = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.contacto_id == c.id)).scalar_one_or_none()
    if nuevo_email != c.email:
        if usuario is not None:
            otro = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.email == nuevo_email, Usuario.id != usuario.id)).scalar_one_or_none()
            if otro is not None:
                return redirigir(f"/contactos/{c.id}", request, ("peligro", "Ya hay otro usuario con ese correo"))
            usuario.email = nuevo_email
            usuario.sesiones_validas_desde = svc.ahora()
        c.email = nuevo_email
    if usuario is not None:
        usuario.nombre = c.nombre
    auditar(s, "contacto_modificado", "contacto", c.id)
    s.db.commit()
    return redirigir(f"/contactos/{c.id}", request, ("ok", "Guardado"))


@router.post("/contactos/{contacto_id}/portal")
def dar_portal(contacto_id: str, request: Request, s: Sesion = Depends(gestion)):
    c = _contacto(s, contacto_id)
    if not c.email:
        return redirigir(f"/contactos/{c.id}", request, ("peligro", "El contacto necesita un correo para entrar en el portal"))
    u = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.email == c.email)).scalar_one_or_none()
    if u is not None and u.contacto_id != c.id:
        return redirigir(f"/contactos/{c.id}", request, ("peligro", "Ese correo ya lo usa otra persona de la plataforma"))
    if u is None:
        u = Usuario(tenant_id=s.tid, email=c.email, nombre=c.nombre, rol="cliente", contacto_id=c.id, telefono=c.telefono)
        s.db.add(u)
        s.db.flush()
    u.activo = True
    enviar_invitacion(s.db, s.tenant, u)
    auditar(s, "portal_invitacion", "contacto", c.id)
    s.db.commit()
    return redirigir(f"/contactos/{c.id}", request, ("ok", f"Invitación enviada a {c.email}"))


@router.post("/contactos/{contacto_id}/quitar-portal")
def quitar_portal(contacto_id: str, request: Request, s: Sesion = Depends(gestion)):
    c = _contacto(s, contacto_id)
    u = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.contacto_id == c.id)).scalar_one_or_none()
    if u is not None:
        u.activo = False
        u.sesiones_validas_desde = svc.ahora()
        auditar(s, "portal_retirado", "contacto", c.id)
        s.db.commit()
    return redirigir(f"/contactos/{c.id}", request, ("ok", "Acceso al portal retirado"))


@router.post("/contactos/{contacto_id}/reiniciar-2fa")
def reiniciar_2fa_contacto(contacto_id: str, request: Request, s: Sesion = Depends(gestion)):
    """Cliente que ha perdido el móvil del doble factor y sus códigos: vuelve a entrar solo con la contraseña."""
    c = _contacto(s, contacto_id)
    u = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.contacto_id == c.id)).scalar_one_or_none()
    if u is not None and u.totp_activo:
        u.totp_activo, u.totp_secreto = False, None
        u.sesiones_validas_desde = svc.ahora()
        s.db.execute(delete(CodigoRecuperacion).where(CodigoRecuperacion.usuario_id == u.id))
        auditar(s, "doble_factor_reiniciado_por_admin", "usuario", u.id)
        s.db.commit()
    return redirigir(f"/contactos/{c.id}", request, ("ok", "Doble factor reiniciado: podrá activarlo de nuevo desde Mi cuenta"))


@router.get("/contactos/{contacto_id}/exportar")
def exportar_contacto(contacto_id: str, s: Sesion = Depends(gestion)):
    c = _contacto(s, contacto_id)
    datos = rgpd.datos_contacto(s.db, s.tenant, c)
    auditar(s, "rgpd_exportacion", "contacto", c.id)
    s.db.commit()
    return Response(json.dumps(datos, ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="datos_contacto.json"'})


@router.post("/contactos/{contacto_id}/suprimir")
def suprimir_contacto(contacto_id: str, request: Request, s: Sesion = Depends(requiere("admin"))):
    c = _contacto(s, contacto_id)
    from app.servicios import conflictos
    rgpd.bloquear_contacto(s.db, s.tenant, c)
    capturas = conflictos.marcar_supresion(s.db, s.tenant, c)
    auditar(s, "rgpd_supresion_bloqueo", "contacto", c.id, capturas_conflicto=capturas)
    s.db.commit()
    texto = "Contacto suprimido: sus datos quedan bloqueados y se destruirán al acabar el plazo legal"
    if capturas:
        texto += (f". Aparece en {capturas} captura{'s' if capturas > 1 else ''} de situaciones de conflicto: decide en Coordinación"
                  " si se anonimizan o se conservan")
    return redirigir("/contactos", request, ("ok", texto))


# ---- Por revisar -------------------------------------------------------------------------------------------------

def _pendiente(s: Sesion, pid: str) -> CorreoPendiente:
    p = s.db.execute(select(CorreoPendiente).where(CorreoPendiente.tenant_id == s.tid, CorreoPendiente.id == _uuid(pid),
                                                   CorreoPendiente.estado == "pendiente")).scalar_one_or_none()
    if p is None:
        raise HTTPException(404, "Ya se ha revisado o no existe")
    return p


@router.get("/revisar", response_class=HTMLResponse)
def revisar(request: Request, s: Sesion = Depends(gestion)):
    lista = s.db.execute(select(CorreoPendiente).where(CorreoPendiente.tenant_id == s.tid, CorreoPendiente.estado == "pendiente")
                         .order_by(CorreoPendiente.recibido.desc()).limit(200)).scalars().all()
    adjuntos: dict = {}
    for a in s.db.execute(select(Adjunto).where(Adjunto.correo_pendiente_id.in_([p.id for p in lista]))).scalars():
        adjuntos.setdefault(a.correo_pendiente_id, []).append(a)
    empresas = s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, Empresa.activo.is_(True)).order_by(Empresa.nombre)).scalars().all()
    return plantillas.respuesta(request, "clientes/revisar.html", {"lista": lista, "adjuntos": adjuntos, "empresas": empresas})


@router.post("/revisar/{pid}/aceptar")
async def aceptar_pendiente(pid: str, request: Request, s: Sesion = Depends(gestion)):
    p = _pendiente(s, pid)
    f = await request.form()
    empresa = None
    if str(f.get("empresa_nueva", "")).strip():
        from app.servicios import plan
        try:
            plan.comprobar_empresas(s.db, s.tenant)
        except plan.LimitePlan as e:
            return redirigir("/revisar", request, ("aviso", f"{e}: elige una que ya exista"))
        empresa = Empresa(tenant_id=s.tid, nombre=str(f.get("empresa_nueva")).strip()[:160],
                          dominios_correo=p.remitente.split("@")[-1] if f.get("dominio") == "1" else "")
        s.db.add(empresa)
        s.db.flush()
    elif _uuid(f.get("empresa_id")):
        empresa = s.db.get(Empresa, _uuid(f.get("empresa_id")))
    contacto = s.db.execute(select(Contacto).where(Contacto.tenant_id == s.tid, Contacto.email == p.remitente, Contacto.bloqueado_en.is_(None))).scalars().first()
    if contacto is None:
        contacto = Contacto(tenant_id=s.tid, nombre=(str(f.get("nombre", "")).strip() or p.nombre_remitente or p.remitente)[:120],
                            email=p.remitente, empresa_id=empresa.id if empresa else None)
        s.db.add(contacto)
        s.db.flush()
    if p.motivo == "solicitud_alta":
        u = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.email == p.remitente)).scalar_one_or_none()
        if u is None:
            u = Usuario(tenant_id=s.tid, email=p.remitente, nombre=contacto.nombre, rol="cliente", contacto_id=contacto.id)
            s.db.add(u)
            s.db.flush()
        enviar_invitacion(s.db, s.tenant, u)
        p.estado = "aceptado"
        p.revisado_por_id = s.uid
        auditar(s, "alta_portal_aprobada", "contacto", contacto.id)
        s.db.commit()
        return redirigir("/revisar", request, ("ok", f"Acceso aprobado: invitación enviada a {p.remitente}"))
    t = svc.crear_ticket(s.db, s.tenant, asunto=p.asunto, cuerpo=p.cuerpo, origen="correo", contacto=contacto, empresa=empresa,
                         cuerpo_html=p.cuerpo_html, message_id=p.message_id, buzon_id=p.buzon_id, creado_por=None)
    s.db.flush()
    primero = s.db.execute(select(svc.Mensaje).where(svc.Mensaje.ticket_id == t.id)).scalars().first()
    for a in s.db.execute(select(Adjunto).where(Adjunto.correo_pendiente_id == p.id)).scalars():
        a.ticket_id, a.mensaje_id, a.correo_pendiente_id = t.id, primero.id if primero else None, None
    p.estado = "aceptado"
    p.revisado_por_id = s.uid
    p.ticket_id = t.id
    auditar(s, "correo_aceptado", "ticket", t.numero, remitente=p.remitente)
    s.db.commit()
    return redirigir(f"/tickets/{t.numero}", request, ("ok", f"Ticket {t.codigo} creado y contacto dado de alta"))


@router.post("/revisar/{pid}/descartar")
def descartar_pendiente(pid: str, request: Request, s: Sesion = Depends(gestion)):
    p = _pendiente(s, pid)
    p.estado = "descartado"
    p.revisado_por_id = s.uid
    from app.servicios import adjuntos as adj
    for a in s.db.execute(select(Adjunto).where(Adjunto.correo_pendiente_id == p.id)).scalars():
        adj.borrar_archivo(a.ruta)
        s.db.delete(a)
    # Se quita el contenido: un correo descartado (spam) no se conserva.
    p.cuerpo, p.cuerpo_html = "", ""
    auditar(s, "correo_descartado", "correo", p.id, remitente=p.remitente)
    s.db.commit()
    return redirigir("/revisar", request, ("ok", "Descartado"))
