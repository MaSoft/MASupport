"""IT interno (0.25.0): etiquetas con QR, actas de entrega firmadas, licencias de software y ciclo de vida del equipo."""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import or_, select

from app import vocabulario
from app.contexto import Sesion, requiere
from app.modelos import (
    TIPOS_EQUIPO, TIPOS_LICENCIA, ActaEntrega, Contacto, Empresa, Equipo, Licencia, LicenciaAsignacion,
)
from app.permisos import ROLES_GESTION, ROLES_STAFF, filtro_equipos
from app.seguridad.sesiones import verificar_csrf
from app.servicios import ciclo_vida as svc
from app.servicios import sedes
from app.servicios.auditoria import auditar
from app.web import plantillas, redirigir

router = APIRouter(dependencies=[Depends(verificar_csrf)])
gestion = requiere(*ROLES_GESTION)
personal = requiere(*ROLES_STAFF)
MAX_ETIQUETAS = 480  # 20 hojas


def _uuid(v):
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None


def _solo_it(s: Sesion) -> None:
    if not vocabulario.es_it(s.tenant):
        raise HTTPException(404)


def _equipo(s: Sesion, eid) -> Equipo:
    e = s.db.execute(select(Equipo).where(filtro_equipos(s), Equipo.id == _uuid(eid))).scalar_one_or_none()
    if e is None:
        raise HTTPException(404, "Equipo no encontrado")
    return e


def _fecha(v) -> date | None:
    try:
        return date.fromisoformat(str(v)) if v else None
    except ValueError:
        return None


# ---- Etiquetas con QR ------------------------------------------------------------------------------------------------

def _pdf(datos: bytes, nombre: str) -> Response:
    return Response(datos, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{nombre}"'})


@router.get("/equipos/{eid}/etiqueta.pdf")
def etiqueta(eid: str, s: Sesion = Depends(gestion)):
    _solo_it(s)
    from app.servicios.tickets import url_base
    e = _equipo(s, eid)
    auditar(s, "etiqueta_qr", "equipo", e.id)
    s.db.commit()
    return _pdf(svc.etiquetas_pdf(s.db, s.tenant, [e], url_base(s.db, s.tenant)), f"etiqueta_{(e.etiqueta or 'equipo')[:30]}.pdf")


@router.get("/inventario/etiquetas.pdf")
def etiquetas(empresa: str = "", tipo: str = "", estado: str = "", q: str = "", nodo: str = "", aviso: str = "", s: Sesion = Depends(gestion)):
    """Las etiquetas de lo que se ve en el inventario con sus filtros (hasta 480, 20 hojas)."""
    _solo_it(s)
    from app.rutas.it import filtro_inventario
    from app.servicios.tickets import url_base
    fi = filtro_inventario(s, empresa, tipo, estado, q, nodo, aviso)
    lista = s.db.execute(select(Equipo).where(*fi["cond"]).order_by(Equipo.empresa_id, Equipo.etiqueta, Equipo.modelo).limit(MAX_ETIQUETAS + 1)).scalars().all()
    if not lista:
        raise HTTPException(404, "No hay equipos con esos filtros")
    if len(lista) > MAX_ETIQUETAS:
        raise HTTPException(400, f"Son más de {MAX_ETIQUETAS} equipos: filtra por sede o {vocabulario.de(s.tenant).empresa_m}")
    auditar(s, "etiquetas_qr", "inventario", "", equipos=len(lista))
    s.db.commit()
    return _pdf(svc.etiquetas_pdf(s.db, s.tenant, lista, url_base(s.db, s.tenant)), "etiquetas_equipos.pdf")


# ---- Ciclo de vida ---------------------------------------------------------------------------------------------------

@router.post("/equipos/{eid}/ciclo")
async def ciclo(eid: str, request: Request, s: Sesion = Depends(gestion)):
    _solo_it(s)
    from app.servicios import it
    e = _equipo(s, eid)
    f = await request.form()
    nueva = _fecha(f.get("renovacion_prevista"))
    if nueva != e.renovacion_prevista:
        it.evento(s.db, e, "datos", f"Renovación prevista: {nueva:%d/%m/%Y}" if nueva else "Sin renovación prevista", s.usuario)
        e.renovacion_prevista, e.aviso_renovacion_en = nueva, None
        auditar(s, "equipo_renovacion", "equipo", e.id, fecha=str(nueva or ""))
        s.db.commit()
    return redirigir(f"/equipos/{e.id}#ciclo", request, ("ok", "Guardado"))


# ---- Actas de entrega ------------------------------------------------------------------------------------------------

@router.get("/equipos/{eid}/acta", response_class=HTMLResponse)
def form_acta(eid: str, request: Request, tipo: str = "entrega", s: Sesion = Depends(personal)):
    _solo_it(s)
    e = _equipo(s, eid)
    gente = s.db.execute(select(Contacto).where(Contacto.tenant_id == s.tid, Contacto.bloqueado_en.is_(None), Contacto.activo.is_(True),
                                                sedes.ambito_departamento(s, Contacto.empresa_id)).order_by(Contacto.nombre)).scalars().all()
    deps = {d.id: d.nombre for d in s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid)).scalars()}
    por_dep: dict = {}
    for c in gente:
        por_dep.setdefault(deps.get(c.empresa_id, vocabulario.de(s.tenant).sin_empresa), []).append(c)
    return plantillas.respuesta(request, "it/acta.html", {
        "e": e, "tipo": tipo if tipo in svc.TIPOS_ACTA else "entrega", "TIPOS_ACTA": svc.TIPOS_ACTA, "por_dep": sorted(por_dep.items()),
        "TIPOS": TIPOS_EQUIPO, "persona": s.db.get(Contacto, e.contacto_id) if e.contacto_id else None})


