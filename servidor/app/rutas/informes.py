"""Informes para clientes (mensual, de proyecto y de incidencia): los prepara administración o coordinación y solo se
envían con la aprobación de un coordinador o un administrador."""

from __future__ import annotations

import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import func, select

from app.contexto import Sesion, requiere
from app.modelos import Empresa, Informe, Proyecto, Ticket, Usuario
from app.seguridad.sesiones import verificar_csrf
from app.servicios import informes as svc
from app.servicios.auditoria import auditar
from app.servicios.tiempo import hoy_local
from app.web import plantillas, redirigir

router = APIRouter(dependencies=[Depends(verificar_csrf)])
preparan = requiere(*svc.ROLES_PREPARAN)
gestion = requiere("admin", "coordinador")
_CORREO = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")


def _uuid(v) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None


def _informe(s: Sesion, numero: int) -> Informe:
    inf = s.db.execute(select(Informe).where(Informe.tenant_id == s.tid, Informe.numero == numero, *_cond_sedes(s, False))).scalar_one_or_none()
    if inf is None:
        raise HTTPException(404, "Informe no encontrado")
    return inf


def _empresas(s: Sesion):
    from app.servicios import sedes
    return s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, Empresa.activo.is_(True), sedes.ambito_empresa(s),
                                              sedes.vista_empresa(s)).order_by(Empresa.nombre)).scalars().all()


def _cond_sedes(s: Sesion, con_vista: bool = True) -> list:
    """IT interno con sedes (0.23.0): informes de los departamentos y sedes de quien mira (y de la sede de la cabecera)."""
    from app.servicios import sedes
    amb, v = sedes.ambito(s), (sedes.vista(s) if con_vista else None)
    elegidas = [v] if v else amb
    if elegidas is None:
        return []
    deps = select(Empresa.id).where(Empresa.tenant_id == s.tid, Empresa.sede_id.in_(elegidas) if v else
                                    (Empresa.sede_id.in_(elegidas) | Empresa.sede_id.is_(None)))
    return [Informe.empresa_id.in_(deps) | Informe.sede_id.in_(elegidas)]


@router.get("/informes", response_class=HTMLResponse)
def lista(request: Request, estado: str = "", s: Sesion = Depends(preparan)):
    q = select(Informe).where(Informe.tenant_id == s.tid, *_cond_sedes(s))
    if estado in svc.ESTADOS:
        q = q.where(Informe.estado == estado)
    informes = s.db.execute(q.order_by(Informe.numero.desc()).limit(300)).scalars().all()
    empresas = {e.id: e for e in s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid)).scalars()}
    from app import vocabulario
    from app.modelos import Sede
    sedes = s.db.execute(select(Sede).where(Sede.tenant_id == s.tid).order_by(Sede.nombre)).scalars().all() if vocabulario.sedes_activas(s.tenant) else []
    from app.servicios import sedes as sedes_svc
    mias = {x.id for x in sedes_svc.disponibles(s)}
    cuentas = dict(s.db.execute(select(Informe.estado, func.count()).where(Informe.tenant_id == s.tid, *_cond_sedes(s)).group_by(Informe.estado)).all())
    proyectos = s.db.execute(select(Proyecto).where(Proyecto.tenant_id == s.tid, Proyecto.estado.in_(("propuesta", "aprobado", "en_curso", "terminado")))
                             .order_by(Proyecto.numero.desc())).scalars().all()
    desde, _ = svc.mes_anterior(hoy_local(s.tenant))
    return plantillas.respuesta(request, "informes/lista.html", {
        "informes": informes, "empresas": empresas, "estado": estado, "cuentas": cuentas, "activas": _empresas(s),
        "sedes": [x for x in sedes if x.activa and x.id in mias], "nombre_sede": {x.id: x.nombre for x in sedes},
        "proyectos": proyectos, "mes_defecto": f"{desde:%Y-%m}", "titulos": {i.id: svc.titulo_de(s.db, i) for i in informes},
        "TIPOS": svc.TIPOS, "ESTADOS": svc.ESTADOS, "aprueba": s.rol in svc.ROLES_APRUEBAN})


def _crear_y_abrir(s: Sesion, request: Request, tipo: str, empresa: Empresa | None, **kw):
    if empresa is None and kw.get("sede") is None:
        from app import vocabulario
        return redirigir("/informes", request, ("peligro", "Elige " + vocabulario.de(s.tenant).la_empresa))
    try:
        inf = svc.crear(s.db, s.tenant, tipo, s.usuario, empresa, **kw)
    except svc.InformeNoValido as e:
        return redirigir("/informes", request, ("peligro", str(e)))
    auditar(s, "informe_creado", "informe", inf.numero, tipo=tipo)
    s.db.commit()
    return redirigir(f"/informes/{inf.numero}", request, ("ok", "Informe preparado: revisa los destinatarios y la vista previa"))


