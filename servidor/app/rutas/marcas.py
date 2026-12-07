"""Escalado de tickets, destacados y seguimiento (servicios/marcas.py)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select, update

from app.contexto import Sesion, requiere
from app.modelos import Escalado, Mensaje, Ticket, TicketMarca, TicketNovedad, Usuario
from app.permisos import ROLES_STAFF
from app.seguridad.sesiones import verificar_csrf
from app.servicios import marcas as mk
from app.servicios.auditoria import auditar
from app.web import plantillas, redirigir

router = APIRouter(dependencies=[Depends(verificar_csrf)])
staff = requiere(*ROLES_STAFF)
gestion = requiere(*mk.ROLES_SEGUIMIENTO)
escalados_roles = requiere(*mk.ROLES_SEGUIMIENTO, "administracion")


def _ticket(s: Sesion, numero: int) -> Ticket:
    from app.rutas.tickets_web import ticket_visible
    return ticket_visible(s, numero)


def _volver(request: Request, por_defecto: str) -> str:
    from urllib.parse import urlsplit
    ruta = urlsplit(request.headers.get("referer") or "").path
    return ruta if ruta.startswith("/") and not ruta.startswith("//") else por_defecto


# ---- Escalado ----------------------------------------------------------------------------------------------------

@router.post("/tickets/{numero}/escalar")
async def escalar(numero: int, request: Request, s: Sesion = Depends(staff)):
    t = _ticket(s, numero)
    f = await request.form()
    try:
        e = mk.escalar(s.db, s.tenant, t, s.usuario, str(f.get("tipo", "")), str(f.get("motivo", "")))
    except mk.ErrorMarca as err:
        s.db.rollback()
        return redirigir(f"/tickets/{numero}", request, ("aviso", str(err)))
    auditar(s, "ticket_escalado", "ticket", t.numero, tipo=e.tipo)
    s.db.commit()
    return redirigir(f"/tickets/{numero}", request, ("ok", "Escalado: se ha avisado a coordinación"))


def _escalado(s: Sesion, numero: int) -> tuple[Ticket, Escalado]:
    t = s.db.execute(select(Ticket).where(Ticket.tenant_id == s.tid, Ticket.numero == numero)).scalar_one_or_none()
    e = mk.escalado_abierto(s.db, t) if t is not None else None
    if t is None or e is None or not mk.puede_atender(s.rol, e):
        raise HTTPException(404, "Escalado no encontrado")
    return t, e


@router.post("/tickets/{numero}/escalado/atendido")
async def atender(numero: int, request: Request, s: Sesion = Depends(escalados_roles)):
    t, e = _escalado(s, numero)
    f = await request.form()
    mk.atender(s.db, s.tenant, t, e, s.usuario, str(f.get("respuesta", "")))
    auditar(s, "escalado_atendido", "ticket", t.numero, tipo=e.tipo)
    s.db.commit()
    return redirigir("/escalados" if s.rol == "administracion" else f"/tickets/{numero}", request, ("ok", "Escalado atendido"))


@router.get("/escalados", response_class=HTMLResponse)
def lista_escalados(request: Request, s: Sesion = Depends(escalados_roles)):
    from app.servicios import reclamaciones as rec
    base = select(Escalado, Ticket).join(Ticket, Ticket.id == Escalado.ticket_id).where(Escalado.tenant_id == s.tid)
    stmt = base.where(Escalado.tipo != rec.TIPO)
    if s.rol == "administracion":
        stmt = stmt.where(Escalado.tipo == "administracion")
    abiertos = s.db.execute(stmt.where(Escalado.atendido_en.is_(None)).order_by(Escalado.creado)).all()
    atendidos = s.db.execute(stmt.where(Escalado.atendido_en.is_not(None)).order_by(Escalado.atendido_en.desc()).limit(30)).all()
    # Escalados externos (0.27.0): las reclamaciones del cliente, solo para coordinación y el administrador.
    ext_abiertos, ext_atendidos = [], []
    if s.rol in mk.ROLES_SEGUIMIENTO and rec.disponible(s.tenant):
        ext = base.where(Escalado.tipo == rec.TIPO)
        ext_abiertos = s.db.execute(ext.where(Escalado.atendido_en.is_(None)).order_by(Escalado.creado)).all()
        ext_atendidos = s.db.execute(ext.where(Escalado.atendido_en.is_not(None)).order_by(Escalado.atendido_en.desc()).limit(30)).all()
    todos = abiertos + atendidos + ext_abiertos + ext_atendidos
    ids = {e.por_id for e, _ in todos} | {e.atendido_por_id for e, _ in todos}
    gente = list(s.db.execute(select(Usuario).where(Usuario.id.in_(ids - {None}))).scalars()) if ids - {None} else []
    personas = {u.id: u.nombre for u in gente}
    papel = {u.id: ("IT del cliente" if u.rol == "it_interino" else "Directivo del cliente") for u in gente if u.rol in ("it_interino", "cliente")}
    from app.modelos import Empresa
    eids = {t.empresa_id for _, t in ext_abiertos + ext_atendidos if t.empresa_id}
    empresas = {x.id: x.nombre for x in s.db.execute(select(Empresa).where(Empresa.id.in_(eids))).scalars()} if eids else {}
    return plantillas.respuesta(request, "marcas/escalados.html", {"abiertos": abiertos, "atendidos": atendidos, "personas": personas,
                                                                  "TIPOS": mk.NOMBRES_ESCALADO, "ext_abiertos": ext_abiertos,
                                                                  "ext_atendidos": ext_atendidos, "papel": papel, "empresas_ext": empresas,
                                                                  "ver_externos": s.rol in mk.ROLES_SEGUIMIENTO and rec.disponible(s.tenant)})


@router.post("/escalados/externos/{eid}/responder")
async def responder_reclamacion(eid: str, request: Request, s: Sesion = Depends(gestion)):
    """Coordinación o el administrador responden la reclamación del cliente: la ve en su ticket y le llega un aviso."""
    from app.servicios import reclamaciones as rec
    try:
        ident = uuid.UUID(eid)
    except ValueError:
        raise HTTPException(404) from None
    e = s.db.execute(select(Escalado).where(Escalado.tenant_id == s.tid, Escalado.id == ident, Escalado.tipo == rec.TIPO)).scalar_one_or_none()
    if e is None:
        raise HTTPException(404, "Reclamación no encontrada")
    f = await request.form()
    try:
        rec.atender(s.db, s.tenant, e, s.usuario, str(f.get("respuesta", "")))
    except rec.ErrorReclamacion as err:
        return redirigir("/escalados#externos", request, ("aviso", str(err)))
    t = s.db.get(Ticket, e.ticket_id)
    auditar(s, "reclamacion_respondida", "ticket", t.numero if t else "")
    s.db.commit()
    return redirigir("/escalados#externos", request, ("ok", "Reclamación respondida: el cliente la ve en su ticket"))


@router.get("/escalados/{numero}", response_class=HTMLResponse)
def ver_escalado(numero: int, request: Request, s: Sesion = Depends(escalados_roles)):
    """Vista del ticket para administración (solo los que tiene escalados): conversación, nota interna y atender."""
    if s.rol != "administracion":
        return redirigir(f"/tickets/{numero}", request)
    t, e = _escalado(s, numero)
    mensajes = s.db.execute(select(Mensaje).where(Mensaje.ticket_id == t.id).order_by(Mensaje.creado)).scalars().all()
    por = s.db.get(Usuario, e.por_id) if e.por_id else None
    return plantillas.respuesta(request, "marcas/escalado_ficha.html", {"t": t, "e": e, "por": por, "mensajes": mensajes, "TIPOS": mk.TIPOS_ESCALADO})


@router.post("/escalados/{numero}/nota")
async def nota_escalado(numero: int, request: Request, s: Sesion = Depends(escalados_roles)):
    from app.servicios import tickets as tsvc
    t, _e = _escalado(s, numero)
    f = await request.form()
    texto = str(f.get("texto", "")).strip()[:20000]
    if not texto:
        return redirigir(f"/escalados/{numero}", request, ("aviso", "Escribe la nota"))
    tsvc.responder(s.db, s.tenant, t, texto, usuario=s.usuario, interno=True)
    auditar(s, "nota_en_escalado", "ticket", t.numero)
    s.db.commit()
    return redirigir(f"/escalados/{numero}", request, ("ok", "Nota añadida"))


# ---- Destacados y seguimiento --------------------------------------------------------------------------------------

@router.post("/tickets/{numero}/marca/{tipo}")
async def marcar(numero: int, tipo: str, request: Request, s: Sesion = Depends(staff)):
    t = _ticket(s, numero)
    f = await request.form()
    try:
        mk.marcar(s.db, s.usuario, t, tipo, str(f.get("nota", "")))
    except mk.ErrorMarca as err:
        raise HTTPException(403, str(err)) from None
    s.db.commit()
    texto = "Destacado" if tipo == "destacado" else "En seguimiento: se te avisará de cualquier cambio"
    return redirigir(_volver(request, f"/tickets/{numero}"), request, ("ok", texto))


def _marca(s: Sesion, mid: str) -> TicketMarca:
    try:
        m = s.db.execute(select(TicketMarca).where(TicketMarca.tenant_id == s.tid, TicketMarca.usuario_id == s.uid,
                                                   TicketMarca.id == uuid.UUID(mid))).scalar_one_or_none()
    except ValueError:
        m = None
    if m is None:
        raise HTTPException(404, "Marca no encontrada")
    return m


@router.post("/marcas/{mid}/{accion}")
async def accion_marca(mid: str, accion: str, request: Request, s: Sesion = Depends(staff)):
    m = _marca(s, mid)
    destino = _volver(request, "/destacados" if m.tipo == "destacado" else "/seguimiento")
    if accion == "archivar":
        m.archivado = not m.archivado
        aviso = "Archivado" if m.archivado else "Recuperado"
    elif accion == "nota" and m.tipo == "destacado":
        m.nota = str((await request.form()).get("nota", "")).strip()[:4000]
        aviso = "Observaciones guardadas"
    elif accion == "quitar":
        if m.tipo == "seguimiento":
            s.db.execute(TicketNovedad.__table__.delete().where(TicketNovedad.usuario_id == s.uid, TicketNovedad.ticket_id == m.ticket_id))
        s.db.delete(m)
        aviso = "Quitado de destacados" if m.tipo == "destacado" else "Ya no lo sigues"
    else:
        raise HTTPException(404)
    s.db.commit()
    return redirigir(destino, request, ("ok", aviso))


def _lista(s: Sesion, tipo: str, archivados: bool):
    stmt = select(TicketMarca, Ticket).join(Ticket, Ticket.id == TicketMarca.ticket_id).where(
        TicketMarca.tenant_id == s.tid, TicketMarca.usuario_id == s.uid, TicketMarca.tipo == tipo)
    if not archivados:
        stmt = stmt.where(TicketMarca.archivado.is_(False))
    filas = s.db.execute(stmt.order_by(TicketMarca.archivado, TicketMarca.creado.desc())).all()
    n_archivados = s.db.execute(select(func.count()).select_from(TicketMarca).where(
        TicketMarca.usuario_id == s.uid, TicketMarca.tipo == tipo, TicketMarca.archivado.is_(True))).scalar()
    return filas, n_archivados


@router.get("/destacados", response_class=HTMLResponse)
def destacados(request: Request, archivados: str = "", s: Sesion = Depends(staff)):
    filas, n_arch = _lista(s, "destacado", bool(archivados))
    return plantillas.respuesta(request, "marcas/destacados.html", {"filas": filas, "ver_archivados": bool(archivados), "n_archivados": n_arch})


@router.get("/seguimiento", response_class=HTMLResponse)
def seguimiento(request: Request, archivados: str = "", s: Sesion = Depends(gestion)):
    filas, n_arch = _lista(s, "seguimiento", bool(archivados))
    sin_leer = dict(s.db.execute(select(TicketNovedad.ticket_id, func.count()).where(
        TicketNovedad.usuario_id == s.uid, TicketNovedad.leida.is_(False)).group_by(TicketNovedad.ticket_id)).all())
    novedades = s.db.execute(select(TicketNovedad, Ticket).join(Ticket, Ticket.id == TicketNovedad.ticket_id).where(
        TicketNovedad.usuario_id == s.uid).order_by(TicketNovedad.creado.desc()).limit(100)).all()
    return plantillas.respuesta(request, "marcas/seguimiento.html", {"filas": filas, "ver_archivados": bool(archivados), "n_archivados": n_arch,
                                                                    "sin_leer": sin_leer, "novedades": novedades})


@router.post("/seguimiento/leidas")
def seguimiento_leidas(request: Request, s: Sesion = Depends(gestion)):
    s.db.execute(update(TicketNovedad).where(TicketNovedad.usuario_id == s.uid, TicketNovedad.leida.is_(False)).values(leida=True))
    s.db.commit()
    return redirigir("/seguimiento", request, ("ok", "Novedades marcadas como leídas"))