@router.post("/equipos/{eid}/acta")
async def crear_acta(eid: str, request: Request, s: Sesion = Depends(personal)):
    _solo_it(s)
    from app.servicios.asistencias import leer_firma
    e = _equipo(s, eid)
    f = await request.form()
    contacto = s.db.execute(select(Contacto).where(Contacto.tenant_id == s.tid, Contacto.id == _uuid(f.get("contacto_id")),
                                                   Contacto.bloqueado_en.is_(None))).scalar_one_or_none()
    firma = None
    if str(f.get("firma", "")):
        try:
            firma = leer_firma(str(f.get("firma")))
        except ValueError as ex:
            return redirigir(f"/equipos/{e.id}/acta?tipo={f.get('tipo', 'entrega')}", request, ("peligro", str(ex)))
    try:
        a = svc.crear_acta(s.db, s.tenant, e, contacto, str(f.get("tipo", "entrega")), f, firma, s.usuario)
    except svc.ErrorCiclo as ex:
        s.db.rollback()
        return redirigir(f"/equipos/{e.id}/acta?tipo={f.get('tipo', 'entrega')}", request, ("peligro", str(ex)))
    # Una entrega a otra persona: el equipo pasa a ser suyo (y a su departamento); una devolución lo deja sin persona.
    from app.servicios import it
    if a.tipo == "entrega" and contacto is not None and e.contacto_id != contacto.id:
        e.contacto_id = contacto.id
        if contacto.empresa_id and contacto.empresa_id != e.empresa_id:
            e.empresa_id = contacto.empresa_id
            dep = s.db.get(Empresa, contacto.empresa_id)
            e.sede_id = dep.sede_id if dep else e.sede_id
        it.evento(s.db, e, "asignado", f"Ahora lo usa {contacto.nombre}", s.usuario)
    elif a.tipo == "devolucion" and e.contacto_id is not None:
        e.contacto_id = None
        it.evento(s.db, e, "asignado", "Sin persona asignada (devuelto)", s.usuario)
    auditar(s, "acta_firmada", "equipo", e.id, acta=a.numero, tipo=a.tipo, firmada=bool(firma))
    s.db.commit()
    return redirigir(f"/equipos/{e.id}#actas", request, ("ok", f"{svc.TIPOS_ACTA[a.tipo]} nº {a.numero} guardada"))


