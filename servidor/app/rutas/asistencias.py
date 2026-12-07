"""Asistencias y panel de coordinación."""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import func, or_, select

from app.config import ajustes
from app.contexto import Sesion, requiere, sesion
from app.modelos import (
    Adjunto, Asistencia, Contacto, Empresa, EmpresaExterna, GrupoMiembro, Mensaje, Ticket, Usuario,
)
from app.permisos import ROLES_STAFF, filtro_asistencias, filtro_tickets, grupos_supervisados, puede_asignar, puede_asignar_a
from app.seguridad.sesiones import verificar_csrf
from app.servicios import adjuntos as adj
from app.servicios import asistencias as svc
from app.servicios import avisos, it
from app.servicios import conocimiento as kb
from app.servicios import tickets as tsvc
from app.servicios.auditoria import auditar
from app.web import local_a_utc, plantillas, redirigir

router = APIRouter(dependencies=[Depends(verificar_csrf)])
coordina = requiere("admin", "coordinador", "supervisor")


def _uuid(v):
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None


def asistencia_visible(s: Sesion, numero: int) -> Asistencia:
    a = s.db.execute(select(Asistencia).where(filtro_asistencias(s), Asistencia.numero == numero)).scalar_one_or_none()
    if a is None:
        raise HTTPException(404, "Esta asistencia no existe o no tienes acceso")
    return a


def _es_ejecutor(s: Sesion, a: Asistencia) -> bool:
    return a.ejecutor_id == s.uid or (s.rol == "externo_responsable" and a.externa_id == s.usuario.externa_id)


def _coordina(s: Sesion) -> bool:
    return s.rol in ("admin", "coordinador", "supervisor")


# ---- Listado ------------------------------------------------------------------------------------------------------

@router.get("/asistencias", response_class=HTMLResponse)
def listado(request: Request, estado: str = "", externa: str = "", s: Sesion = Depends(sesion)):
    if s.cliente or s.rol in ("administracion", "it_interino"):
        raise HTTPException(404)
    from app.servicios import sedes
    cond = [filtro_asistencias(s), sedes.vista_asistencia(s)]
    # 0.27.1: solo las de una subcontrata (desde «Asistencias activas» en Subcontratas)
    externa_id = _uuid(externa)
    externa_f = s.db.execute(select(EmpresaExterna).where(EmpresaExterna.tenant_id == s.tid, EmpresaExterna.id == externa_id)
                             ).scalar_one_or_none() if externa_id else None
    if externa_f is not None:
        cond.append(Asistencia.externa_id == externa_f.id)
    if estado in svc.NOMBRES_ESTADO:
        cond.append(Asistencia.estado == estado)
    elif not estado:
        cond.append(Asistencia.estado.not_in(("validada", "anulada", "rechazada")))
    lista = s.db.execute(select(Asistencia).where(*cond).order_by(Asistencia.fecha_prevista.asc().nulls_last(), Asistencia.numero.desc()).limit(300)).scalars().all()
    tickets = {t.id: t for t in s.db.execute(select(Ticket).where(Ticket.id.in_({a.ticket_id for a in lista}))).scalars()}
    empresas = {e.id: e for e in s.db.execute(select(Empresa).where(Empresa.id.in_({t.empresa_id for t in tickets.values() if t.empresa_id}))).scalars()}
    externas = {e.id: e for e in s.db.execute(select(EmpresaExterna).where(EmpresaExterna.tenant_id == s.tid)).scalars()}
    personas = {u.id: u for u in s.db.execute(select(Usuario).where(Usuario.id.in_({a.ejecutor_id for a in lista if a.ejecutor_id}))).scalars()}
    cuenta = dict(s.db.execute(select(Asistencia.estado, func.count()).where(
        filtro_asistencias(s), sedes.vista_asistencia(s), *([Asistencia.externa_id == externa_f.id] if externa_f is not None else []))
                               .group_by(Asistencia.estado)).all())
    return plantillas.respuesta(request, "asistencias/lista.html", {
        "lista": lista, "tickets": tickets, "empresas": empresas, "externas": externas, "personas": personas,
        "estado": estado, "cuenta": cuenta, "NOMBRES": svc.NOMBRES_ESTADO, "esperas": it.esperas(s.db, lista),
        "externa_f": externa_f, "qs_externa": f"externa={externa_f.id}" if externa_f is not None else ""})


# ---- Asistencias › Kilómetros (los rellena el técnico en el parte; el administrador y administración los consultan
#      para decidir si se pagan aparte; orden del usuario, 18/10/2026: dentro de Asistencias, sin sección propia) ----

