"""Proyectos: tickets vinculados con presupuesto en horas. Solo administración y coordinación."""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import func, or_, select

from app.contexto import Sesion, requiere
from app.modelos import ESTADOS_PEDIDO, ESTADOS_PROYECTO, Contacto, Empresa, Proyecto, Ticket, Usuario
from app.permisos import ROLES_STAFF
from app.seguridad.sesiones import verificar_csrf
from app.servicios import proyectos as psvc
from app.servicios.auditoria import auditar
from app.web import plantillas, redirigir

router = APIRouter(dependencies=[Depends(verificar_csrf)])
gestion = requiere("admin", "coordinador")
staff = requiere(*ROLES_STAFF)


def _uuid(v) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None


def _proyecto(s: Sesion, numero: int) -> Proyecto:
    p = s.db.execute(select(Proyecto).where(Proyecto.tenant_id == s.tid, Proyecto.numero == numero)).scalar_one_or_none()
    if p is None or not psvc.puede_ver(s.db, s.rol, s.uid, p):
        raise HTTPException(404, "Proyecto no encontrado")
    return p


def _fecha(v) -> date | None:
    try:
        return date.fromisoformat(str(v)) if v else None
    except ValueError:
        return None


def _horas_a_minutos(v) -> int:
    """«40», «12,5» o «7:30» -> minutos."""
    texto = str(v or "").strip().replace(",", ".")
    try:
        if ":" in texto:
            h, m = texto.split(":", 1)
            return max(0, min(int(h) * 60 + int(m), 100000 * 60))
        return max(0, min(round(float(texto) * 60), 100000 * 60)) if texto else 0
    except ValueError:
        return -1


def _empresas(s: Sesion):
    return s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, Empresa.activo.is_(True)).order_by(Empresa.nombre)).scalars().all()


def _personal(s: Sesion):
    return s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.activo.is_(True), Usuario.rol.in_(ROLES_STAFF))
                        .order_by(Usuario.nombre)).scalars().all()


def _rellenar(s: Sesion, p: Proyecto, f) -> str | None:
    nombre = str(f.get("nombre", "")).strip()[:160]
    if not nombre:
        return "Escribe el nombre del proyecto"
    empresa = _uuid(f.get("empresa_id"))
    e = s.db.get(Empresa, empresa) if empresa else None
    if e is None or e.tenant_id != s.tid:
        return "Elige el cliente"
    if p.empresa_id and p.empresa_id != e.id and psvc.tickets_de(s.db, p):
        return "No se puede cambiar el cliente de un proyecto con tickets: quítalos antes"
    minutos = _horas_a_minutos(f.get("horas"))
    if minutos < 0:
        return "Las horas presupuestadas no son válidas (por ejemplo 40 o 12,5 o 7:30)"
    estado = str(f.get("estado", "propuesta"))
    if estado not in ESTADOS_PROYECTO:
        return "Estado no válido"
    ini, fin = _fecha(f.get("fecha_inicio")), _fecha(f.get("fecha_fin"))
    if ini and fin and fin < ini:
        return "La fecha de fin es anterior a la de inicio"
    resp = _uuid(f.get("responsable_id"))
    r = s.db.get(Usuario, resp) if resp else None
    p.nombre, p.empresa_id, p.minutos_presupuestados, p.fecha_inicio, p.fecha_fin = nombre, e.id, minutos, ini, fin
    p.descripcion = str(f.get("descripcion", "")).strip()[:5000]
    p.referencia = str(f.get("referencia", "")).strip()[:80]
    p.responsable_id = r.id if r and r.tenant_id == s.tid and r.rol in ROLES_STAFF else None
    if estado != p.estado:
        p.cerrado_en = datetime.now(timezone.utc) if estado in ("terminado", "cancelado") else None
    p.estado = estado
    return None