@router.get("/actas/{aid}.pdf")
def pdf_acta(aid: str, s: Sesion = Depends(personal)):
    _solo_it(s)
    from app.config import ajustes
    a = s.db.execute(select(ActaEntrega).where(ActaEntrega.tenant_id == s.tid, ActaEntrega.id == _uuid(aid))).scalar_one_or_none()
    if a is None or not a.pdf_ruta or (a.equipo_id and s.db.execute(select(Equipo.id).where(filtro_equipos(s), Equipo.id == a.equipo_id)).first() is None):
        raise HTTPException(404, "Acta no encontrada")
    ruta = ajustes().almacen_ruta / a.pdf_ruta
    if not ruta.exists():
        raise HTTPException(404, "Falta el archivo del acta")
    auditar(s, "acta_descargada", "acta", a.id, numero=a.numero)
    s.db.commit()
    return _pdf(ruta.read_bytes(), f"acta_{a.numero}.pdf")


# ---- Licencias -------------------------------------------------------------------------------------------------------

def _licencia(s: Sesion, lid) -> Licencia:
    lic = s.db.execute(select(Licencia).where(Licencia.tenant_id == s.tid, Licencia.id == _uuid(lid),
                                              sedes.ambito_columna(s, Licencia.sede_id))).scalar_one_or_none()
    if lic is None:
        raise HTTPException(404, "Licencia no encontrada")
    return lic


@router.get("/licencias", response_class=HTMLResponse)
def licencias(request: Request, ver: str = "activas", q: str = "", s: Sesion = Depends(personal)):
    _solo_it(s)
    from app.servicios import tiempo
    cond = [Licencia.tenant_id == s.tid, sedes.ambito_columna(s, Licencia.sede_id), sedes.vista_columna(s, Licencia.sede_id)]
    if ver != "todas":
        cond.append(Licencia.activa.is_(True))
    if q.strip():
        patron = f"%{q.strip()[:60]}%"
        cond.append(or_(Licencia.producto.ilike(patron), Licencia.proveedor.ilike(patron)))
    lista = s.db.execute(select(Licencia).where(*cond).order_by(Licencia.caduca.asc().nulls_last(), Licencia.producto)).scalars().all()
    asign = s.db.execute(select(LicenciaAsignacion).where(LicenciaAsignacion.licencia_id.in_([x.id for x in lista]))).scalars().all() if lista else []
    por_lic: dict = {}
    for x in asign:
        por_lic.setdefault(x.licencia_id, []).append(x)
    equipos = {e.id: e for e in s.db.execute(select(Equipo).where(Equipo.id.in_({x.equipo_id for x in asign if x.equipo_id}))).scalars()}
    gente = {c.id: c for c in s.db.execute(select(Contacto).where(Contacto.id.in_({x.contacto_id for x in asign if x.contacto_id}))).scalars()}
    hoy = tiempo.hoy_local(s.tenant)
    opciones_eq = s.db.execute(select(Equipo).where(filtro_equipos(s), Equipo.estado != "retirado").order_by(Equipo.tipo, Equipo.modelo).limit(1000)).scalars().all()
    opciones_gente = s.db.execute(select(Contacto).where(Contacto.tenant_id == s.tid, Contacto.bloqueado_en.is_(None), Contacto.activo.is_(True),
                                                         sedes.ambito_departamento(s, Contacto.empresa_id)).order_by(Contacto.nombre).limit(2000)).scalars().all()
    from app.servicios import it
    return plantillas.respuesta(request, "it/licencias.html", {
        "lista": lista, "por_lic": por_lic, "equipos": equipos, "gente": gente, "hoy": hoy, "ver": ver, "q": q,
        "TIPOS_LIC": TIPOS_LICENCIA, "gestiona": s.rol in ROLES_GESTION, "sedes_form": sedes.disponibles(s),
        "nombres_sede": sedes.nombres(s.db, s.tid), "opciones_eq": opciones_eq, "opciones_gente": opciones_gente,
        "nombre_equipo": it.nombre_equipo})


