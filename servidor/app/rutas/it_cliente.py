"""IT interino: el IT propio de una empresa cliente (rol «it_interino», usuarios.empresa_id).

Pantallas con el aspecto de las del técnico, pero SOLO DE CONSULTA: todos los tickets de su empresa y su inventario.
Lo único que puede hacer es añadir notas para el equipo (Mensaje.tipo «it», en morado): ni responde al cliente, ni
cambia estados, ni crea tickets, ni toca equipos. Ve la conversación pública y las notas del IT, nunca las notas
internas del equipo ni los mensajes del sistema (decisión del usuario, 18/10/2026).
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import case, func, or_, select

from app.contexto import Sesion, requiere
from app.modelos import (
    Adjunto, Categoria, ConfiguracionEquipo, Contacto, Empresa, Equipo, GrupoMiembro, Mensaje, Ticket, TicketEquipo, Usuario,
)
from app.permisos import ROL_IT_INTERINO, ROLES_STAFF, filtro_equipos, filtro_tickets
from app.seguridad.sesiones import verificar_csrf
from app.servicios import avisos
from app.servicios import categorias as cats
from app.servicios import it as itsvc
from app.servicios import tickets as svc
from app.servicios.auditoria import auditar
from app.web import plantillas, redirigir

router = APIRouter(prefix="/it-cliente", dependencies=[Depends(verificar_csrf)])
POR_PAGINA = 50
PRIORIDADES = ("urgente", "alta", "media", "baja")
# Lo que ve de la conversación: lo público y las notas del IT. Nunca notas internas ni mensajes del sistema.
TIPOS_VISIBLES = ("publico", "it")


def it_interino(s: Sesion = Depends(requiere(ROL_IT_INTERINO))) -> Sesion:
    if s.usuario.empresa_id is None:  # su empresa se borró: no ve nada
        raise HTTPException(403, "Tu cuenta no tiene empresa asignada: avisa a tu proveedor de soporte")
    return s


def _uuid(valor) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(valor))
    except (ValueError, TypeError):
        return None


def _empresa(s: Sesion) -> Empresa | None:
    return s.db.get(Empresa, s.usuario.empresa_id)


def _ticket(s: Sesion, numero: int) -> Ticket:
    # También por el número que tenía antes de renumerar (enlaces antiguos): nunca coincide con uno actual.
    t = s.db.execute(select(Ticket).where(filtro_tickets(s), or_(Ticket.numero == numero, Ticket.numero_anterior == numero))).scalar_one_or_none()
    if t is None:
        raise HTTPException(404, "Este ticket no existe o no es de tu empresa")
    return t


def _nombres_personal(s: Sesion) -> dict:
    return dict(s.db.execute(select(Usuario.id, Usuario.nombre).where(Usuario.tenant_id == s.tid, Usuario.rol.in_(ROLES_STAFF))).all())


def _ctx_equipos() -> dict:
    from app.rutas.it import _ctx_comun
    return _ctx_comun()


@router.get("", response_class=HTMLResponse)
def inicio(request: Request, s: Sesion = Depends(it_interino)):
    db = s.db
    abiertos = db.execute(select(func.count()).select_from(Ticket).where(filtro_tickets(s), Ticket.estado.in_(svc.ABIERTOS))).scalar()
    esperas = dict(db.execute(select(Ticket.estado, func.count()).where(filtro_tickets(s), Ticket.estado.in_(svc.ABIERTOS))
                              .group_by(Ticket.estado)).all())
    recientes = db.execute(select(Ticket).where(filtro_tickets(s)).order_by(Ticket.actualizado.desc()).limit(12)).scalars().all()
    equipos = db.execute(select(func.count()).select_from(Equipo).where(filtro_equipos(s), Equipo.estado != "retirado")).scalar()
    return plantillas.respuesta(request, "it_cliente/inicio.html", {
        "empresa": _empresa(s), "abiertos": abiertos, "esperas": esperas, "recientes": recientes, "equipos": equipos,
        "nombres": _nombres_personal(s)})


@router.get("/tickets", response_class=HTMLResponse)
def tickets(request: Request, s: Sesion = Depends(it_interino)):
    q = request.query_params
    estados = [e for e in q.getlist("estado") if e in svc.NOMBRES_ESTADO]
    prioridades = [p for p in q.getlist("prioridad") if p in PRIORIDADES]
    categorias_f = [x for x in (_uuid(c) for c in q.getlist("categoria")) if x] + (["sin"] if "sin" in q.getlist("categoria") else [])
    vista = q.get("vista") if q.get("vista") in ("abiertos", "todos") else "abiertos"
    texto = (q.get("q") or "").strip()[:100]
    try:
        pagina = max(1, int(q.get("pagina", "1")))
    except ValueError:
        pagina = 1
    cond = [filtro_tickets(s)]
    if estados:
        cond.append(Ticket.estado.in_(estados))
    elif vista == "abiertos":
        cond.append(Ticket.estado.in_(svc.ABIERTOS))
    if prioridades:
        cond.append(Ticket.prioridad.in_(prioridades))
    if categorias_f:
        ids = [c for c in categorias_f if c != "sin"]
        cond.append(or_(*([Ticket.categoria_id.in_(ids)] if ids else []), *([Ticket.categoria_id.is_(None)] if "sin" in categorias_f else [])))
    if texto:
        patron = f"%{texto.replace('%', '').replace('_', '')}%"
        opciones = [Ticket.asunto.ilike(patron), Ticket.codigo.ilike(patron),
                    Ticket.contacto_id.in_(select(Contacto.id).where(Contacto.tenant_id == s.tid, Contacto.nombre.ilike(patron)))]
        if texto.lstrip("#").isdigit() and len(texto.lstrip("#")) <= 9:
            opciones += [Ticket.numero == int(texto.lstrip("#")), Ticket.numero_anterior == int(texto.lstrip("#"))]
        cond.append(or_(*opciones))
    total = s.db.execute(select(func.count()).select_from(Ticket).where(*cond)).scalar()
    orden = {"antiguos": [Ticket.creado.asc()],
             "urgentes": [case({"urgente": 0, "alta": 1, "media": 2, "baja": 3}, value=Ticket.prioridad), Ticket.vence_resolucion.asc().nulls_last()]
             }.get(q.get("orden", ""), [Ticket.actualizado.desc()])
    lista = s.db.execute(select(Ticket).where(*cond).order_by(*orden).limit(POR_PAGINA).offset((pagina - 1) * POR_PAGINA)).scalars().all()
    contactos = {c.id: c for c in s.db.execute(select(Contacto).where(Contacto.id.in_({t.contacto_id for t in lista if t.contacto_id}))).scalars()}
    cuenta_estado = dict(s.db.execute(select(Ticket.estado, func.count()).where(filtro_tickets(s)).group_by(Ticket.estado)).all())
    cuenta_prioridad = dict(s.db.execute(select(Ticket.prioridad, func.count()).where(filtro_tickets(s), Ticket.estado.in_(svc.ABIERTOS))
                                         .group_by(Ticket.prioridad)).all())
    # Filtros para la paginación (solo los valores ya validados)
    partes = [f"vista={vista}"] + [f"estado={e}" for e in estados] + [f"prioridad={p}" for p in prioridades] + \
             [f"categoria={c}" for c in categorias_f] + ([f"orden={q.get('orden')}"] if q.get("orden") in ("antiguos", "urgentes") else [])
    from urllib.parse import quote
    if texto:
        partes.append(f"q={quote(texto)}")
    return plantillas.respuesta(request, "it_cliente/tickets.html", {
        "tickets": lista, "total": total, "pagina": pagina, "por_pagina": POR_PAGINA, "url_pag": "/it-cliente/tickets?" + "&".join(partes) + "&",
        "contactos": contactos, "nombres": _nombres_personal(s), "categorias": cats.lista(s.db, s.tenant), "empresa": _empresa(s),
        "cuenta_estado": cuenta_estado, "cuenta_prioridad": cuenta_prioridad,
        "f": {"estados": estados, "prioridades": prioridades, "categorias": [str(c) for c in categorias_f], "vista": vista, "q": texto,
              "orden": q.get("orden", "")}})


@router.get("/tickets/{numero}", response_class=HTMLResponse)
def ticket(numero: int, request: Request, s: Sesion = Depends(it_interino)):
    t = _ticket(s, numero)
    if t.numero != numero:  # enlace con el número de antes de renumerar
        return RedirectResponse(f"/it-cliente/tickets/{t.numero}", status_code=302)
    mensajes = s.db.execute(select(Mensaje).where(Mensaje.ticket_id == t.id, Mensaje.tipo.in_(TIPOS_VISIBLES)).order_by(Mensaje.creado)).scalars().all()
    por_mensaje: dict = {}
    for a in s.db.execute(select(Adjunto).where(Adjunto.ticket_id == t.id, Adjunto.interno.is_(False),
                                                Adjunto.mensaje_id.in_([m.id for m in mensajes]))).scalars():
        por_mensaje.setdefault(a.mensaje_id, []).append(a)
    equipos = s.db.execute(select(Equipo).where(filtro_equipos(s), Equipo.id.in_(
        select(TicketEquipo.equipo_id).where(TicketEquipo.ticket_id == t.id)))).scalars().all()
    categoria = s.db.get(Categoria, t.categoria_id) if t.categoria_id else None
    contacto = s.db.get(Contacto, t.contacto_id) if t.contacto_id else None
    fusionado_en = s.db.get(Ticket, t.fusionado_en_id) if t.fusionado_en_id else None
    if fusionado_en is not None and fusionado_en.empresa_id != s.usuario.empresa_id:
        fusionado_en = None
    from app.rutas.portal import contexto_reclamacion
    return plantillas.respuesta(request, "it_cliente/ticket.html", {
        "t": t, "mensajes": mensajes, "por_mensaje": por_mensaje, "equipos": equipos, "categoria": categoria, "contacto": contacto,
        "fusionado_en": fusionado_en, "nombres": _nombres_personal(s), "empresa": _empresa(s), "nombre_equipo": itsvc.nombre_equipo}
        | contexto_reclamacion(s, t))


@router.post("/tickets/{numero}/reclamar")
async def reclamar(numero: int, request: Request, s: Sesion = Depends(it_interino)):
    """Escalado externo (0.27.0): el IT del cliente reclama a coordinación un ticket con el plazo vencido."""
    from app.rutas.portal import reclamar_ticket
    t = _ticket(s, numero)
    return reclamar_ticket(s, t, request, await request.form(), f"/it-cliente/tickets/{t.numero}")


@router.post("/tickets/{numero}/nota")
async def nota(numero: int, request: Request, s: Sesion = Depends(it_interino)):
    """Nota del IT del cliente para el equipo (en morado), sin correos. Avisa a administración, coordinación y a quien
    supervisa el grupo del ticket. Es lo ÚNICO que este rol puede escribir."""
    t = _ticket(s, numero)
    cuerpo = str((await request.form()).get("cuerpo", "")).strip()[:20000]
    if not cuerpo:
        return redirigir(f"/it-cliente/tickets/{t.numero}", request, ("aviso", "Escribe la nota"))
    try:
        itsvc.sin_secretos(cuerpo)
    except itsvc.ErrorIT as ex:
        return redirigir(f"/it-cliente/tickets/{t.numero}", request, ("peligro", str(ex)))
    s.db.add(Mensaje(tenant_id=s.tid, ticket_id=t.id, autor_usuario_id=s.uid, autor_nombre=s.usuario.nombre, tipo="it",
                     cuerpo=cuerpo, origen="web"))
    t.actualizado = svc.ahora()
    destino = avisos.coordinadores(s.db, s.tid)
    if t.grupo_id:
        destino += list(s.db.execute(select(Usuario).join(GrupoMiembro, GrupoMiembro.usuario_id == Usuario.id).where(
            GrupoMiembro.grupo_id == t.grupo_id, GrupoMiembro.supervisa.is_(True), Usuario.activo.is_(True))).scalars())
    avisos.notificar_varios(s.db, s.tenant, destino, f"Nota del IT del cliente en {t.codigo}", f"{s.usuario.nombre}: {cuerpo[:300]}",
                            f"/tickets/{t.numero}")
    auditar(s, "nota_it_interino", "ticket", t.numero)
    s.db.commit()
    return redirigir(f"/it-cliente/tickets/{t.numero}", request, ("ok", "Nota añadida para el equipo de soporte"))


@router.get("/inventario", response_class=HTMLResponse)
def inventario(request: Request, tipo: str = "", estado: str = "", q: str = "", pagina: int = 1, s: Sesion = Depends(it_interino)):
    ctx = _ctx_equipos()
    cond = [filtro_equipos(s)]
    if tipo in ctx["TIPOS"]:
        cond.append(Equipo.tipo == tipo)
    if estado in ctx["ESTADOS_EQ"]:
        cond.append(Equipo.estado == estado)
    else:
        estado = ""
        cond.append(Equipo.estado != "retirado")
    texto = q.strip()[:80]
    if texto:
        patron = f"%{texto.replace('%', '').replace('_', '')}%"
        personas = select(Contacto.id).where(Contacto.tenant_id == s.tid, Contacto.nombre.ilike(patron), Contacto.bloqueado_en.is_(None))
        cond.append(or_(Equipo.numero_serie.ilike(patron), Equipo.modelo.ilike(patron), Equipo.marca.ilike(patron),
                        Equipo.etiqueta.ilike(patron), Equipo.nombre.ilike(patron), Equipo.contacto_id.in_(personas)))
    tipo = tipo if tipo in ctx["TIPOS"] else ""
    total = s.db.execute(select(func.count()).select_from(Equipo).where(*cond)).scalar()
    pagina = max(1, pagina)
    lista = s.db.execute(select(Equipo).where(*cond).order_by(Equipo.actualizado.desc()).offset((pagina - 1) * POR_PAGINA).limit(POR_PAGINA)).scalars().all()
    contactos = {c.id: c for c in s.db.execute(select(Contacto).where(Contacto.id.in_({e.contacto_id for e in lista if e.contacto_id}))).scalars()}
    cuenta = dict(s.db.execute(select(Equipo.estado, func.count()).where(filtro_equipos(s)).group_by(Equipo.estado)).all())
    from urllib.parse import quote
    return plantillas.respuesta(request, "it_cliente/inventario.html", ctx | {
        "lista": lista, "total": total, "pagina": pagina, "por_pagina": POR_PAGINA, "contactos": contactos, "cuenta": cuenta,
        "url": f"/it-cliente/inventario?tipo={tipo}&estado={estado}&q={quote(texto)}&", "empresa": _empresa(s),
        "f": {"tipo": tipo, "estado": estado, "q": texto}})


@router.get("/equipos/{eid}", response_class=HTMLResponse)
def equipo(eid: str, request: Request, s: Sesion = Depends(it_interino)):
    e = s.db.execute(select(Equipo).where(filtro_equipos(s), Equipo.id == _uuid(eid))).scalar_one_or_none()
    if e is None:
        raise HTTPException(404, "Este equipo no existe o no es de tu empresa")
    contacto = s.db.get(Contacto, e.contacto_id) if e.contacto_id else None
    tickets_e = s.db.execute(select(Ticket).where(filtro_tickets(s), Ticket.id.in_(
        select(TicketEquipo.ticket_id).where(TicketEquipo.equipo_id == e.id))).order_by(Ticket.numero.desc()).limit(30)).scalars().all()
    confs = s.db.execute(select(ConfiguracionEquipo).where(ConfiguracionEquipo.tenant_id == s.tid, ConfiguracionEquipo.equipo_id == e.id)
                         .order_by(ConfiguracionEquipo.iniciada.desc())).scalars().all()
    return plantillas.respuesta(request, "it_cliente/equipo.html", _ctx_equipos() | {
        "e": e, "contacto": contacto, "tickets": tickets_e, "confs": confs, "empresa": _empresa(s)})