@router.get("/kilometraje")
def kilometraje_antiguo(request: Request):
    """Enlace de la 0.14 a la 0.19.5: ahora es una pestaña de Asistencias."""
    return redirigir("/asistencias/kilometros", request)


@router.get("/asistencias/kilometros")
def kilometraje(request: Request, desde: str = "", hasta: str = "", formato: str = "",
                s: Sesion = Depends(requiere("admin", "administracion"))):
    """Kilómetros de las asistencias por técnico y periodo (por la fecha del parte firmado)."""
    import csv
    import io
    from datetime import date, timedelta

    from fastapi.responses import Response

    from app.servicios import tiempo
    hoy = tiempo.hoy_local(s.tenant)
    try:
        d = date.fromisoformat(desde) if desde else hoy.replace(day=1)
        h = date.fromisoformat(hasta) if hasta else hoy
    except ValueError:
        d, h = hoy.replace(day=1), hoy
    if h < d:
        d, h = h, d
    h = min(h, d + timedelta(days=366))
    a0, b0 = tiempo.limites_dia(s.tenant, d)[0], tiempo.limites_dia(s.tenant, h)[1]
    filas = s.db.execute(select(Asistencia, Ticket).join(Ticket, Ticket.id == Asistencia.ticket_id).where(
        Asistencia.tenant_id == s.tid, Asistencia.km > 0, Asistencia.firmado_en >= a0, Asistencia.firmado_en < b0,
        Asistencia.estado.in_(("terminada", "validada"))).order_by(Asistencia.firmado_en)).all()
    ids = {a.ejecutor_id for a, _ in filas if a.ejecutor_id}
    personas = {u.id: u for u in s.db.execute(select(Usuario).where(Usuario.id.in_(ids))).scalars()} if ids else {}
    empresas = {e.id: e.nombre for e in s.db.execute(select(Empresa).where(Empresa.id.in_({t.empresa_id for _, t in filas if t.empresa_id})))
                .scalars()} if filas else {}
    por_tecnico: dict = {}
    for a, _t in filas:
        x = por_tecnico.setdefault(a.ejecutor_id, {"km": 0, "asistencias": 0})
        x["km"] += a.km
        x["asistencias"] += 1
    if formato == "csv":
        salida = io.StringIO()
        w = csv.writer(salida, delimiter=";")
        w.writerow(["Fecha", "Técnico", "Asistencia", "Ticket", "Cliente", "Km (ida y vuelta)", "Estado"])
        for a, t in filas:
            w.writerow([a.firmado_en.astimezone(tiempo.zona(s.tenant)).strftime("%d/%m/%Y"), personas[a.ejecutor_id].nombre if a.ejecutor_id in personas else "—",
                        a.numero, t.numero, empresas.get(t.empresa_id, ""), a.km, svc.NOMBRES_ESTADO.get(a.estado, a.estado)])
        auditar(s, "kilometraje_exportado", "kilometraje", "", desde=d.isoformat(), hasta=h.isoformat())
        s.db.commit()
        return Response("﻿" + salida.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="kilometraje_{d.isoformat()}_{h.isoformat()}.csv"'})
    return plantillas.respuesta(request, "asistencias/kilometraje.html", {
        "filas": filas, "personas": personas, "empresas": empresas, "por_tecnico": por_tecnico, "desde": d, "hasta": h,
        "total": sum(a.km for a, _ in filas), "NOMBRES_ESTADO": svc.NOMBRES_ESTADO, "ve_asistencias": s.rol == "admin"})

@router.get("/asistencias/ver/{asistencia_id}")
def ir(asistencia_id: str, request: Request, s: Sesion = Depends(sesion)):
    a = s.db.execute(select(Asistencia).where(filtro_asistencias(s), Asistencia.id == _uuid(asistencia_id))).scalar_one_or_none()
    if a is None:
        raise HTTPException(404, "Esta asistencia no existe o no tienes acceso")
    return redirigir(f"/asistencias/{a.numero}", request)


# ---- Alta -----------------------------------------------------------------------------------------------------

def _tecnicos_propios(s: Sesion):
    return s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.activo.is_(True), Usuario.rol.in_(ROLES_STAFF))
                        .order_by(Usuario.nombre)).scalars().all()