@router.get("/proyectos", response_class=HTMLResponse)
def lista(request: Request, ver: str = "activos", q: str = "", empresa: str = "", s: Sesion = Depends(staff)):
    from app.servicios import sedes
    cond = [Proyecto.tenant_id == s.tid, sedes.ambito_departamento(s, Proyecto.empresa_id), sedes.vista_departamento(s, Proyecto.empresa_id)]
    if s.rol not in ("admin", "coordinador"):
        cond.append(Proyecto.id.in_([p.id for p in psvc.de_usuario(s.db, s.tid, s.uid)] or [uuid.uuid4()]))
    if ver != "todos":
        cond.append(Proyecto.estado.in_(psvc.ACTIVOS))
    if _uuid(empresa):
        cond.append(Proyecto.empresa_id == _uuid(empresa))
    if q.strip():
        patron = f"%{q.strip()[:60]}%"
        cond.append(or_(Proyecto.nombre.ilike(patron), Proyecto.referencia.ilike(patron)))
    proyectos = s.db.execute(select(Proyecto).where(*cond).order_by(Proyecto.numero.desc())).scalars().all()
    empresas = {e.id: e for e in s.db.execute(select(Empresa).where(Empresa.id.in_({p.empresa_id for p in proyectos}))).scalars()} if proyectos else {}
    consumos = {p.id: psvc.consumo(s.db, p) for p in proyectos}
    ntickets = dict(s.db.execute(select(Ticket.proyecto_id, func.count()).where(Ticket.tenant_id == s.tid, Ticket.proyecto_id.is_not(None))
                                 .group_by(Ticket.proyecto_id)).all())
    return plantillas.respuesta(request, "proyectos/lista.html", {
        "proyectos": proyectos, "empresas": empresas, "consumos": consumos, "ntickets": ntickets, "ver": ver, "q": q,
        "ESTADOS_PROYECTO": ESTADOS_PROYECTO, "gestiona": s.rol in ("admin", "coordinador")})


@router.get("/proyectos/nuevo", response_class=HTMLResponse)
def nuevo(request: Request, empresa: str = "", s: Sesion = Depends(gestion)):
    return plantillas.respuesta(request, "proyectos/nuevo.html", {
        "p": None, "empresa_sel": _uuid(empresa), "empresas": _empresas(s), "personal": _personal(s), "ESTADOS_PROYECTO": ESTADOS_PROYECTO})


@router.post("/proyectos/nuevo")
async def crear(request: Request, s: Sesion = Depends(gestion)):
    f = await request.form()
    p = Proyecto(tenant_id=s.tid, numero=0, nombre="", empresa_id=None, estado="propuesta", creado_por_id=s.uid)
    error = _rellenar(s, p, f)
    if error:
        return redirigir("/proyectos/nuevo", request, ("peligro", error))
    p.numero = psvc.siguiente_numero(s.db, s.tid)
    s.db.add(p)
    s.db.flush()
    auditar(s, "proyecto_creado", "proyecto", p.numero, nombre=p.nombre)
    s.db.commit()
    return redirigir(f"/proyectos/{p.numero}", request, ("ok", f"Proyecto {p.numero} creado. Ahora vincula sus tickets."))


@router.get("/proyectos/{numero}", response_class=HTMLResponse)
def ficha(numero: int, request: Request, s: Sesion = Depends(staff)):
    p = _proyecto(s, numero)
    from app.modelos import Adjunto
    gestiona = s.rol in ("admin", "coordinador")
    asignados = psvc.tecnicos_de(s.db, p)
    archivos = s.db.execute(select(Adjunto).where(Adjunto.tenant_id == s.tid, Adjunto.proyecto_id == p.id).order_by(Adjunto.creado.desc())).scalars().all()
    empresa = s.db.get(Empresa, p.empresa_id)
    tickets = psvc.tickets_de(s.db, p)
    c = psvc.consumo(s.db, p)
    personal = _personal(s)
    nombres = {u.id: u.nombre for u in s.db.execute(select(Usuario).where(Usuario.id.in_(
        set(c["por_tecnico"]) | {p.responsable_id} | asignados | {a.subido_por_id for a in archivos}))).scalars()}
    # Tickets del mismo cliente que se pueden vincular: abiertos o recientes y sin otro proyecto.
    candidatos = s.db.execute(select(Ticket).where(Ticket.tenant_id == s.tid, Ticket.empresa_id == p.empresa_id, Ticket.proyecto_id.is_(None))
                              .order_by(Ticket.numero.desc()).limit(50)).scalars().all()
    contactos = s.db.execute(select(Contacto).where(Contacto.tenant_id == s.tid, Contacto.empresa_id == p.empresa_id,
                                                    Contacto.bloqueado_en.is_(None), Contacto.email != "").order_by(Contacto.nombre)).scalars().all()
    return plantillas.respuesta(request, "proyectos/ficha.html", {
        "p": p, "empresa": empresa, "tickets": tickets, "c": c, "nombres": nombres, "candidatos": candidatos, "contactos": contactos,
        "asistencias": psvc.asistencias_de(s.db, p), "pedidos": psvc.pedidos_de(s.db, p), "empresas": _empresas(s),
        "personal": personal, "ESTADOS_PROYECTO": ESTADOS_PROYECTO, "ESTADOS_PEDIDO": ESTADOS_PEDIDO,
        "gestiona": gestiona, "asignados": asignados, "archivos": archivos,
        "puede_notas": gestiona or p.responsable_id == s.uid})