@router.post("/informes/nuevo")
async def nuevo(request: Request, s: Sesion = Depends(preparan)):
    f = await request.form()
    tipo = str(f.get("tipo", ""))
    if tipo == "mensual":
        try:
            anio, mes = (int(x) for x in str(f.get("mes", "")).split("-"))
            desde, hasta = svc.mes_de(anio, mes)
        except ValueError:
            return redirigir("/informes", request, ("peligro", "Elige el mes"))
        if f.get("empresa_id") == "todas":
            n = svc.preparar_mes(s.db, s.tenant, desde, hasta, s.usuario)
            auditar(s, "informes_mes_preparados", "informe", "", mes=f"{desde:%Y-%m}", cuantos=n)
            s.db.commit()
            return redirigir("/informes?estado=borrador", request,
                             ("ok", f"{n} informe{'s' if n != 1 else ''} de {svc.nombre_mes(desde)} preparado{'s' if n != 1 else ''}" if n
                              else "Ninguna empresa nueva con actividad en ese mes"))
        elegido = str(f.get("empresa_id", ""))
        if elegido.startswith("sede:"):  # IT interno con sedes: la sede entera (todos sus departamentos)
            from app import vocabulario
            from app.modelos import Sede
            sede = s.db.execute(select(Sede).where(Sede.tenant_id == s.tid, Sede.id == _uuid(elegido[5:]))).scalar_one_or_none() \
                if vocabulario.sedes_activas(s.tenant) else None
            from app.servicios import sedes as sedes_svc
            if sede is not None and sede.id not in {x.id for x in sedes_svc.disponibles(s)}:
                sede = None
            if sede is None:
                return redirigir("/informes", request, ("peligro", "Elige la sede"))
            return _crear_y_abrir(s, request, "mensual", None, desde=desde, hasta=hasta, sede=sede)
        e = s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, Empresa.id == _uuid(elegido))).scalar_one_or_none()
        return _crear_y_abrir(s, request, "mensual", e, desde=desde, hasta=hasta)
    if tipo == "proyecto":
        p = s.db.execute(select(Proyecto).where(Proyecto.tenant_id == s.tid, Proyecto.id == _uuid(f.get("proyecto_id")))).scalar_one_or_none()
        if p is None:
            return redirigir("/informes", request, ("peligro", "Elige el proyecto"))
        return _crear_y_abrir(s, request, "proyecto", s.db.get(Empresa, p.empresa_id), proyecto=p)
    if tipo == "ticket":
        try:
            numero = int(str(f.get("ticket", "")).strip().lstrip("#"))
        except ValueError:
            return redirigir("/informes", request, ("peligro", "Escribe el número del ticket"))
        t = s.db.execute(select(Ticket).where(Ticket.tenant_id == s.tid, Ticket.numero == numero)).scalar_one_or_none()
        if t is None:
            return redirigir("/informes", request, ("peligro", f"No hay ningún ticket #{numero}"))
        return _crear_y_abrir(s, request, "ticket", s.db.get(Empresa, t.empresa_id) if t.empresa_id else None, ticket=t)
    return redirigir("/informes", request, ("peligro", "Tipo de informe no válido"))


@router.post("/tickets/{numero}/informe")
def desde_ticket(numero: int, request: Request, s: Sesion = Depends(gestion)):
    t = s.db.execute(select(Ticket).where(Ticket.tenant_id == s.tid, Ticket.numero == numero)).scalar_one_or_none()
    if t is None:
        raise HTTPException(404)
    if not t.empresa_id:
        return redirigir(f"/tickets/{numero}", request, ("peligro", "El ticket no tiene cliente"))
    return _crear_y_abrir(s, request, "ticket", s.db.get(Empresa, t.empresa_id), ticket=t)


@router.post("/proyectos/{numero}/informe")
def desde_proyecto(numero: int, request: Request, s: Sesion = Depends(gestion)):
    p = s.db.execute(select(Proyecto).where(Proyecto.tenant_id == s.tid, Proyecto.numero == numero)).scalar_one_or_none()
    if p is None:
        raise HTTPException(404)
    return _crear_y_abrir(s, request, "proyecto", s.db.get(Empresa, p.empresa_id), proyecto=p)


@router.get("/informes/{numero}", response_class=HTMLResponse)
def ficha(numero: int, request: Request, s: Sesion = Depends(preparan)):
    inf = _informe(s, numero)
    contactos = svc.sugeridos(s.db, inf)
    de_empresa = {c.email.lower() for c in contactos}
    personas = {u.id: u for u in s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.id.in_(
        [x for x in (inf.creado_por_id, inf.revisado_por_id) if x]))).scalars()} if (inf.creado_por_id or inf.revisado_por_id) else {}
    return plantillas.respuesta(request, "informes/ficha.html", {
        "inf": inf, "titulo": svc.titulo_de(s.db, inf), "empresa": s.db.get(Empresa, inf.empresa_id) if inf.empresa_id else None,
        "nombre_ambito": svc.ambito(s.db, inf)[0], "contactos": contactos,
        "otros": ", ".join(d for d in inf.destinatarios if d not in de_empresa), "personas": personas,
        "puede_aprobar": svc.puede_aprobar(s.db, s.usuario, inf), "aprobadores": svc.aprobadores(s.db, inf),
        "TIPOS": svc.TIPOS, "ESTADOS": svc.ESTADOS, "proyecto": s.db.get(Proyecto, inf.proyecto_id) if inf.proyecto_id else None,
        "ticket": s.db.get(Ticket, inf.ticket_id) if inf.ticket_id else None})