@router.get("/asistencias/nueva", response_class=HTMLResponse)
def form_nueva(request: Request, ticket: int, s: Sesion = Depends(coordina)):
    t = s.db.execute(select(Ticket).where(filtro_tickets(s), Ticket.numero == ticket)).scalar_one_or_none()
    if t is None:
        raise HTTPException(404, "Ticket no encontrado")
    empresa = s.db.get(Empresa, t.empresa_id) if t.empresa_id else None
    contacto = s.db.get(Contacto, t.contacto_id) if t.contacto_id else None
    externas = s.db.execute(select(EmpresaExterna).where(EmpresaExterna.tenant_id == s.tid, EmpresaExterna.activo.is_(True))
                            .order_by(EmpresaExterna.nombre)).scalars().all()
    tecnicos_ext = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.activo.is_(True),
                                                      Usuario.rol.in_(("externo_responsable", "externo_tecnico"))).order_by(Usuario.nombre)).scalars().all()
    return plantillas.respuesta(request, "asistencias/nueva.html", {
        "t": t, "empresa": empresa, "contacto": contacto, "externas": externas, "propios": _tecnicos_propios(s), "tecnicos_ext": tecnicos_ext})


@router.post("/asistencias/nueva")
async def crear(request: Request, s: Sesion = Depends(coordina)):
    f = await request.form()
    try:
        numero = int(str(f.get("ticket", "0")))
    except ValueError:
        numero = 0
    t = s.db.execute(select(Ticket).where(filtro_tickets(s), Ticket.numero == numero)).scalar_one_or_none()
    if t is None:
        raise HTTPException(404, "Ticket no encontrado")
    externa = None
    ejecutor = None
    quien = str(f.get("quien", ""))
    if quien.startswith("ext:"):
        externa = s.db.get(EmpresaExterna, _uuid(quien[4:]))
        if externa is None or externa.tenant_id != s.tid or not externa.activo:
            return redirigir(f"/asistencias/nueva?ticket={numero}", request, ("peligro", "Elige la subcontrata"))
        u = s.db.get(Usuario, _uuid(f.get("tecnico_externo"))) if f.get("tecnico_externo") else None
        if u is not None and u.tenant_id == s.tid and u.externa_id == externa.id and u.activo:
            ejecutor = u
    elif quien.startswith("pro:"):
        u = s.db.get(Usuario, _uuid(quien[4:]))
        if u is None or u.tenant_id != s.tid or u.rol not in ROLES_STAFF:
            return redirigir(f"/asistencias/nueva?ticket={numero}", request, ("peligro", "Elige el técnico"))
        ejecutor = u
    else:
        return redirigir(f"/asistencias/nueva?ticket={numero}", request, ("peligro", "Elige quién hace la asistencia"))
    fecha = local_a_utc(str(f.get("fecha", "")), str(f.get("hora", "")), request) if f.get("fecha") else None
    try:
        duracion = int(str(f.get("duracion", "60")))
    except ValueError:
        duracion = 60
    a = svc.crear(s.db, s.tenant, t, s.usuario, externa=externa, ejecutor=ejecutor, modalidad=str(f.get("modalidad", "presencial")),
                  fecha=fecha, duracion=duracion, direccion=str(f.get("direccion", "")).strip(), persona=str(f.get("persona", "")).strip(),
                  telefono=str(f.get("telefono", "")).strip(), instrucciones=str(f.get("instrucciones", "")).strip())
    auditar(s, "asistencia_creada", "asistencia", a.numero, ticket=t.numero, externa=externa.nombre if externa else "")
    s.db.commit()
    return redirigir(f"/asistencias/{a.numero}", request, ("ok", f"Asistencia {a.numero} creada"))


# ---- Ficha ----------------------------------------------------------------------------------------------------

@router.get("/asistencias/{numero}", response_class=HTMLResponse)
def ficha(numero: int, request: Request, s: Sesion = Depends(sesion)):
    a = asistencia_visible(s, numero)
    t = s.db.get(Ticket, a.ticket_id)
    empresa = s.db.get(Empresa, t.empresa_id) if t and t.empresa_id else None
    externa = s.db.get(EmpresaExterna, a.externa_id) if a.externa_id else None
    ejecutor = s.db.get(Usuario, a.ejecutor_id) if a.ejecutor_id else None
    descripcion = s.db.execute(select(Mensaje).where(Mensaje.ticket_id == a.ticket_id, Mensaje.tipo == "publico").order_by(Mensaje.creado)).scalars().first()
    fotos = s.db.execute(select(Adjunto).where(Adjunto.asistencia_id == a.id).order_by(Adjunto.creado)).scalars().all()
    tecnicos_externa = []
    if s.rol == "externo_responsable" or (_coordina(s) and a.externa_id):
        tecnicos_externa = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.externa_id == a.externa_id, Usuario.activo.is_(True))
                                        .order_by(Usuario.nombre)).scalars().all()
    integra = None
    if a.firma_ruta and a.huella:
        try:
            firma_sha = hashlib.sha256((ajustes().almacen_ruta / a.firma_ruta).read_bytes()).hexdigest()
            integra = svc.huella_parte(a, t, firma_sha) == a.huella
        except OSError:
            integra = False
    return plantillas.respuesta(request, "asistencias/ficha.html", {
        "a": a, "t": t, "empresa": empresa, "externa": externa, "ejecutor": ejecutor, "descripcion": descripcion, "fotos": fotos,
        "tecnicos_externa": tecnicos_externa, "es_ejecutor": _es_ejecutor(s, a), "coordina": _coordina(s), "NOMBRES": svc.NOMBRES_ESTADO,
        "integra": integra, "minutos_calc": svc.minutos_entre(a)} | _it_contexto(s, a, t))