@router.post("/proyectos/{numero}/tecnicos")
async def tecnicos(numero: int, request: Request, s: Sesion = Depends(gestion)):
    """Técnicos asignados: ven la ficha, sus archivos y notas, y los tickets del proyecto. Los nuevos reciben un aviso."""
    from app.modelos import ProyectoTecnico
    from app.servicios import avisos
    p = _proyecto(s, numero)
    f = await request.form()
    validos = {u.id: u for u in _personal(s)}
    nuevos = {_uuid(v) for v in f.getlist("tecnicos")} & set(validos)
    antes = psvc.tecnicos_de(s.db, p)
    for uid in antes - nuevos:
        s.db.execute(ProyectoTecnico.__table__.delete().where(ProyectoTecnico.proyecto_id == p.id, ProyectoTecnico.usuario_id == uid))
    for uid in nuevos - antes:
        s.db.add(ProyectoTecnico(tenant_id=s.tid, proyecto_id=p.id, usuario_id=uid))
        avisos.notificar(s.db, s.tenant, validos[uid], f"Te han asignado al proyecto {p.numero}", p.nombre, f"/proyectos/{p.numero}")
    auditar(s, "proyecto_tecnicos", "proyecto", p.numero, tecnicos=len(nuevos))
    s.db.commit()
    return redirigir(f"/proyectos/{numero}", request, ("ok", "Técnicos guardados"))


@router.post("/proyectos/{numero}/notas")
async def notas_equipo(numero: int, request: Request, s: Sesion = Depends(staff)):
    p = _proyecto(s, numero)
    if s.rol not in ("admin", "coordinador") and p.responsable_id != s.uid:
        raise HTTPException(403, "Solo coordinación o el responsable del proyecto")
    p.notas_equipo = str((await request.form()).get("notas_equipo", "")).strip()[:20000]
    auditar(s, "proyecto_notas", "proyecto", p.numero)
    s.db.commit()
    return redirigir(f"/proyectos/{numero}#notas", request, ("ok", "Notas guardadas"))


@router.post("/proyectos/{numero}/archivos")
async def subir_archivos(numero: int, request: Request, s: Sesion = Depends(staff)):
    from app.servicios import adjuntos as adj
    p = _proyecto(s, numero)
    f = await request.form()
    n = 0
    for archivo in f.getlist("archivos"):
        if not getattr(archivo, "filename", ""):
            continue
        try:
            adj.guardar(s.db, s.tenant, archivo.filename, await archivo.read(), subido_por_id=s.uid, proyecto_id=p.id)
            n += 1
        except adj.AdjuntoNoValido as e:
            s.db.rollback()
            return redirigir(f"/proyectos/{numero}#archivos", request, ("peligro", f"{archivo.filename}: {e}"))
    if not n:
        return redirigir(f"/proyectos/{numero}#archivos", request, ("aviso", "Elige al menos un archivo"))
    auditar(s, "proyecto_archivos", "proyecto", p.numero, archivos=n)
    s.db.commit()
    return redirigir(f"/proyectos/{numero}#archivos", request, ("ok", f"{n} {'archivo añadido' if n == 1 else 'archivos añadidos'}"))


@router.post("/proyectos/{numero}/archivos/{aid}/quitar")
def quitar_archivo(numero: int, aid: str, request: Request, s: Sesion = Depends(staff)):
    from app.modelos import Adjunto
    from app.servicios import adjuntos as adj
    p = _proyecto(s, numero)
    a = s.db.execute(select(Adjunto).where(Adjunto.tenant_id == s.tid, Adjunto.proyecto_id == p.id, Adjunto.id == _uuid(aid))).scalar_one_or_none()
    if a is None:
        raise HTTPException(404, "Archivo no encontrado")
    if s.rol not in ("admin", "coordinador") and a.subido_por_id != s.uid:
        raise HTTPException(403, "Solo coordinación o quien lo subió puede quitarlo")
    ruta, nombre = a.ruta, a.nombre
    s.db.delete(a)
    auditar(s, "proyecto_archivo_quitado", "proyecto", p.numero, archivo=nombre)
    s.db.commit()
    adj.borrar_archivo(ruta)
    return redirigir(f"/proyectos/{numero}#archivos", request, ("ok", "Archivo quitado"))


@router.post("/proyectos/{numero}")
async def guardar(numero: int, request: Request, s: Sesion = Depends(gestion)):
    p = _proyecto(s, numero)
    f = await request.form()
    antes = p.minutos_presupuestados
    error = _rellenar(s, p, f)
    if error:
        s.db.rollback()
        return redirigir(f"/proyectos/{numero}", request, ("peligro", error))
    if p.minutos_presupuestados != antes:
        p.aviso_nivel = 0  # se recalcula en el siguiente ciclo con el presupuesto nuevo
    auditar(s, "proyecto_modificado", "proyecto", p.numero, estado=p.estado, minutos=p.minutos_presupuestados)
    s.db.commit()
    return redirigir(f"/proyectos/{numero}", request, ("ok", "Guardado"))


