"""Tickets del personal: listado con filtros, alta, ficha, respuestas, propiedades, cronómetro y tiempo."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, or_, select

from app.contexto import Sesion, requiere
from app.modelos import (
    NIVELES_CONTACTO, PRIORIDADES, Adjunto, Asistencia, Cita, Contacto, Empresa, Grupo, GrupoMiembro, Mensaje, RegistroTiempo,
    RespuestaPredefinida, Sede, Ticket, Usuario,
)
from app.permisos import ROLES_STAFF, es_gestion, filtro_tickets, puede_asignar, puede_asignar_a, puede_editar_ticket
from app.seguridad.sesiones import verificar_csrf
from app.servicios import adjuntos as adj
from app.servicios import tickets as svc
from app.servicios import tiempo
from app.servicios.auditoria import auditar
from app.web import local_a_utc, plantillas, redirigir

from app.servicios.preferencias import lateral_ficha  # noqa: E402

router = APIRouter(dependencies=[Depends(verificar_csrf)])
staff = requiere(*ROLES_STAFF)
POR_PAGINA = 50


def ticket_visible(s: Sesion, numero: int) -> Ticket:
    # También por el número que tenía antes de renumerar (enlaces y correos antiguos): nunca coincide con uno actual.
    t = s.db.execute(select(Ticket).where(filtro_tickets(s), or_(Ticket.numero == numero, Ticket.numero_anterior == numero))).scalar_one_or_none()
    if t is None:
        raise HTTPException(404, "Este ticket no existe o no tienes acceso")
    return t


def _uuid(v) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None


def _reclamacion_abierta(s: Sesion, t: Ticket):
    """Reclamación del cliente pendiente (escalado externo, 0.27.0) y quién la pidió, para el aviso de la ficha."""
    from app.servicios import reclamaciones as rec
    e = rec.abierta(s.db, t) if rec.disponible(s.tenant) else None
    return (e, s.db.get(Usuario, e.por_id) if e and e.por_id else None) if e else None


def _personal(s: Sesion) -> list[Usuario]:
    return list(s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.activo.is_(True),
                                                   Usuario.rol.in_(ROLES_STAFF)).order_by(Usuario.nombre)).scalars())


def _categoria(s: Sesion, valor) -> uuid.UUID | None:
    """Solo una categoría de esta empresa de soporte."""
    from app.modelos import Categoria
    cid = _uuid(valor)
    c = s.db.get(Categoria, cid) if cid else None
    return c.id if c is not None and c.tenant_id == s.tid else None


def _categorias(s: Sesion) -> list:
    from app.servicios import categorias as cats
    return cats.lista(s.db, s.tenant)


def _grupos(s: Sesion) -> list[Grupo]:
    return list(s.db.execute(select(Grupo).where(Grupo.tenant_id == s.tid, Grupo.activo.is_(True)).order_by(Grupo.nombre)).scalars())


# ---- Listado ----------------------------------------------------------------------------------------------------

# Vistas del selector junto a «Nuevo ticket» y, además, las del panel de filtros. La última elegida se recuerda.
# Orden del usuario (19/10/2026): «Sin filtros (todos)» primero; «Abiertos + sin asignar» = MIS abiertos + los de nadie.
VISTAS = {"todos": "Sin filtros (todos)", "mios": "Mis tickets", "mios_sin": "Mis tickets + sin asignar", "abiertos": "Abiertos + sin asignar"}
VISTAS_FILTRO = VISTAS | {"sin_asignar": "Solo sin asignar", "vencidos": "Fuera de plazo"}


@router.get("/tickets", response_class=HTMLResponse)
def listado(request: Request, s: Sesion = Depends(staff)):
    q = request.query_params
    prefs = s.usuario.preferencias or {}
    pedida = q.get("vista", "")
    vista = pedida if pedida in VISTAS_FILTRO else prefs.get("vista_tickets") if prefs.get("vista_tickets") in VISTAS_FILTRO else (
        "mios" if s.rol == "tecnico" else "abiertos")
    if pedida in VISTAS_FILTRO and prefs.get("vista_tickets") != pedida:
        s.usuario.preferencias = {**prefs, "vista_tickets": pedida}
        s.db.commit()
    estados = [e for e in q.getlist("estado") if e in svc.NOMBRES_ESTADO]
    prioridades = [p for p in q.getlist("prioridad") if p in PRIORIDADES]
    asignados = [x for x in (_uuid(a) for a in q.getlist("asignado")) if x] + (["nadie"] if "nadie" in q.getlist("asignado") else [])
    grupos = [x for x in (_uuid(g) for g in q.getlist("grupo")) if x]
    origenes = [o for o in q.getlist("origen") if o in svc.NOMBRES_ORIGEN]
    categorias_f = [x for x in (_uuid(c) for c in q.getlist("categoria")) if x] + (["sin"] if "sin" in q.getlist("categoria") else [])
    empresa_id = _uuid(q.get("empresa"))
    externa_id = _uuid(q.get("externa"))   # 0.27.1: tickets con asistencias de esa subcontrata (desde Subcontratas)
    from app import vocabulario
    con_sedes = vocabulario.sedes_activas(s.tenant)
    sedes_f = [x for x in (_uuid(v) for v in q.getlist("sede")) if x] if con_sedes else []
    texto = (q.get("q") or "").strip()[:100]
    try:
        pagina = max(1, int(q.get("pagina", "1")))
    except ValueError:
        pagina = 1

    from app.servicios import sedes as sedes_svc
    cond = [filtro_tickets(s), sedes_svc.vista_columna(s, Ticket.sede_id)]
    if vista == "mios":
        cond.append(Ticket.asignado_id == s.uid)
    if vista == "mios_sin":
        cond.append(or_(Ticket.asignado_id == s.uid, Ticket.asignado_id.is_(None) & Ticket.estado.in_(svc.ABIERTOS)))
    if vista == "abiertos":
        cond.append(or_(Ticket.asignado_id == s.uid, Ticket.asignado_id.is_(None)))
        if not estados:
            cond.append(Ticket.estado.in_(svc.ABIERTOS))
    if vista == "sin_asignar":
        cond += [Ticket.asignado_id.is_(None), Ticket.estado.in_(svc.ABIERTOS)]
    if vista == "vencidos":
        ahora = datetime.now(timezone.utc)
        cond += [Ticket.estado.in_(("nuevo", "abierto")), or_(
            (Ticket.primera_respuesta_en.is_(None)) & (Ticket.vence_respuesta < ahora), Ticket.vence_resolucion < ahora)]
    if estados:
        cond.append(Ticket.estado.in_(estados))
    if prioridades:
        cond.append(Ticket.prioridad.in_(prioridades))
    if asignados:
        ids = [a for a in asignados if a != "nadie"]
        opciones = []
        if ids:
            opciones.append(Ticket.asignado_id.in_(ids))
        if "nadie" in asignados:
            opciones.append(Ticket.asignado_id.is_(None))
        cond.append(or_(*opciones))
    if grupos:
        cond.append(Ticket.grupo_id.in_(grupos))
    if origenes:
        cond.append(Ticket.origen.in_(origenes))
    if categorias_f:
        ids = [c for c in categorias_f if c != "sin"]
        opciones = ([Ticket.categoria_id.in_(ids)] if ids else []) + ([Ticket.categoria_id.is_(None)] if "sin" in categorias_f else [])
        cond.append(or_(*opciones))
    if empresa_id:
        cond.append(Ticket.empresa_id == empresa_id)
    externa_f = None
    if externa_id:
        from app.modelos import Asistencia, EmpresaExterna
        externa_f = s.db.execute(select(EmpresaExterna).where(EmpresaExterna.tenant_id == s.tid, EmpresaExterna.id == externa_id)).scalar_one_or_none()
        if externa_f is not None:
            cond.append(Ticket.id.in_(select(Asistencia.ticket_id).where(
                Asistencia.tenant_id == s.tid, Asistencia.externa_id == externa_id, Asistencia.estado.not_in(("anulada", "rechazada")))))
    if sedes_f:  # IT interno: tickets de esas sedes (0.23.0: la sede es del ticket; de partida, la de su departamento)
        cond.append(Ticket.sede_id.in_(sedes_f))
    if texto:
        patron = f"%{texto.replace('%', '').replace('_', '')}%"
        opciones = [Ticket.asunto.ilike(patron),
                    Ticket.contacto_id.in_(select(Contacto.id).where(Contacto.tenant_id == s.tid, or_(Contacto.nombre.ilike(patron), Contacto.email.ilike(patron)))),
                    Ticket.empresa_id.in_(select(Empresa.id).where(Empresa.tenant_id == s.tid, Empresa.nombre.ilike(patron)))]
        opciones.append(Ticket.codigo.ilike(patron))
        if texto.lstrip("#").isdigit() and len(texto.lstrip("#")) <= 9:
            opciones += [Ticket.numero == int(texto.lstrip("#")), Ticket.numero_anterior == int(texto.lstrip("#"))]
        cond.append(or_(*opciones))

    total = s.db.execute(select(func.count()).select_from(Ticket).where(*cond)).scalar()
    orden = {"urgentes": [Ticket.prioridad.desc()], "antiguos": [Ticket.creado.asc()]}.get(q.get("orden", ""), [Ticket.actualizado.desc()])
    if q.get("orden") == "urgentes":
        from sqlalchemy import case
        orden = [case({"urgente": 0, "alta": 1, "media": 2, "baja": 3}, value=Ticket.prioridad), Ticket.vence_resolucion.asc().nulls_last()]
    tickets = s.db.execute(select(Ticket).where(*cond).order_by(*orden).limit(POR_PAGINA).offset((pagina - 1) * POR_PAGINA)).scalars().all()

    empresas = {e.id: e for e in s.db.execute(select(Empresa).where(Empresa.id.in_({t.empresa_id for t in tickets if t.empresa_id}))).scalars()}
    contactos = {c.id: c for c in s.db.execute(select(Contacto).where(Contacto.id.in_({t.contacto_id for t in tickets if t.contacto_id}))).scalars()}
    personal = _personal(s)
    nombres = {u.id: u.nombre for u in personal}
    # Recuentos del árbol de filtros (sobre lo que la persona puede ver)
    base_cuenta = [filtro_tickets(s), sedes_svc.vista_columna(s, Ticket.sede_id)]
    cuenta_estado = dict(s.db.execute(select(Ticket.estado, func.count()).where(*base_cuenta).group_by(Ticket.estado)).all())
    cuenta_prioridad = dict(s.db.execute(select(Ticket.prioridad, func.count()).where(*base_cuenta, Ticket.estado.in_(svc.ABIERTOS)).group_by(Ticket.prioridad)).all())
    sin_vista = [(k, v) for k, v in q.multi_items() if k not in ("pagina",)]
    from urllib.parse import urlencode
    url_pag = "/tickets?" + urlencode(sin_vista) + ("&" if sin_vista else "")
    from app.modelos import Escalado
    escalados = set(s.db.execute(select(Escalado.ticket_id).where(Escalado.ticket_id.in_([t.id for t in tickets]),
                                                                 Escalado.atendido_en.is_(None))).scalars()) if tickets else set()
    return plantillas.respuesta(request, "tickets/lista.html", {
        "tickets": tickets, "total": total, "pagina": pagina, "por_pagina": POR_PAGINA, "url_pag": url_pag, "escalados": escalados,
        "empresas": empresas, "contactos": contactos, "nombres": nombres, "personal": personal, "grupos": _grupos(s),
        "asignables": asignables(s), "puede_repartir": {t.id for t in tickets if puede_asignar(s, t)},
        "categorias": _categorias(s), "VISTAS": VISTAS, "VISTAS_FILTRO": VISTAS_FILTRO,
        "filtros_plegados": bool(prefs.get("filtros_tickets_plegados")),
        # Filtro por empresa (p. ej. desde «Abiertos» en Empresas): se ve en los filtros y se quita desmarcándolo.
        "empresa_f": s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, Empresa.id == empresa_id)).scalar_one_or_none() if empresa_id else None,
        "externa_f": externa_f,
        "sedes": sedes_svc.disponibles(s) if con_sedes and not sedes_svc.vista(s) else [],
        "f": {"vista": vista, "estados": estados, "prioridades": prioridades, "asignados": [str(a) for a in asignados],
              "grupos": [str(g) for g in grupos], "origenes": origenes, "categorias": [str(c) for c in categorias_f], "sedes": [str(x) for x in sedes_f],
              "q": texto, "orden": q.get("orden", "")},
        "cuenta_estado": cuenta_estado, "cuenta_prioridad": cuenta_prioridad, "gestion": es_gestion(s.rol),
        # IT interno con sedes: la sede de cada ticket (con «Todas» en la cabecera) y quién no la atiende (menú de asignar).
        "nombres_sede": sedes_svc.nombres(s.db, s.tid) if con_sedes and not sedes_svc.vista(s) else {},
        "fuera_sede": sedes_svc.fuera_por_sede(s.db, s.tid, personal) if con_sedes else {}})


# ---- Alta -------------------------------------------------------------------------------------------------------

@router.get("/tickets/nuevo", response_class=HTMLResponse)
def form_nuevo(request: Request, s: Sesion = Depends(staff)):
    empresas = s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, Empresa.activo.is_(True)).order_by(Empresa.nombre)).scalars().all()
    from app.servicios import sedes as sedes_svc
    return plantillas.respuesta(request, "tickets/nuevo.html", {"categorias": _categorias(s), "sedes": sedes_svc.disponibles(s),
        "sede_vista": sedes_svc.vista(s),
        "empresas": empresas, "grupos": _grupos(s), "personal": _personal(s), "puede_asignar": s.rol in ("admin", "coordinador", "supervisor")})


@router.get("/tickets/contactos", response_class=HTMLResponse)
def contactos_de_empresa(request: Request, empresa: str = "", empresa_id: str = "", s: Sesion = Depends(staff)):
    # El desplegable del alta envía «empresa_id» (su nombre en el formulario).
    eid = _uuid(empresa_id or empresa)
    lista = []
    if eid:
        lista = s.db.execute(select(Contacto).where(Contacto.tenant_id == s.tid, Contacto.empresa_id == eid,
                                                    Contacto.activo.is_(True), Contacto.bloqueado_en.is_(None)).order_by(Contacto.nombre)).scalars().all()
    return plantillas.respuesta(request, "tickets/_opciones_contacto.html", {"contactos": lista})


async def _guardar_adjuntos(s: Sesion, formulario, **destino) -> list[str]:
    errores = []
    for f in formulario.getlist("adjuntos"):
        if not getattr(f, "filename", ""):
            continue
        datos = await f.read()
        try:
            adj.guardar(s.db, s.tenant, f.filename, datos, subido_por_id=s.uid, **destino)
        except adj.AdjuntoNoValido as e:
            errores.append(f"{f.filename}: {e}")
    return errores


@router.post("/tickets/nuevo")
async def crear(request: Request, s: Sesion = Depends(staff)):
    f = await request.form()
    asunto = str(f.get("asunto", "")).strip()
    cuerpo = str(f.get("descripcion", "")).strip()
    if not asunto:
        return redirigir("/tickets/nuevo", request, ("peligro", "Escribe el asunto"))
    empresa = None
    if f.get("empresa_nueva"):
        from app.servicios import plan
        try:
            plan.comprobar_empresas(s.db, s.tenant)
        except plan.LimitePlan as e:
            return redirigir("/tickets/nuevo", request, ("aviso", f"{e}: elige una que ya exista"))
        nombre = str(f.get("empresa_nueva")).strip()[:160]
        empresa = Empresa(tenant_id=s.tid, nombre=nombre)
        s.db.add(empresa)
        s.db.flush()
        auditar(s, "empresa_creada", "empresa", empresa.id, nombre=nombre)
    elif _uuid(f.get("empresa_id")):
        empresa = s.db.get(Empresa, _uuid(f.get("empresa_id")))
        if empresa is None or empresa.tenant_id != s.tid:
            empresa = None
    contacto = None
    if str(f.get("contacto_nombre", "")).strip():
        email = str(f.get("contacto_email", "")).strip().lower()[:254]
        contacto = Contacto(tenant_id=s.tid, empresa_id=empresa.id if empresa else None, nombre=str(f.get("contacto_nombre")).strip()[:120],
                            email=email, telefono=str(f.get("contacto_telefono", "")).strip()[:40])
        s.db.add(contacto)
        s.db.flush()
        auditar(s, "contacto_creado", "contacto", contacto.id)
    elif _uuid(f.get("contacto_id")):
        contacto = s.db.get(Contacto, _uuid(f.get("contacto_id")))
        if contacto is None or contacto.tenant_id != s.tid or contacto.bloqueado_en:
            contacto = None
    asignado = None
    if s.rol in ("admin", "coordinador", "supervisor") and _uuid(f.get("asignado_id")):
        asignado = s.db.get(Usuario, _uuid(f.get("asignado_id")))
        if asignado is None or asignado.tenant_id != s.tid or asignado.rol not in ROLES_STAFF:
            asignado = None
    elif f.get("asignarme") == "1":
        asignado = s.usuario
    grupo_id = _uuid(f.get("grupo_id"))
    if grupo_id and s.db.get(Grupo, grupo_id) is None:
        grupo_id = None
    origen = str(f.get("origen", "telefono"))
    sede_id = None
    if _uuid(f.get("sede_id")):  # IT interno con sedes: elegida a mano (si no, la del departamento)
        from app.servicios import sedes as sedes_svc
        sede_id = _uuid(f.get("sede_id")) if _uuid(f.get("sede_id")) in {x.id for x in sedes_svc.disponibles(s)} else None
    t = svc.crear_ticket(s.db, s.tenant, asunto=asunto, cuerpo=cuerpo, origen=origen if origen in ("telefono", "manual", "correo") else "manual",
                         contacto=contacto, empresa=empresa, prioridad=str(f.get("prioridad", "")) or None,
                         tipo=str(f.get("tipo", "incidencia")), grupo_id=grupo_id, asignado=asignado, creado_por=s.usuario,
                         avisar_cliente=f.get("avisar_cliente") == "1", categoria_id=_categoria(s, f.get("categoria_id")), sede_id=sede_id)
    primero = s.db.execute(select(Mensaje).where(Mensaje.ticket_id == t.id)).scalars().first()
    errores = await _guardar_adjuntos(s, f, ticket_id=t.id, mensaje_id=primero.id if primero else None)
    errores += svc.poner_varias(s.db, s.tenant, t, str(f.get("copia", "")), puesto_por=s.usuario.nombre,
                                avisar=f.get("avisar_cliente") == "1")
    auditar(s, "ticket_creado", "ticket", t.numero)
    s.db.commit()
    aviso = ("aviso", f"Ticket {t.codigo} creado. " + "; ".join(errores)) if errores else ("ok", f"Ticket {t.codigo} creado")
    return redirigir(f"/tickets/{t.numero}", request, aviso)


# ---- Ficha ----------------------------------------------------------------------------------------------------------

@router.get("/tickets/ir/{ticket_id}")
def ir_a_ticket(ticket_id: str, request: Request, s: Sesion = Depends(staff)):
    t = s.db.execute(select(Ticket).where(filtro_tickets(s), Ticket.id == _uuid(ticket_id))).scalar_one_or_none()
    if t is None:
        raise HTTPException(404, "Este ticket no existe o no tienes acceso")
    return redirigir(f"/tickets/{t.numero}", request)


@router.get("/tickets/{numero}", response_class=HTMLResponse)
def ficha(numero: int, request: Request, s: Sesion = Depends(staff)):
    t = ticket_visible(s, numero)
    if t.numero != numero:  # enlace con el número de antes de renumerar
        return RedirectResponse(f"/tickets/{t.numero}", status_code=302)
    mensajes = s.db.execute(select(Mensaje).where(Mensaje.ticket_id == t.id).order_by(Mensaje.creado)).scalars().all()
    adjuntos = s.db.execute(select(Adjunto).where(Adjunto.ticket_id == t.id).order_by(Adjunto.creado)).scalars().all()
    por_mensaje: dict = {}
    for a in adjuntos:
        por_mensaje.setdefault(a.mensaje_id, []).append(a)
    empresa = s.db.get(Empresa, t.empresa_id) if t.empresa_id else None
    contacto = s.db.get(Contacto, t.contacto_id) if t.contacto_id else None
    registros = s.db.execute(select(RegistroTiempo).where(RegistroTiempo.ticket_id == t.id).order_by(RegistroTiempo.inicio.desc())).scalars().all()
    nombres = {u.id: u.nombre for u in _personal(s)}
    asistencias = s.db.execute(select(Asistencia).where(Asistencia.ticket_id == t.id).order_by(Asistencia.creado.desc())).scalars().all()
    citas = s.db.execute(select(Cita).where(Cita.ticket_id == t.id).order_by(Cita.inicio)).scalars().all()
    predefinidas = s.db.execute(select(RespuestaPredefinida).where(
        RespuestaPredefinida.tenant_id == s.tid, or_(RespuestaPredefinida.compartida.is_(True), RespuestaPredefinida.creado_por_id == s.uid))
        .order_by(RespuestaPredefinida.titulo)).scalars().all()
    crono = tiempo.cronometro_en(s.db, s.tid, s.uid, t.id)
    autores = {m.autor_contacto_id for m in mensajes if m.autor_contacto_id}
    directivos = set(s.db.execute(select(Contacto.id).where(Contacto.id.in_(autores), Contacto.nivel == "directivo")).scalars()) if autores else set()
    # Notas internas de coordinación o administración en un ticket asignado a otra persona: en rojo, para que el técnico las vea.
    notas_gestion = svc.autores_de_coordinacion(s.db, t, mensajes)
    from app.servicios import marcas as mk
    fusionados = s.db.execute(select(Ticket).where(Ticket.tenant_id == s.tid, Ticket.fusionado_en_id == t.id).order_by(Ticket.numero)).scalars().all()
    fusionado_en = s.db.get(Ticket, t.fusionado_en_id) if t.fusionado_en_id else None
    escalado = mk.escalado_abierto(s.db, t)
    escalado_por = s.db.get(Usuario, escalado.por_id) if escalado and escalado.por_id else None
    destacado, seguido = mk.marca(s.db, s.uid, t, "destacado"), mk.marca(s.db, s.uid, t, "seguimiento")
    if seguido is not None:
        # Al abrir un ticket que sigue, sus novedades pasan a leídas.
        from sqlalchemy import update
        from app.modelos import TicketNovedad
        s.db.execute(update(TicketNovedad).where(TicketNovedad.usuario_id == s.uid, TicketNovedad.ticket_id == t.id,
                                                 TicketNovedad.leida.is_(False)).values(leida=True))
        s.db.commit()
    bolsa = tiempo.consumo_bolsa(s.db, s.tenant, empresa) if empresa and empresa.bolsa_minutos else None
    return plantillas.respuesta(request, "tickets/ficha.html", {
        "t": t, "mensajes": mensajes, "por_mensaje": por_mensaje, "empresa": empresa, "contacto": contacto,
        "registros": registros, "nombres": nombres, "asistencias": asistencias, "citas": citas, "predefinidas": predefinidas,
        "autorizadores": _autorizadores(s, t), "NIVELES_CONTACTO": NIVELES_CONTACTO,
        "crono": crono, "crono_seg": tiempo.segundos(crono) if crono else 0, "directivos": directivos, "notas_gestion": notas_gestion,
        "personal": asignables(s) + [u for u in _personal(s) if u.id == t.asignado_id and not puede_asignar_a(s, u)],
        "fusionados": fusionados, "fusionado_en": fusionado_en,
        "escalado": escalado, "escalado_por": escalado_por, "reclamacion": _reclamacion_abierta(s, t), "destacado": destacado, "seguido": seguido, "TIPOS_ESCALADO": mk.TIPOS_ESCALADO,
        "lat": lateral_ficha(s.usuario.preferencias),
        "puede_atender": bool(escalado) and mk.puede_atender(s.rol, escalado), "puede_seguir": s.rol in mk.ROLES_SEGUIMIENTO, "grupos": _grupos(s),
        "categorias": _categorias(s),
        "puede_asignar": puede_asignar(s, t), "total_min": sum(r.minutos for r in registros), "bolsa": bolsa,
        "puede_cola": s.rol == "tecnico" and t.asignado_id is None and bool((s.tenant.ajustes or {}).get("tecnicos_ven_cola")),
        "gestion": es_gestion(s.rol), "hoy": tiempo.hoy_local(s.tenant).isoformat()} | _it_ticket(s, t) | _kb_ia(s, t) | _proyecto(s, t, empresa)
        | copias_ctx(s, t) | _sede_ticket(s, t))


def _sede_ticket(s: Sesion, t: Ticket) -> dict:
    """IT interno con sedes: la sede del ticket, las que puede elegir y quién NO atiende esa sede (en el menú de asignar
    va aparte, al final, marcado «otra sede»)."""
    from app import vocabulario
    from app.servicios import sedes as sedes_svc
    if not vocabulario.sedes_activas(s.tenant):
        return {"sede_ticket": None, "sedes_elegibles": [], "fuera_sede": []}
    atienden = sedes_svc.atienden(s.db, s.tid, t.sede_id) if t.sede_id else None
    return {"sede_ticket": s.db.get(Sede, t.sede_id) if t.sede_id else None, "sedes_elegibles": sedes_svc.disponibles(s),
            "fuera_sede": [u.id for u in _personal(s) if atienden is not None and u.rol != "admin" and u.id not in atienden]}


@router.post("/tickets/{numero}/sede")
async def cambiar_sede(numero: int, request: Request, s: Sesion = Depends(staff)):
    """IT interno con sedes (0.23.0): la sede del ticket (de partida, la de su departamento). Solo a una de las suyas."""
    from app import vocabulario
    from app.servicios import sedes as sedes_svc
    t = ticket_visible(s, numero)
    if not vocabulario.sedes_activas(s.tenant) or not puede_editar_ticket(s, t):
        raise HTTPException(403, "No tienes permiso para esto")
    f = await request.form()
    nueva = _uuid(f.get("sede_id"))
    if nueva is not None and nueva not in {x.id for x in sedes_svc.disponibles(s)}:
        return redirigir(f"/tickets/{t.numero}", request, ("aviso", "Esa sede no es de las tuyas"))
    if nueva != t.sede_id:
        antes = s.db.get(Sede, t.sede_id) if t.sede_id else None
        despues = s.db.get(Sede, nueva) if nueva else None
        t.sede_id = nueva
        svc.mensaje_sistema(s.db, t, f"Sede: {antes.nombre if antes else 'sin sede'} → {despues.nombre if despues else 'sin sede'} ({s.usuario.nombre})")
        auditar(s, "ticket_sede", "ticket", t.numero, antes=str(antes.id if antes else ""), despues=str(nueva or ""))
        s.db.commit()
    return redirigir(f"/tickets/{t.numero}", request, ("ok", "Sede cambiada"))


def copias_ctx(s: Sesion, t: Ticket) -> dict:
    """Personas en copia y contactos de la empresa del ticket que se pueden añadir (sugerencias del campo de correo)."""
    copias = svc.copias_de(s.db, t)
    ya = {c.email for c in copias}
    candidatos = []
    if t.empresa_id:
        candidatos = [c for c in s.db.execute(select(Contacto).where(
            Contacto.tenant_id == s.tid, Contacto.empresa_id == t.empresa_id, Contacto.activo.is_(True),
            Contacto.bloqueado_en.is_(None), Contacto.email != "").order_by(Contacto.nombre).limit(200)).scalars()
            if c.id != t.contacto_id and c.email.lower() not in ya]
    return {"copias": copias, "candidatos_copia": candidatos, "puede_quitar": lambda c: True}


@router.post("/tickets/{numero}/copias")
async def poner_copia(numero: int, request: Request, s: Sesion = Depends(staff)):
    t = ticket_visible(s, numero)
    f = await request.form()
    try:
        c = svc.poner_en_copia(s.db, s.tenant, t, str(f.get("email", "")), str(f.get("nombre", "")), puesto_por=s.usuario.nombre)
    except svc.ErrorCopia as e:
        return redirigir(f"/tickets/{numero}#copias", request, ("aviso", str(e)))
    auditar(s, "ticket_copia_anadida", "ticket", t.numero, email=c.email)
    s.db.commit()
    return redirigir(f"/tickets/{numero}#copias", request, ("ok", f"{c.email} en copia: le hemos avisado por correo"))


@router.post("/tickets/{numero}/copias/{copia_id}/quitar")
def quitar_copia(numero: int, copia_id: str, request: Request, s: Sesion = Depends(staff)):
    t = ticket_visible(s, numero)
    cid = _uuid(copia_id)
    try:
        if cid is None:
            raise svc.ErrorCopia("Esa persona ya no está en copia")
        svc.quitar_copia(s.db, t, cid, s.usuario.nombre)
    except svc.ErrorCopia as e:
        return redirigir(f"/tickets/{numero}#copias", request, ("aviso", str(e)))
    auditar(s, "ticket_copia_quitada", "ticket", t.numero, copia=str(cid))
    s.db.commit()
    return redirigir(f"/tickets/{numero}#copias", request, ("ok", "Quitado de la copia"))


def _kb_ia(s: Sesion, t: Ticket) -> dict:
    """Base de conocimiento (artículos enlazados y parecidos) y estado del asistente de IA."""
    from app.servicios import conocimiento as kb
    from app.servicios import ia
    falta = ia.falta(s.tenant, s.usuario)
    return {"kb": kb.relacionados(s.db, t), "kb_pct": kb.porcentaje_acierto, "ia_ok": not falta,
            "ia_falta": falta if s.rol == "admin" or not ia.falta(s.tenant) else "El asistente de IA no está disponible (lo activa el administrador).",
            "ia_proveedor": ia.NOMBRE_CORTO.get(ia.configuracion(s.tenant)["proveedor"], "")}


def _it_ticket(s: Sesion, t: Ticket) -> dict:
    """Equipos y pedidos del ticket (Gestión IT)."""
    from app.modelos import ESTADOS_EQUIPO, ESTADOS_PEDIDO, Equipo, TicketEquipo
    from app.rutas.it import pedidos_de_ticket
    from app.servicios.it import nombre_equipo
    ids = select(TicketEquipo.equipo_id).where(TicketEquipo.ticket_id == t.id)
    equipos = s.db.execute(select(Equipo).where(Equipo.id.in_(ids)).order_by(Equipo.tipo)).scalars().all()
    ya = {e.id for e in equipos}
    del_cliente = [e for e in s.db.execute(select(Equipo).where(Equipo.tenant_id == s.tid, Equipo.empresa_id == t.empresa_id, Equipo.estado != "retirado")
                                           .order_by(Equipo.tipo, Equipo.modelo).limit(300)).scalars() if e.id not in ya] if t.empresa_id else []
    return {"equipos_t": equipos, "equipos_cliente": del_cliente, "pedidos_t": pedidos_de_ticket(s, t), "ESTADOS_EQ": ESTADOS_EQUIPO,
            "ESTADOS_PED": ESTADOS_PEDIDO, "nombre_equipo": nombre_equipo}


@router.post("/tickets/{numero}/responder")
async def responder(numero: int, request: Request, s: Sesion = Depends(staff)):
    t = ticket_visible(s, numero)
    f = await request.form()
    cuerpo = str(f.get("cuerpo", "")).strip()
    tiene_archivos = any(getattr(x, "filename", "") for x in f.getlist("adjuntos"))
    if not cuerpo and not tiene_archivos:
        return redirigir(f"/tickets/{numero}", request, ("aviso", "Escribe la respuesta"))
    interno = f.get("tipo") == "interno"
    if t.contacto_id is None and not interno:
        interno = False
    nuevo_estado = str(f.get("estado_despues", ""))
    if nuevo_estado in svc.ESPERAS and not str(f.get("motivo", "")).strip():
        return redirigir(f"/tickets/{numero}#responder", request, ("aviso", f"Indica el motivo para «{svc.NOMBRES_ESTADO[nuevo_estado]}»: no se ha enviado"))
    # Los nuevos en copia reciben ya esta respuesta; si es una nota interna, solo el aviso de que están en copia.
    errores = svc.poner_varias(s.db, s.tenant, t, str(f.get("copia", "")), puesto_por=s.usuario.nombre, avisar=interno)
    m = svc.responder(s.db, s.tenant, t, cuerpo or "(adjuntos)", usuario=s.usuario, interno=interno)
    s.db.flush()
    errores += await _guardar_adjuntos(s, f, ticket_id=t.id, mensaje_id=m.id, interno=interno)
    if nuevo_estado in svc.NOMBRES_ESTADO and nuevo_estado != "resuelto":
        svc.cambiar_estado(s.db, s.tenant, t, nuevo_estado, s.usuario, motivo=str(f.get("motivo", "")))
    s.db.commit()
    aviso = ("aviso", "Enviado, pero no se adjuntó: " + "; ".join(errores)) if errores else ("ok", "Nota interna guardada" if interno else "Respuesta enviada")
    if nuevo_estado == "resuelto" and t.estado != "resuelto":
        return redirigir(f"/tickets/{numero}/resolver", request, ("info", aviso[1] + ". Ahora elige cómo comunicar que está resuelto"))
    from app.servicios import fichajes
    if not errores and (falta := fichajes.sin_fichar(s.db, s.tenant, s.usuario)):
        aviso = ("aviso", aviso[1] + ". " + falta)
    return redirigir(f"/tickets/{numero}", request, aviso)


@router.post("/tickets/{numero}/propiedades")
async def propiedades(numero: int, request: Request, s: Sesion = Depends(staff)):
    t = ticket_visible(s, numero)
    f = await request.form()
    cambios = {}
    estado = str(f.get("estado", t.estado))
    a_resolver = estado == "resuelto" and t.estado != "resuelto"
    if a_resolver:
        estado = t.estado  # se resuelve en su pantalla: encuesta o resumen
    if estado in svc.NOMBRES_ESTADO and (estado != t.estado or (estado in svc.ESPERAS and str(f.get("motivo", "")).strip() != t.motivo_espera)):
        try:
            svc.cambiar_estado(s.db, s.tenant, t, estado, s.usuario, motivo=str(f.get("motivo", "")))
        except svc.ErrorEstado as e:
            s.db.rollback()
            return redirigir(f"/tickets/{numero}", request, ("aviso", str(e)))
        cambios["estado"] = estado
    prioridad = str(f.get("prioridad", t.prioridad))
    if prioridad != t.prioridad and prioridad in PRIORIDADES:
        svc.cambiar_prioridad(s.db, s.tenant, t, prioridad, s.usuario)
        cambios["prioridad"] = prioridad
    tipo = str(f.get("tipo", t.tipo))
    if tipo in svc.NOMBRES_TIPO and tipo != t.tipo:
        t.tipo = tipo
        cambios["tipo"] = tipo
        svc.mensaje_sistema(s.db, t, f"Tipo: {svc.NOMBRES_TIPO[tipo]} ({s.usuario.nombre})")
    if "categoria_id" in f:
        categoria = _categoria(s, f.get("categoria_id"))
        if categoria != t.categoria_id:
            t.categoria_id = categoria
            cambios["categoria"] = str(categoria or "")
            from app.modelos import Categoria
            cat = s.db.get(Categoria, categoria) if categoria else None
            svc.mensaje_sistema(s.db, t, f"Categoría: {cat.nombre if cat else 'sin categoría'} ({s.usuario.nombre})")
    t.etiquetas = str(f.get("etiquetas", t.etiquetas)).strip()[:300]
    if puede_asignar(s, t):
        grupo_id = _uuid(f.get("grupo_id"))
        if (grupo_id is None or s.db.get(Grupo, grupo_id) is not None) and grupo_id != t.grupo_id:
            t.grupo_id = grupo_id
            cambios["grupo"] = str(grupo_id)
            g = s.db.get(Grupo, grupo_id) if grupo_id else None
            svc.mensaje_sistema(s.db, t, f"Grupo: {g.nombre if g else 'ninguno'} ({s.usuario.nombre})")
        asignado_id = _uuid(f.get("asignado_id"))
        if asignado_id != t.asignado_id:
            u = s.db.get(Usuario, asignado_id) if asignado_id else None
            if puede_asignar_a(s, u):
                svc.asignar(s.db, s.tenant, t, u, actor=s.usuario)
                cambios["asignado"] = u.nombre if u else ""
    if cambios:
        auditar(s, "ticket_modificado", "ticket", t.numero, **cambios)
    s.db.commit()
    if a_resolver:
        return redirigir(f"/tickets/{numero}/resolver", request, ("info", "Elige cómo comunicar al cliente que está resuelto"))
    return redirigir(f"/tickets/{numero}", request, ("ok", "Cambios guardados"))


@router.post("/tickets/{numero}/asignarme")
def asignarme(numero: int, request: Request, s: Sesion = Depends(staff)):
    t = ticket_visible(s, numero)
    if t.asignado_id is not None and not puede_asignar(s, t):
        return redirigir(f"/tickets/{numero}", request, ("aviso", "Ya está asignado"))
    svc.asignar(s.db, s.tenant, t, s.usuario, actor=s.usuario)
    auditar(s, "ticket_asignado_a_si", "ticket", t.numero)
    s.db.commit()
    return redirigir(_volver_a(request, f"/tickets/{numero}"), request, ("ok", f"{t.codigo} asignado a ti"))


@router.post("/tickets/{numero}/asignar")
async def asignar_a(numero: int, request: Request, s: Sesion = Depends(staff)):
    """Asignar o reasignar desde la lista o la ficha, según la jerarquía (permisos.ASIGNA_A)."""
    t = ticket_visible(s, numero)
    f = await request.form()
    u = s.db.get(Usuario, _uuid(f.get("usuario"))) if f.get("usuario") else None
    destino = _volver_a(request, f"/tickets/{numero}")
    if not puede_asignar(s, t) or u is None or not puede_asignar_a(s, u):
        return redirigir(destino, request, ("aviso", "No puedes asignar este ticket a esa persona"))
    if t.asignado_id is not None and s.rol not in ("admin", "coordinador"):  # reasignar: solo administrador y coordinador
        return redirigir(destino, request, ("aviso", "Solo coordinación o el administrador pueden reasignarlo"))
    anterior = s.db.get(Usuario, t.asignado_id) if t.asignado_id else None
    svc.asignar(s.db, s.tenant, t, u, actor=s.usuario)  # avisa al anterior y para su cronómetro (tickets._relevo)
    auditar(s, "ticket_asignado", "ticket", t.numero, a=u.nombre, antes=anterior.nombre if anterior else "")
    s.db.commit()
    return redirigir(destino, request, ("ok", f"{t.codigo} asignado a {u.nombre}"))


def _volver_a(request: Request, por_defecto: str) -> str:
    from urllib.parse import urlsplit
    ref = urlsplit(request.headers.get("referer") or "")
    ruta = ref.path + (f"?{ref.query}" if ref.query else "")
    return ruta if ref.path.startswith("/") and not ref.path.startswith("//") else por_defecto


def asignables(s: Sesion) -> list:
    """Personas a las que puede asignar quien reparte (con su disponibilidad), según la jerarquía."""
    return [u for u in _personal(s) if puede_asignar_a(s, u)]


def _autorizadores(s: Sesion, t: Ticket) -> list:
    """Contactos de la empresa del ticket con autorización (autorizado o directivo) y correo: para «Solicitar autorización»."""
    if not t.empresa_id:
        return []
    return list(s.db.execute(select(Contacto).where(
        Contacto.tenant_id == s.tid, Contacto.empresa_id == t.empresa_id, Contacto.activo.is_(True), Contacto.bloqueado_en.is_(None),
        Contacto.email != "", Contacto.nivel.in_(("autorizado", "directivo")), Contacto.id != t.contacto_id).order_by(Contacto.nombre)).scalars())


def _proyecto(s: Sesion, t: Ticket, empresa) -> dict:
    from app.modelos import Proyecto
    from app.servicios.proyectos import ACTIVOS
    proyecto = s.db.get(Proyecto, t.proyecto_id) if t.proyecto_id else None
    lista = []
    if es_gestion(s.rol) and empresa:
        lista = s.db.execute(select(Proyecto).where(Proyecto.tenant_id == s.tid, Proyecto.empresa_id == empresa.id, or_(
            Proyecto.estado.in_(ACTIVOS), Proyecto.id == t.proyecto_id)).order_by(Proyecto.numero.desc())).scalars().all()
    return {"proyecto": proyecto, "proyectos_cliente": lista}


@router.post("/tickets/{numero}/cronometro")
def empezar_cronometro(numero: int, request: Request, s: Sesion = Depends(staff)):
    t = ticket_visible(s, numero)
    try:
        tiempo.iniciar(s.db, s.tenant, s.usuario, t)
    except tiempo.ErrorCronometro as e:
        return redirigir(f"/tickets/{numero}", request, ("aviso", str(e) + " Puedes verlos en «Cronómetros»."))
    s.db.commit()
    from app.servicios import fichajes
    falta = fichajes.sin_fichar(s.db, s.tenant, s.usuario)
    return redirigir(f"/tickets/{numero}", request, ("aviso", "Cronómetro en marcha. " + falta) if falta else None)


@router.post("/tickets/{numero}/tiempo")
async def tiempo_manual(numero: int, request: Request, s: Sesion = Depends(staff)):
    t = ticket_visible(s, numero)
    f = await request.form()
    try:
        minutos = int(str(f.get("minutos", "0")))
    except ValueError:
        minutos = 0
    inicio = local_a_utc(str(f.get("fecha", "")), str(f.get("hora", "")), request)
    if minutos <= 0 or inicio is None:
        return redirigir(f"/tickets/{numero}", request, ("peligro", "Indica la fecha, la hora y los minutos"))
    tiempo.manual(s.db, s.tenant, s.usuario, t, inicio, minutos, str(f.get("nota", "")), f.get("facturable", "1") == "1")
    s.db.commit()
    return redirigir(f"/tickets/{numero}", request, ("ok", "Tiempo añadido"))


@router.get("/buscar/contactos", response_class=HTMLResponse)
def buscar_contactos(request: Request, q: str = "", s: Sesion = Depends(staff)):
    texto = q.strip()[:60]
    lista = []
    if len(texto) >= 2:
        patron = f"%{texto}%"
        lista = s.db.execute(select(Contacto).where(Contacto.tenant_id == s.tid, Contacto.activo.is_(True), Contacto.bloqueado_en.is_(None),
                                                    or_(Contacto.nombre.ilike(patron), Contacto.email.ilike(patron))).limit(15)).scalars().all()
    return plantillas.respuesta(request, "tickets/_opciones_contacto.html", {"contactos": lista})


def grupos_de(s: Sesion, usuario_id) -> list:
    return list(s.db.execute(select(GrupoMiembro.grupo_id).where(GrupoMiembro.usuario_id == usuario_id)).scalars())


# ---- Resolver: encuesta de valoración o resumen del trabajo ---------------------------------------------------

@router.get("/tickets/{numero}/resolver", response_class=HTMLResponse)
def form_resolver(numero: int, request: Request, s: Sesion = Depends(staff)):
    from app.servicios import ia
    from app.ajustes_empresa import ajuste
    t = ticket_visible(s, numero)
    if t.estado in ("resuelto", "cerrado"):
        return redirigir(f"/tickets/{numero}", request, ("aviso", "Ya está resuelto"))
    minutos, lineas = svc.tiempo_del_ticket(s.db, t)
    contacto = s.db.get(Contacto, t.contacto_id) if t.contacto_id else None
    return plantillas.respuesta(request, "tickets/resolver.html", {
        "t": t, "minutos": minutos, "lineas": lineas, "contacto": contacto, "copias": svc.copias_de(s.db, t),
        "encuesta": bool(ajuste(s.tenant, "encuesta_satisfaccion")), "ia_ok": not ia.falta(s.tenant, s.usuario)})


@router.post("/tickets/{numero}/resolver")
async def resolver(numero: int, request: Request, s: Sesion = Depends(staff)):
    t = ticket_visible(s, numero)
    if t.estado in ("resuelto", "cerrado"):
        return redirigir(f"/tickets/{numero}", request, ("aviso", "Ya está resuelto"))
    f = await request.form()
    try:
        modo = svc.resolver(s.db, s.tenant, t, s.usuario, str(f.get("modo", "encuesta")), str(f.get("texto", "")),
                            detalle=f.get("detalle") == "1", ia_usada=f.get("ia") == "1")
    except svc.ErrorEstado as e:
        s.db.rollback()
        return redirigir(f"/tickets/{numero}/resolver", request, ("aviso", str(e)))
    auditar(s, "ticket_resuelto", "ticket", t.numero, modo=modo)
    s.db.commit()
    textos = {"encuesta": "Resuelto: se ha enviado la encuesta de valoración", "resumen": "Resuelto: se ha enviado el resumen al cliente",
              "aviso": "Resuelto: se ha avisado al cliente", "sin_cliente": "Resuelto (no hay cliente al que avisar)",
              "sin_aviso": "Resuelto sin avisar al cliente"}
    return redirigir(f"/tickets/{numero}", request, ("ok", textos[modo]))


@router.post("/tickets/{numero}/resolver/ia", response_class=HTMLResponse)
def resolver_ia(numero: int, request: Request, s: Sesion = Depends(staff)):
    """La IA prepara el resumen para el cliente; el técnico lo revisa y lo cambia antes de enviarlo."""
    from app.servicios import ia
    t = ticket_visible(s, numero)
    try:
        texto, error = ia.resumen_cierre(s.db, s.tenant, t, s.usuario), ""
        auditar(s, "ia_resumen_cierre", "ticket", t.numero)
    except ia.ErrorIA as e:
        texto, error = "", str(e)
    s.db.commit()
    return plantillas.respuesta(request, "tickets/_resolver_texto.html", {"texto": texto, "error": error, "ia": not error})


# ---- Fusionar tickets (administrador, coordinador y el supervisor del grupo) ---------------------------------------

def _numeros(texto: str) -> list[int]:
    import re
    return list(dict.fromkeys(int(x) for x in re.findall(r"\d+", texto or "")))[:10]


def _para_fusionar(s: Sesion, numero: int, otros_txt: str) -> tuple[Ticket, list[Ticket], list[str]]:
    t = ticket_visible(s, numero)
    if not puede_asignar(s, t):
        raise HTTPException(403, "Solo administración, coordinación o el supervisor del grupo pueden fusionar tickets")
    lista, errores = [t], []
    for n in _numeros(otros_txt):
        if n == numero:
            continue
        o = s.db.execute(select(Ticket).where(filtro_tickets(s), Ticket.numero == n)).scalar_one_or_none()
        if o is None:
            errores.append(f"#{n} no existe o no tienes acceso")
        elif o.fusionado_en_id:
            errores.append(f"#{n} ya está fusionado en otro")
        elif t.empresa_id and o.empresa_id and o.empresa_id != t.empresa_id:
            errores.append(f"#{n} es de otro cliente: solo se fusionan tickets del mismo cliente")
        else:
            lista.append(o)
    return t, lista, errores


@router.get("/tickets/{numero}/fusionar", response_class=HTMLResponse)
def form_fusionar(numero: int, request: Request, otros: str = "", s: Sesion = Depends(staff)):
    from app.servicios import ia
    t, lista, errores = _para_fusionar(s, numero, otros)
    empresas = {e.id: e.nombre for e in s.db.execute(select(Empresa).where(Empresa.id.in_({x.empresa_id for x in lista if x.empresa_id}))).scalars()}
    return plantillas.respuesta(request, "tickets/fusionar.html", {"t": t, "lista": lista, "errores": errores, "otros": otros,
                                                                   "empresas": empresas, "ia_ok": not ia.falta(s.tenant, s.usuario)})


@router.post("/tickets/{numero}/fusionar")
async def fusionar(numero: int, request: Request, s: Sesion = Depends(staff)):
    f = await request.form()
    t, lista, errores = _para_fusionar(s, numero, str(f.get("otros", "")))
    if errores or len(lista) < 2:
        return redirigir(f"/tickets/{numero}/fusionar?otros={f.get('otros', '')}", request, ("aviso", "; ".join(errores) or "Indica al menos otro ticket"))
    try:
        principal = next(x for x in lista if x.numero == int(str(f.get("principal", numero))))
    except (StopIteration, ValueError):
        return redirigir(f"/tickets/{numero}/fusionar?otros={f.get('otros', '')}", request, ("aviso", "Elige el ticket principal"))
    if not puede_asignar(s, principal):
        raise HTTPException(403, "No puedes fusionar en ese ticket")
    otros = [x for x in lista if x.id != principal.id]
    try:
        svc.fusionar(s.db, s.tenant, principal, otros, s.usuario, str(f.get("nota", "")))
    except svc.ErrorEstado as e:
        s.db.rollback()
        return redirigir(f"/tickets/{numero}/fusionar?otros={f.get('otros', '')}", request, ("aviso", str(e)))
    auditar(s, "tickets_fusionados", "ticket", principal.numero, fusionados=[x.numero for x in otros], ia=f.get("ia") == "1")
    s.db.commit()
    return redirigir(f"/tickets/{principal.numero}", request, ("ok", "Fusionados en este ticket: " + ", ".join(f"{x.codigo}" for x in otros)))


@router.post("/tickets/{numero}/fusionar/ia", response_class=HTMLResponse)
async def fusionar_ia(numero: int, request: Request, s: Sesion = Depends(staff)):
    """La IA prepara la nota de la fusión; la persona la revisa antes de fusionar."""
    from app.servicios import ia
    f = await request.form()
    t, lista, _errores = _para_fusionar(s, numero, str(f.get("otros", "")))
    try:
        principal = next((x for x in lista if x.numero == int(str(f.get("principal", numero)))), t)
    except ValueError:
        principal = t
    try:
        texto, error = ia.nota_fusion(s.db, s.tenant, principal, [x for x in lista if x.id != principal.id], s.usuario), ""
        auditar(s, "ia_nota_fusion", "ticket", principal.numero)
    except ia.ErrorIA as e:
        texto, error = "", str(e)
    s.db.commit()
    return plantillas.respuesta(request, "tickets/_fusion_nota.html", {"texto": texto, "error": error})