def _it_contexto(s: Sesion, a: Asistencia, t: Ticket | None) -> dict:
    from app.rutas.it import contexto_asistencia
    return contexto_asistencia(s, a, t)


def _cambio(s: Sesion, request: Request, numero: int, comprobacion, accion):
    a = asistencia_visible(s, numero)
    t = s.db.get(Ticket, a.ticket_id)
    error = comprobacion(a)
    if error:
        return redirigir(f"/asistencias/{numero}", request, ("aviso", error))
    texto = accion(a, t)
    svc.sincronizar_cita(s.db, a, t)
    s.db.commit()
    return redirigir(f"/asistencias/{numero}", request, ("ok", texto))


@router.post("/asistencias/{numero}/aceptar")
def aceptar(numero: int, request: Request, s: Sesion = Depends(sesion)):
    def comprobar(a):
        return None if _es_ejecutor(s, a) and a.estado in ("propuesta",) else "No se puede aceptar ahora"

    def hacer(a, t):
        a.estado, a.aceptada_en = "aceptada", svc.ahora()
        if a.ejecutor_id is None and s.rol == "externo_tecnico":
            a.ejecutor_id = s.uid
        tsvc.mensaje_sistema(s.db, t, f"Asistencia {a.numero} aceptada ({s.usuario.nombre})")
        avisos.notificar_varios(s.db, s.tenant, avisos.coordinadores(s.db, s.tid, t.sede_id), f"Asistencia {a.numero} aceptada", t.asunto, f"/asistencias/{a.numero}")
        auditar(s, "asistencia_aceptada", "asistencia", a.numero)
        return "Asistencia aceptada"
    return _cambio(s, request, numero, comprobar, hacer)


@router.post("/asistencias/{numero}/rechazar")
async def rechazar(numero: int, request: Request, s: Sesion = Depends(sesion)):
    motivo = str((await request.form()).get("motivo", "")).strip()[:500]

    def comprobar(a):
        if not motivo:
            return "Indica el motivo"
        return None if _es_ejecutor(s, a) and a.estado in ("propuesta", "aceptada") else "No se puede rechazar ahora"

    def hacer(a, t):
        a.estado, a.motivo_rechazo = "rechazada", motivo
        tsvc.mensaje_sistema(s.db, t, f"Asistencia {a.numero} rechazada: {motivo}")
        avisos.notificar_varios(s.db, s.tenant, avisos.coordinadores(s.db, s.tid, t.sede_id), f"Asistencia {a.numero} rechazada", motivo, f"/asistencias/{a.numero}", urgente=True)
        auditar(s, "asistencia_rechazada", "asistencia", a.numero, motivo=motivo)
        return "Asistencia rechazada"
    return _cambio(s, request, numero, comprobar, hacer)


@router.post("/asistencias/{numero}/repartir")
async def repartir(numero: int, request: Request, s: Sesion = Depends(sesion)):
    """El responsable externo (o coordinación) elige qué técnico de la subcontrata la hace."""
    f = await request.form()
    u = s.db.get(Usuario, _uuid(f.get("tecnico")))

    def comprobar(a):
        if not (s.rol == "externo_responsable" and a.externa_id == s.usuario.externa_id) and not _coordina(s):
            return "Sin permiso"
        if u is None or u.tenant_id != s.tid or u.externa_id != a.externa_id or not u.activo:
            return "Elige un técnico de la subcontrata"
        return None if a.estado in ("propuesta", "aceptada", "devuelta") else "Ya no se puede cambiar el técnico"

    def hacer(a, t):
        a.ejecutor_id = u.id
        avisos.notificar(s.db, s.tenant, u, f"Te han asignado la asistencia {a.numero}", t.asunto, f"/asistencias/{a.numero}")
        auditar(s, "asistencia_repartida", "asistencia", a.numero, tecnico=u.nombre)
        return f"Asignada a {u.nombre}"
    return _cambio(s, request, numero, comprobar, hacer)