@router.post("/proyectos/{numero}/vincular")
async def vincular(numero: int, request: Request, s: Sesion = Depends(gestion)):
    p = _proyecto(s, numero)
    f = await request.form()
    numeros = {int(x) for x in re.findall(r"\d+", " ".join(str(v) for v in f.getlist("tickets")))}
    if not numeros:
        return redirigir(f"/proyectos/{numero}", request, ("aviso", "Elige o escribe los números de ticket"))
    hechos, fuera, vistos = [], [], set()
    for t in s.db.execute(select(Ticket).where(Ticket.tenant_id == s.tid, Ticket.numero.in_(numeros))).scalars():
        vistos.add(t.numero)
        if t.empresa_id != p.empresa_id:
            fuera.append(f"{t.codigo} es de otro cliente")
        elif t.proyecto_id and t.proyecto_id != p.id:
            fuera.append(f"{t.codigo} ya está en otro proyecto")
        else:
            t.proyecto_id = p.id
            hechos.append(t.numero)
    fuera += [f"#{n} no existe" for n in sorted(numeros - vistos)]
    if hechos:
        auditar(s, "proyecto_tickets_vinculados", "proyecto", p.numero, tickets=sorted(hechos))
    s.db.commit()
    texto = (f"Vinculados: {', '.join('#' + str(n) for n in sorted(hechos))}" if hechos else "Ninguno vinculado") + (
        ". " + "; ".join(fuera) if fuera else "")
    return redirigir(f"/proyectos/{numero}", request, ("ok" if hechos and not fuera else "aviso", texto))


@router.post("/proyectos/{numero}/quitar/{ticket}")
def quitar(numero: int, ticket: int, request: Request, s: Sesion = Depends(gestion)):
    p = _proyecto(s, numero)
    t = s.db.execute(select(Ticket).where(Ticket.tenant_id == s.tid, Ticket.numero == ticket, Ticket.proyecto_id == p.id)).scalar_one_or_none()
    if t is None:
        raise HTTPException(404, "Ese ticket no está en el proyecto")
    t.proyecto_id = None
    auditar(s, "proyecto_ticket_quitado", "proyecto", p.numero, ticket=ticket)
    s.db.commit()
    return redirigir(f"/proyectos/{numero}", request, ("ok", f"#{ticket} ya no está en el proyecto (su tiempo vuelve a la bolsa del cliente)"))


@router.post("/tickets/{numero}/proyecto")
async def proyecto_del_ticket(numero: int, request: Request, s: Sesion = Depends(gestion)):
    """Selector de la ficha del ticket."""
    t = s.db.execute(select(Ticket).where(Ticket.tenant_id == s.tid, Ticket.numero == numero)).scalar_one_or_none()
    if t is None:
        raise HTTPException(404, "Ticket no encontrado")
    f = await request.form()
    pid = _uuid(f.get("proyecto_id"))
    if pid is None:
        t.proyecto_id = None
        aviso = ("ok", "Quitado del proyecto")
    else:
        p = s.db.execute(select(Proyecto).where(Proyecto.tenant_id == s.tid, Proyecto.id == pid)).scalar_one_or_none()
        if p is None or p.empresa_id != t.empresa_id:
            return redirigir(f"/tickets/{numero}", request, ("peligro", "Ese proyecto no es del cliente del ticket"))
        t.proyecto_id = p.id
        aviso = ("ok", f"Vinculado al proyecto {p.numero}")
    auditar(s, "ticket_proyecto", "ticket", numero, proyecto=str(pid or ""))
    s.db.commit()
    return redirigir(f"/tickets/{numero}", request, aviso)


@router.get("/proyectos/{numero}/informe.pdf")
def informe_pdf(numero: int, nota: str = "", s: Sesion = Depends(gestion)):
    """Vista previa del informe (no se envía nada: para enviarlo se prepara en Informes y necesita aprobación)."""
    from app.modelos import Informe
    from app.servicios import informes as isvc
    p = _proyecto(s, numero)
    datos = isvc.generar_pdf(s.db, s.tenant, Informe(tenant_id=s.tid, numero=0, tipo="proyecto", empresa_id=p.empresa_id,
                                                      proyecto_id=p.id, nota=nota[:2000], destinatarios=[]))
    return Response(datos, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="proyecto-{p.numero}.pdf"', "Cache-Control": "no-store"})