@router.post("/licencias")
async def guardar_licencia(request: Request, s: Sesion = Depends(gestion)):
    _solo_it(s)
    f = await request.form()
    lic = _licencia(s, f.get("id")) if f.get("id") else Licencia(tenant_id=s.tid, notas="")
    producto = str(f.get("producto", "")).strip()[:160]
    if not producto:
        return redirigir("/licencias", request, ("peligro", "Escribe el producto"))
    try:
        puestos = max(1, min(100000, int(str(f.get("puestos") or "1"))))
        aviso = max(0, min(365, int(str(f.get("aviso_dias") or "30"))))
    except ValueError:
        return redirigir("/licencias", request, ("peligro", "Puestos y días de aviso tienen que ser números"))
    caduca = _fecha(f.get("caduca"))
    if lic.id is not None and caduca != lic.caduca:
        lic.avisado_en = None  # fecha nueva: se vuelve a avisar
    tipo = str(f.get("tipo", "suscripcion"))
    sede = _uuid(f.get("sede_id"))
    lic.producto, lic.proveedor, lic.tipo = producto, str(f.get("proveedor", "")).strip()[:160], tipo if tipo in TIPOS_LICENCIA else "suscripcion"
    lic.puestos, lic.caduca, lic.aviso_dias = puestos, caduca, aviso
    lic.sede_id = sede if sede in {x.id for x in sedes.disponibles(s)} else None
    lic.notas = str(f.get("notas", "")).strip()[:4000]
    lic.activa = f.get("activa", "1") == "1"
    nueva = lic.id is None
    if nueva:
        s.db.add(lic)
    s.db.flush()
    auditar(s, "licencia_creada" if nueva else "licencia_modificada", "licencia", lic.id, producto=producto, puestos=puestos)
    s.db.commit()
    return redirigir(f"/licencias#lic-{lic.id}", request, ("ok", "Licencia guardada"))


@router.post("/licencias/{lid}/asignar")
async def asignar(lid: str, request: Request, s: Sesion = Depends(gestion)):
    _solo_it(s)
    lic = _licencia(s, lid)
    f = await request.form()
    destino = str(f.get("destino", ""))
    e = c = None
    if destino.startswith("e:"):
        e = s.db.execute(select(Equipo).where(filtro_equipos(s), Equipo.id == _uuid(destino[2:]))).scalar_one_or_none()
    elif destino.startswith("c:"):
        c = s.db.execute(select(Contacto).where(Contacto.tenant_id == s.tid, Contacto.id == _uuid(destino[2:]), Contacto.bloqueado_en.is_(None))).scalar_one_or_none()
    try:
        svc.asignar(s.db, lic, e, c)
    except svc.ErrorCiclo as ex:
        return redirigir(f"/licencias#lic-{lic.id}", request, ("aviso", str(ex)))
    auditar(s, "licencia_asignada", "licencia", lic.id, equipo=str(e.id if e else ""), empleado=str(c.id if c else ""))
    s.db.commit()
    return redirigir(f"/licencias#lic-{lic.id}", request, ("ok", "Asignada"))


@router.post("/licencias/asignaciones/{aid}/quitar")
def quitar_asignacion(aid: str, request: Request, s: Sesion = Depends(gestion)):
    _solo_it(s)
    x = s.db.execute(select(LicenciaAsignacion).where(LicenciaAsignacion.tenant_id == s.tid, LicenciaAsignacion.id == _uuid(aid))).scalar_one_or_none()
    if x is None:
        raise HTTPException(404)
    lic = _licencia(s, x.licencia_id)
    s.db.delete(x)
    auditar(s, "licencia_desasignada", "licencia", lic.id)
    s.db.commit()
    return redirigir(f"/licencias#lic-{lic.id}", request, ("ok", "Puesto liberado"))