@router.post("/asistencias/{numero}/llegada")
def llegada(numero: int, request: Request, s: Sesion = Depends(sesion)):
    def comprobar(a):
        if not (_es_ejecutor(s, a) and a.estado == "aceptada"):
            return "Acepta primero la asistencia"
        return it.bloqueo_inicio(s.db, a)

    def hacer(a, t):
        a.estado, a.llegada_en = "en_curso", svc.ahora()
        if a.ejecutor_id is None:
            a.ejecutor_id = s.uid
        tsvc.mensaje_sistema(s.db, t, f"Asistencia {a.numero}: {'llegada al cliente' if a.modalidad == 'presencial' else 'inicio'} ({s.usuario.nombre})")
        auditar(s, "asistencia_llegada", "asistencia", a.numero)
        return "Inicio registrado"
    return _cambio(s, request, numero, comprobar, hacer)


@router.post("/asistencias/{numero}/parte")
async def parte(numero: int, request: Request, s: Sesion = Depends(sesion)):
    """Salida + parte + firma. Con la firma el parte queda cerrado (terminada) y pasa a validar."""
    a = asistencia_visible(s, numero)
    t = s.db.get(Ticket, a.ticket_id)
    if not _es_ejecutor(s, a) or a.estado not in ("en_curso", "devuelta"):
        return redirigir(f"/asistencias/{numero}", request, ("aviso", "Registra primero el inicio de la asistencia"))
    f = await request.form()
    a.trabajo_realizado = str(f.get("trabajo", "")).strip()[:8000]
    a.materiales = str(f.get("materiales", "")).strip()[:4000]
    a.desplazamiento = f.get("desplazamiento") == "1"
    a.km = svc.leer_km(f.get("km")) if a.modalidad == "presencial" else 0
    if not a.trabajo_realizado:
        return redirigir(f"/asistencias/{numero}", request, ("peligro", "Describe el trabajo realizado"))
    if a.salida_en is None or a.estado == "devuelta":
        a.salida_en = svc.ahora()
    calculado = svc.minutos_entre(a)
    try:
        a.minutos = max(1, min(24 * 60, int(str(f.get("minutos", calculado or 1)))))
    except ValueError:
        a.minutos = calculado or 1
    errores = []
    for foto in f.getlist("fotos")[:10]:
        if getattr(foto, "filename", ""):
            try:
                adj.guardar(s.db, s.tenant, foto.filename, await foto.read(), subido_por_id=s.uid, asistencia_id=a.id, ticket_id=a.ticket_id, interno=True)
            except adj.AdjuntoNoValido as e:
                errores.append(f"{foto.filename}: {e}")
    a.parte_por_id = s.uid  # recuadro «Técnico» del PDF
    firmante = str(f.get("firmante", "")).strip()
    sin_firma = f.get("sin_firma") == "1"
    if not sin_firma:
        if not firmante:
            s.db.commit()
            return redirigir(f"/asistencias/{numero}", request, ("peligro", "Escribe el nombre de quien firma"))
        try:
            png = svc.leer_firma(str(f.get("firma", "")))
        except (ValueError, Exception):
            s.db.commit()
            return redirigir(f"/asistencias/{numero}", request, ("peligro", "Falta la firma del cliente"))
        svc.firmar(s.db, s.tenant, a, t, png, firmante)
    else:
        motivo = str(f.get("motivo_sin_firma", "")).strip()[:300]
        if not motivo:
            s.db.commit()
            return redirigir(f"/asistencias/{numero}", request, ("peligro", "Indica por qué no hay firma"))
        a.estado = "terminada"
        a.firmante_nombre = f"Sin firma: {motivo}"
        a.firmado_en = svc.ahora()
        svc.preparar_parte(s.db, a)
        a.huella = svc.huella_parte(a, t, "")
    it.al_firmar(s.db, a, s.usuario)
    tsvc.mensaje_sistema(s.db, t, f"Parte de la asistencia {a.numero} enviado ({s.usuario.nombre})")
    avisos.notificar_varios(s.db, s.tenant, avisos.coordinadores(s.db, s.tid, t.sede_id), f"Parte de la asistencia {a.numero} por validar", t.asunto, f"/asistencias/{a.numero}")
    auditar(s, "asistencia_parte", "asistencia", a.numero, huella=a.huella, sin_firma=sin_firma)
    svc.sincronizar_cita(s.db, a, t)
    s.db.commit()
    aviso = ("aviso", "Parte enviado. No se adjuntó: " + "; ".join(errores)) if errores else ("ok", "Parte enviado a validar")
    return redirigir(f"/asistencias/{numero}", request, aviso)


@router.post("/asistencias/{numero}/validar")
def validar(numero: int, request: Request, s: Sesion = Depends(requiere("admin", "coordinador"))):
    def comprobar(a):
        return None if a.estado == "terminada" else "Solo se valida un parte terminado"

    def hacer(a, t):
        svc.validar(s.db, s.tenant, a, t, s.usuario)
        auditar(s, "asistencia_validada", "asistencia", a.numero)
        return "Parte validado"
    return _cambio(s, request, numero, comprobar, hacer)