@router.post("/informes/{numero}/guardar")
async def guardar(numero: int, request: Request, s: Sesion = Depends(preparan)):
    inf = _informe(s, numero)
    if inf.estado != "borrador":
        return redirigir(f"/informes/{numero}", request, ("peligro", "Este informe ya no se puede cambiar"))
    f = await request.form()
    validos = {c.email.lower() for c in svc.sugeridos(s.db, inf)}
    elegidos = [str(x).lower() for x in f.getlist("para") if str(x).lower() in validos]
    otros = [x.strip().lower() for x in re.split(r"[,;\s]+", str(f.get("otros", ""))) if x.strip()]
    malos = [x for x in otros if not _CORREO.match(x)]
    if malos:
        return redirigir(f"/informes/{numero}", request, ("peligro", f"Correo no válido: {malos[0][:80]}"))
    lista = list(dict.fromkeys(elegidos + otros))
    if len(lista) > svc.MAX_DESTINATARIOS:
        return redirigir(f"/informes/{numero}", request, ("peligro", f"Como mucho {svc.MAX_DESTINATARIOS} destinatarios"))
    inf.destinatarios = lista
    inf.nota = str(f.get("nota", ""))[:3000]
    s.db.commit()
    if f.get("accion") == "solicitar":
        return solicitar(numero, request, s)
    return redirigir(f"/informes/{numero}", request, ("ok", "Guardado"))


@router.post("/informes/{numero}/solicitar")
def solicitar(numero: int, request: Request, s: Sesion = Depends(preparan)):
    inf = _informe(s, numero)
    try:
        svc.solicitar(s.db, s.tenant, inf, s.usuario)
    except svc.InformeNoValido as e:
        return redirigir(f"/informes/{numero}", request, ("peligro", str(e)))
    auditar(s, "informe_aprobacion_pedida", "informe", inf.numero, sha256=inf.pdf_sha256, para=inf.destinatarios)
    s.db.commit()
    return redirigir(f"/informes/{numero}", request, ("ok", "Enviado a aprobación: saldrá cuando lo apruebe coordinación o un administrador"))


@router.post("/informes/{numero}/aprobar")
def aprobar(numero: int, request: Request, s: Sesion = Depends(gestion)):
    inf = _informe(s, numero)
    try:
        n = svc.aprobar(s.db, s.tenant, inf, s.usuario)
    except (svc.InformeNoValido, OSError) as e:
        return redirigir(f"/informes/{numero}", request, ("peligro", str(e) if isinstance(e, svc.InformeNoValido) else "No se encuentra el PDF guardado"))
    auditar(s, "informe_aprobado_enviado", "informe", inf.numero, sha256=inf.pdf_sha256, para=inf.destinatarios)
    s.db.commit()
    return redirigir(f"/informes/{numero}", request, ("ok", f"Aprobado: se envía a {n} destinatario{'s' if n != 1 else ''}"))


@router.post("/informes/{numero}/devolver")
async def devolver(numero: int, request: Request, s: Sesion = Depends(gestion)):
    inf = _informe(s, numero)
    motivo = str((await request.form()).get("motivo", "")).strip()[:1000]
    try:
        svc.rechazar(s.db, s.tenant, inf, s.usuario, motivo)
    except svc.InformeNoValido as e:
        return redirigir(f"/informes/{numero}", request, ("peligro", str(e)))
    auditar(s, "informe_devuelto", "informe", inf.numero, motivo=motivo)
    s.db.commit()
    return redirigir(f"/informes/{numero}", request, ("ok", "Devuelto a borrador"))


@router.post("/informes/{numero}/borrar")
def borrar(numero: int, request: Request, s: Sesion = Depends(preparan)):
    inf = _informe(s, numero)
    if inf.estado == "enviado":
        return redirigir(f"/informes/{numero}", request, ("peligro", "Un informe enviado no se borra"))
    svc._borrar_pdf(inf)
    auditar(s, "informe_borrado", "informe", inf.numero)
    s.db.delete(inf)
    s.db.commit()
    return redirigir("/informes", request, ("ok", f"Informe nº {numero} borrado"))


@router.get("/informes/{numero}/pdf")
def ver_pdf(numero: int, s: Sesion = Depends(preparan)):
    inf = _informe(s, numero)
    try:
        datos = svc.generar_pdf(s.db, s.tenant, inf) if inf.estado == "borrador" else svc.pdf_congelado(inf)
    except svc.InformeNoValido as e:
        raise HTTPException(409, str(e)) from None
    except OSError:
        raise HTTPException(404, "No se encuentra el PDF guardado") from None
    return Response(datos, media_type="application/pdf", headers={
        "Content-Disposition": f'inline; filename="{svc.nombre_archivo(s.db, inf)}"', "Cache-Control": "no-store"})