@router.post("/asistencias/{numero}/devolver")
async def devolver(numero: int, request: Request, s: Sesion = Depends(requiere("admin", "coordinador"))):
    motivo = str((await request.form()).get("motivo", "")).strip()[:500]

    def comprobar(a):
        if not motivo:
            return "Indica qué hay que corregir"
        return None if a.estado == "terminada" else "Solo se devuelve un parte terminado"

    def hacer(a, t):
        # La firma anterior queda en la auditoría; el parte corregido debe volver a firmarse.
        auditar(s, "asistencia_devuelta", "asistencia", a.numero, motivo=motivo, huella_anterior=a.huella,
                firmante_anterior=a.firmante_nombre, firmado_anterior=a.firmado_en.isoformat() if a.firmado_en else None)
        a.estado, a.motivo_devolucion = "devuelta", motivo
        a.firma_ruta, a.huella, a.firmado_en, a.firmante_nombre, a.equipos_parte = None, "", None, "", ""
        if a.ejecutor_id:
            avisos.notificar(s.db, s.tenant, s.db.get(Usuario, a.ejecutor_id), f"Asistencia {a.numero} devuelta", motivo, f"/asistencias/{a.numero}")
        return "Parte devuelto para corregir"
    return _cambio(s, request, numero, comprobar, hacer)


@router.post("/asistencias/{numero}/anular")
def anular(numero: int, request: Request, s: Sesion = Depends(requiere("admin", "coordinador"))):
    def comprobar(a):
        return None if a.estado not in ("validada", "anulada") else "No se puede anular"

    def hacer(a, t):
        a.estado = "anulada"
        tsvc.mensaje_sistema(s.db, t, f"Asistencia {a.numero} anulada ({s.usuario.nombre})")
        if a.ejecutor_id:
            avisos.notificar(s.db, s.tenant, s.db.get(Usuario, a.ejecutor_id), f"Asistencia {a.numero} anulada", t.asunto, f"/asistencias/{a.numero}")
        auditar(s, "asistencia_anulada", "asistencia", a.numero)
        return "Asistencia anulada"
    return _cambio(s, request, numero, comprobar, hacer)


@router.post("/asistencias/{numero}/fecha")
async def cambiar_fecha(numero: int, request: Request, s: Sesion = Depends(sesion)):
    f = await request.form()
    fecha = local_a_utc(str(f.get("fecha", "")), str(f.get("hora", "")), request)

    def comprobar(a):
        if fecha is None:
            return "Indica la fecha y la hora"
        if not (_coordina(s) or _es_ejecutor(s, a)):
            return "Sin permiso"
        return None if a.estado in ("propuesta", "aceptada", "devuelta") else "Ya no se puede cambiar la fecha"

    def hacer(a, t):
        a.fecha_prevista = fecha
        auditar(s, "asistencia_fecha", "asistencia", a.numero, fecha=fecha.isoformat())
        return "Fecha cambiada"
    return _cambio(s, request, numero, comprobar, hacer)


@router.get("/asistencias/{numero}/parte.pdf")
def parte_pdf(numero: int, s: Sesion = Depends(sesion)):
    a = asistencia_visible(s, numero)
    if a.estado not in ("terminada", "validada"):
        raise HTTPException(404, "El parte aún no está terminado")
    t = s.db.get(Ticket, a.ticket_id)
    pdf = svc.pdf_parte(s.db, s.tenant, a, t)
    auditar(s, "parte_descargado", "asistencia", a.numero)
    s.db.commit()
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="parte_{a.numero}.pdf"'})


@router.get("/asistencias/{numero}/firma")
def ver_firma(numero: int, s: Sesion = Depends(sesion)):
    a = asistencia_visible(s, numero)
    if not a.firma_ruta:
        raise HTTPException(404)
    try:
        datos = (ajustes().almacen_ruta / a.firma_ruta).read_bytes()
    except OSError:
        raise HTTPException(404)
    return Response(datos, media_type="image/png", headers={"Cache-Control": "private, no-store"})


# ---- Coordinación ------------------------------------------------------------------------------------------------

@router.get("/coordinacion", response_class=HTMLResponse)
def coordinacion(request: Request, s: Sesion = Depends(coordina)):
    ahora = datetime.now(timezone.utc)
    from app.servicios import sedes
    cond_t = [filtro_tickets(s), sedes.vista_columna(s, Ticket.sede_id), Ticket.estado.in_(tsvc.ABIERTOS)]
    if s.rol == "supervisor":
        grupos = grupos_supervisados(s)
        cond_t.append(Ticket.grupo_id.in_(grupos) if grupos else Ticket.asignado_id == s.uid)
    cola = s.db.execute(select(Ticket).where(*cond_t, Ticket.asignado_id.is_(None)).order_by(Ticket.creado).limit(100)).scalars().all()
    tecnicos = _tecnicos_propios(s)
    if s.rol == "supervisor":
        grupos = grupos_supervisados(s)
        ids = set(s.db.execute(select(GrupoMiembro.usuario_id).where(GrupoMiembro.grupo_id.in_(grupos))).scalars()) if grupos else {s.uid}
        tecnicos = [u for u in tecnicos if u.id in ids]
    if sedes.vista(s):  # sede elegida en la cabecera: los que la atienden (la tienen asignada o no tienen ninguna)
        atienden = sedes.atienden(s.db, s.tid, sedes.vista(s))
        tecnicos = [u for u in tecnicos if u.id in atienden]
    carga = {}
    for uid, total, urgentes, vencidos in s.db.execute(select(
            Ticket.asignado_id, func.count(),
            func.count().filter(Ticket.prioridad == "urgente"),
            func.count().filter(or_((Ticket.primera_respuesta_en.is_(None)) & (Ticket.vence_respuesta < ahora), Ticket.vence_resolucion < ahora)))
            .where(Ticket.tenant_id == s.tid, Ticket.estado.in_(("nuevo", "abierto")), Ticket.asignado_id.is_not(None)).group_by(Ticket.asignado_id)).all():
        carga[uid] = {"total": total, "urgentes": urgentes, "vencidos": vencidos}
    asis = s.db.execute(select(Asistencia).where(filtro_asistencias(s), Asistencia.estado.in_(
        ("propuesta", "aceptada", "en_curso", "terminada", "rechazada", "devuelta")), sedes.vista_asistencia(s))
        .order_by(Asistencia.fecha_prevista.asc().nulls_last())).scalars().all()
    columnas = {k: [a for a in asis if a.estado in v] for k, v in {
        "Pendientes de aceptar": ("propuesta",), "Aceptadas": ("aceptada",), "En curso": ("en_curso",),
        "Partes por validar": ("terminada",), "Rechazadas o devueltas": ("rechazada", "devuelta")}.items()}
    tickets = {t.id: t for t in s.db.execute(select(Ticket).where(Ticket.id.in_({a.ticket_id for a in asis}))).scalars()}
    externas = {e.id: e for e in s.db.execute(select(EmpresaExterna).where(EmpresaExterna.tenant_id == s.tid)).scalars()}
    empresas = {e.id: e for e in s.db.execute(select(Empresa).where(Empresa.id.in_({t.empresa_id for t in cola if t.empresa_id}))).scalars()}
    # Valoraciones del equipo (30 días): el supervisor, solo las de su grupo. Conflictos: solo el administrador.
    from datetime import timedelta
    from app.servicios import conflictos
    from app.servicios import estadisticas_detalle as det
    vals = det.valoraciones(s.db, s.tenant, ahora - timedelta(days=30), ahora + timedelta(minutes=1),
                            tecnicos=[u.id for u in tecnicos] if s.rol == "supervisor" else None)
    nombres = {u.id: u.nombre for u in tecnicos}
    return plantillas.respuesta(request, "asistencias/coordinacion.html", {
        "val_desde": (tiempo_local_hoy(s) - timedelta(days=29)).isoformat(),
        "valoraciones": vals[:10], "val_por_tecnico": det.valoraciones_por_tecnico(vals, nombres), "val_total": len(vals),
        "conflictos": conflictos.lista(s.db, s.tenant) if s.rol == "admin" else [],
        "fuera_sede": sedes.fuera_por_sede(s.db, s.tid, tecnicos) if sedes.sedes_activas(s.tenant) else {},
        "cola": cola, "tecnicos": tecnicos, "carga": carga, "carga_total": {k: v.get("total", 0) for k, v in carga.items()}, "asignables": [u for u in tecnicos if puede_asignar_a(s, u)], "columnas": columnas, "tickets": tickets, "externas": externas, "empresas": empresas,
        "esperas": it.esperas(s.db, asis), "recurrentes": kb.recurrentes(s.db, s.tid), "escalados": _escalados_abiertos(s)})


def tiempo_local_hoy(s: Sesion):
    from app.servicios import tiempo
    return tiempo.hoy_local(s.tenant)


def _escalados_abiertos(s: Sesion) -> list:
    from app.modelos import Escalado
    from app.permisos import es_gestion
    if not es_gestion(s.rol):
        return []
    return s.db.execute(select(Escalado, Ticket).join(Ticket, Ticket.id == Escalado.ticket_id).where(
        Escalado.tenant_id == s.tid, Escalado.atendido_en.is_(None)).order_by(Escalado.creado)).all()


@router.get("/coordinacion/conflictos/{cid}", response_class=HTMLResponse)
def ver_conflicto(cid: str, request: Request, s: Sesion = Depends(requiere("admin"))):
    """Aviso de conflicto con lo hecho después del escalado o, si el ticket se borró, su captura. Solo el administrador."""
    from app.modelos import AvisoConflicto, Escalado
    from app.servicios import conflictos
    a = s.db.execute(select(AvisoConflicto).where(AvisoConflicto.tenant_id == s.tid, AvisoConflicto.id == _uuid(cid))).scalar_one_or_none()
    if a is None:
        raise HTTPException(404, "Aviso no encontrado")
    t = s.db.get(Ticket, a.ticket_id) if a.ticket_id else None
    e = s.db.get(Escalado, a.escalado_id) if a.escalado_id else None
    personas = {u.id: u for u in s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid)).scalars()}
    auditar(s, "aviso_conflicto_visto", "ticket", a.ticket_codigo)
    s.db.commit()
    return plantillas.respuesta(request, "asistencias/conflicto.html", {
        "a": a, "t": t, "e": e, "personas": personas, "acciones": conflictos.acciones(s.db, a, t, personas) if t else []})


@router.post("/coordinacion/conflictos/{cid}/revisado")
def revisar_conflicto(cid: str, request: Request, s: Sesion = Depends(requiere("admin"))):
    """Marcar o desmarcar como revisado: el aviso nunca se borra, solo pasa al apartado de revisados."""
    from app.modelos import AvisoConflicto
    a = s.db.execute(select(AvisoConflicto).where(AvisoConflicto.tenant_id == s.tid, AvisoConflicto.id == _uuid(cid))).scalar_one_or_none()
    if a is None:
        raise HTTPException(404, "Aviso no encontrado")
    if a.revisado_en:
        a.revisado_en, a.revisado_por_nombre = None, ""
    else:
        a.revisado_en, a.revisado_por_nombre = datetime.now(timezone.utc), s.usuario.nombre
    auditar(s, "aviso_conflicto_" + ("revisado" if a.revisado_en else "pendiente"), "ticket", a.ticket_codigo)
    s.db.commit()
    return redirigir("/coordinacion#conflictos", request, ("ok", "Marcado como revisado" if a.revisado_en else "Vuelve a estar pendiente"))


@router.post("/coordinacion/conflictos/{cid}/rgpd")
async def rgpd_conflicto(cid: str, request: Request, s: Sesion = Depends(requiere("admin"))):
    """Contacto suprimido cuyos datos están en la captura: anonimizarlos o conservarlos para reclamaciones (RGPD art. 17.3.e)."""
    from app.modelos import AvisoConflicto
    from app.servicios import conflictos
    a = s.db.execute(select(AvisoConflicto).where(AvisoConflicto.tenant_id == s.tid, AvisoConflicto.id == _uuid(cid))).scalar_one_or_none()
    if a is None:
        raise HTTPException(404, "Aviso no encontrado")
    f = await request.form()
    decision, contacto = str(f.get("decision", "")), str(f.get("contacto", ""))
    try:
        conflictos.decidir(s.db, a, contacto, decision, s.usuario)
    except ValueError as e:
        return redirigir(f"/coordinacion/conflictos/{a.id}", request, ("peligro", str(e)))
    auditar(s, f"aviso_conflicto_rgpd_{decision}", "contacto", contacto, ticket=a.ticket_codigo)
    s.db.commit()
    return redirigir(f"/coordinacion/conflictos/{a.id}", request, ("ok", "Datos del contacto anonimizados en la captura" if decision == "anonimizar"
                                                                    else "Datos conservados para posibles reclamaciones"))


@router.post("/coordinacion/asignar")
async def asignar_rapido(request: Request, s: Sesion = Depends(coordina)):
    f = await request.form()
    try:
        numero = int(str(f.get("ticket", "0")))
    except ValueError:
        numero = 0
    t = s.db.execute(select(Ticket).where(filtro_tickets(s), Ticket.numero == numero)).scalar_one_or_none()
    u = s.db.get(Usuario, _uuid(f.get("usuario")))
    if t is None or not puede_asignar(s, t) or u is None or not puede_asignar_a(s, u):
        return redirigir("/coordinacion", request, ("aviso", "No se ha podido asignar"))
    tsvc.asignar(s.db, s.tenant, t, u, actor=s.usuario)
    auditar(s, "ticket_asignado", "ticket", t.numero, a=u.nombre)
    s.db.commit()
    return redirigir("/coordinacion", request, ("ok", f"{t.codigo} asignado a {u.nombre}"))
