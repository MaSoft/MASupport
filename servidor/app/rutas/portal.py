"""Portal del cliente, solicitud de alta y encuesta de satisfacción."""

from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.ajustes_empresa import ajuste
from app.bd import fijar_tenant, get_db
from app.contexto import Sesion, requiere, tenant_actual
from app.limites import limitador
from app.modelos import Adjunto, Asistencia, CorreoPendiente, DiagnosticoEquipo, Empresa, Equipo, Mensaje, Tenant, Ticket
from app.permisos import filtro_tickets
from app.seguridad.sesiones import verificar_csrf
from app.servicios import adjuntos as adj
from app.servicios import asistencias as asvc
from app.servicios import avisos, diagnostico
from app.servicios import tickets as svc
from app.servicios.auditoria import auditar
from app.web import plantillas, redirigir

router = APIRouter(dependencies=[Depends(verificar_csrf)])
# Sin CSRF ni sesión: lo llama la herramienta de diagnóstico del cliente con su código de un solo uso.
router_publico = APIRouter()
cliente = requiere("cliente")


def _ticket(s: Sesion, numero: int) -> Ticket:
    # También por el número que tenía antes de renumerar (enlaces y correos antiguos): nunca coincide con uno actual.
    t = s.db.execute(select(Ticket).where(filtro_tickets(s), or_(Ticket.numero == numero, Ticket.numero_anterior == numero))).scalar_one_or_none()
    if t is None:
        raise HTTPException(404, "Esta solicitud no existe o no tienes acceso")
    return t


@router.get("/portal", response_class=HTMLResponse)
def inicio(request: Request, ver: str = "abiertas", s: Sesion = Depends(cliente)):
    estados = svc.ABIERTOS if ver != "cerradas" else ("resuelto", "cerrado")
    tickets = s.db.execute(select(Ticket).where(filtro_tickets(s), Ticket.estado.in_(estados)).order_by(Ticket.actualizado.desc()).limit(200)).scalars().all()
    cuenta = s.db.execute(select(func.count()).select_from(Ticket).where(filtro_tickets(s), Ticket.estado.in_(svc.ABIERTOS))).scalar()
    empresa = s.db.get(Empresa, s.contacto.empresa_id) if s.contacto and s.contacto.empresa_id else None
    return plantillas.respuesta(request, "portal/inicio.html", {"tickets": tickets, "ver": ver, "abiertas": cuenta, "empresa": empresa})


@router.get("/portal/nuevo", response_class=HTMLResponse)
def form_nuevo(request: Request, s: Sesion = Depends(cliente)):
    from app.modelos import Contacto
    companeros = []
    if s.contacto is not None and s.contacto.empresa_id:
        companeros = s.db.execute(select(Contacto).where(
            Contacto.tenant_id == s.tid, Contacto.empresa_id == s.contacto.empresa_id, Contacto.id != s.contacto.id,
            Contacto.activo.is_(True), Contacto.bloqueado_en.is_(None), Contacto.email != "").order_by(Contacto.nombre).limit(200)).scalars().all()
    from app.servicios import categorias as cats
    return plantillas.respuesta(request, "portal/nuevo.html", {"companeros": companeros, "categorias": cats.lista(s.db, s.tenant)})


def _texto_navegador(crudo: str) -> str:
    try:
        d = json.loads(crudo or "{}")
    except ValueError:
        return ""
    if not isinstance(d, dict):
        return ""
    etiquetas = (("navegador", "Navegador"), ("plataforma", "Plataforma"), ("pantalla", "Pantalla"), ("nucleos", "Núcleos"),
                 ("memoria_gb", "Memoria aprox. (GB)"), ("idioma", "Idioma"), ("zona", "Zona horaria"), ("conexion", "Conexión"))
    return "\n".join(f"{t}: {str(d[k])[:300]}" for k, t in etiquetas if d.get(k) not in (None, ""))


def _uuid_o_none(v):
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None


def _datos_equipo(s: Sesion, t: Ticket, f) -> None:
    """Nombre del equipo escrito por el cliente o diagnóstico recibido, y datos del navegador: nota interna en el ticket.
    Si el nombre o el número de serie coinciden con un equipo del inventario de su empresa, se vincula al ticket."""
    from app.servicios import it as itsvc
    partes = []
    escrito = str(f.get("nombre_equipo", "")).strip()[:80]
    if escrito:
        partes.append(f"Nombre de equipo escrito por el cliente: {escrito}")
        if t.empresa_id:
            e = s.db.execute(select(Equipo).where(Equipo.tenant_id == s.tid, Equipo.empresa_id == t.empresa_id,
                                                  Equipo.estado != "retirado", Equipo.nombre.ilike(escrito))).scalars().first()
            if e is not None:
                itsvc.vincular_ticket(s.db, t, e, s.usuario)
                partes.append(f"Coincide con el equipo del inventario: {itsvc.nombre_equipo(e)}")
    did = _uuid_o_none(f.get("diagnostico_id"))
    if did:
        d = s.db.execute(select(DiagnosticoEquipo).where(DiagnosticoEquipo.tenant_id == s.tid, DiagnosticoEquipo.id == did,
                                                         DiagnosticoEquipo.usuario_id == s.uid)).scalar_one_or_none()
        if d is not None and d.datos and d.ticket_id is None:
            diagnostico.asociar(d, t)
            partes.append(diagnostico.texto(d.datos))
            e = diagnostico.equipo_por_serie(s.db, t.empresa_id, d.datos)
            if e is not None:
                itsvc.vincular_ticket(s.db, t, e, s.usuario)
                partes.append(f"Coincide con el equipo del inventario: {e.nombre or itsvc.nombre_equipo(e)}")
    nav = _texto_navegador(str(f.get("navegador", ""))[:4000])
    if nav:
        partes.append("Datos del navegador desde el que se envió\n" + nav)
    if partes:
        s.db.add(Mensaje(tenant_id=s.tid, ticket_id=t.id, autor_nombre="Datos del equipo", tipo="interno", cuerpo="\n\n".join(partes), origen="web"))


@router.post("/portal/nuevo")
async def crear(request: Request, s: Sesion = Depends(cliente)):
    f = await request.form()
    asunto = str(f.get("asunto", "")).strip()[:250]
    cuerpo = str(f.get("descripcion", "")).strip()[:20000]
    if not asunto or not cuerpo:
        return redirigir("/portal/nuevo", request, ("peligro", "Escribe el asunto y la descripción"))
    impacto = str(f.get("impacto", "puedo_trabajar"))
    from app.modelos import Categoria
    cid = _uuid_o_none(f.get("categoria_id"))
    categoria = s.db.get(Categoria, cid) if cid else None
    t = svc.crear_ticket(s.db, s.tenant, asunto=asunto, cuerpo=cuerpo, origen="portal", contacto=s.contacto,
                         impacto=impacto if impacto in ajuste(s.tenant, "impacto_portal") else None,
                         categoria_id=categoria.id if categoria is not None and categoria.tenant_id == s.tid and categoria.activa else None)
    s.db.flush()
    primero = s.db.execute(select(Mensaje).where(Mensaje.ticket_id == t.id)).scalars().first()
    _datos_equipo(s, t, f)
    errores = []
    for archivo in f.getlist("adjuntos")[:10]:
        if getattr(archivo, "filename", ""):
            try:
                adj.guardar(s.db, s.tenant, archivo.filename, await archivo.read(), ticket_id=t.id, mensaje_id=primero.id if primero else None)
            except adj.AdjuntoNoValido as e:
                errores.append(f"No se adjuntó {archivo.filename}: {e}")
    errores += _poner_copias(s, t, str(f.get("copia", ""))[:3000])
    s.db.commit()
    aviso = ("aviso", f"Solicitud {t.codigo} enviada. " + "; ".join(errores)) if errores else ("ok", f"Solicitud {t.codigo} enviada")
    return redirigir(f"/portal/tickets/{t.numero}", request, aviso)


@router.get("/portal/tickets/{numero}", response_class=HTMLResponse)
def ver(numero: int, request: Request, s: Sesion = Depends(cliente)):
    t = _ticket(s, numero)
    if t.numero != numero:  # enlace con el número de antes de renumerar
        return RedirectResponse(f"/portal/tickets/{t.numero}", status_code=302)
    # Las notas del IT interino (tipo «it») las ven el equipo y el IT interino, nunca los usuarios del cliente.
    mensajes = s.db.execute(select(Mensaje).where(Mensaje.ticket_id == t.id, Mensaje.tipo == "publico").order_by(Mensaje.creado)).scalars().all()
    ids = [m.id for m in mensajes]
    por_mensaje: dict = {}
    for a in s.db.execute(select(Adjunto).where(Adjunto.ticket_id == t.id, Adjunto.interno.is_(False), Adjunto.mensaje_id.in_(ids))).scalars():
        por_mensaje.setdefault(a.mensaje_id, []).append(a)
    partes = s.db.execute(select(Asistencia).where(Asistencia.ticket_id == t.id, Asistencia.estado == "validada").order_by(Asistencia.numero)).scalars().all()
    fusionado_en = s.db.get(Ticket, t.fusionado_en_id) if t.fusionado_en_id else None
    return plantillas.respuesta(request, "portal/ticket.html", {"t": t, "mensajes": mensajes, "por_mensaje": por_mensaje, "partes": partes,
                                                                "fusionado_en": fusionado_en} | _copias_ctx(s, t) | contexto_reclamacion(s, t))


def contexto_reclamacion(s: Sesion, t: Ticket) -> dict:
    """Escalado externo (0.27.0): lo que necesita _reclamacion.html en la ficha del cliente o del IT interino."""
    from app.modelos import Usuario
    from app.servicios import reclamaciones as rec
    r = rec.situacion(s.db, s.tenant, s.usuario, t)
    ids = {e.atendido_por_id for e in r["lista"] if e.atendido_por_id}
    nombres = dict(s.db.execute(select(Usuario.id, Usuario.nombre).where(Usuario.id.in_(ids))).all()) if ids else {}
    return {"rec": r, "MOTIVOS_REC": rec.MOTIVOS, "nombres_rec": nombres}


def reclamar_ticket(s: Sesion, t: Ticket, request: Request, form, volver: str):
    from app.servicios import reclamaciones as rec
    try:
        rec.reclamar(s.db, s.tenant, t, s.usuario, str(form.get("motivo", "")), str(form.get("explicacion", "")))
    except rec.ErrorReclamacion as e:
        s.db.rollback()
        return redirigir(volver + "#reclamacion", request, ("aviso", str(e)))
    auditar(s, "reclamacion_enviada", "ticket", t.numero)
    s.db.commit()
    return redirigir(volver + "#reclamacion", request, ("ok", "Reclamación enviada a coordinación: verás aquí su respuesta"))


@router.post("/portal/tickets/{numero}/reclamar")
async def reclamar(numero: int, request: Request, s: Sesion = Depends(cliente)):
    t = _ticket(s, numero)
    return reclamar_ticket(s, t, request, await request.form(), f"/portal/tickets/{t.numero}")


def _copias_ctx(s: Sesion, t: Ticket) -> dict:
    """Quita de la copia quien abrió la solicitud, o cada cual a sí mismo."""
    from app.rutas.tickets_web import copias_ctx
    propio = s.contacto is not None and t.contacto_id == s.contacto.id
    return copias_ctx(s, t) | {"puede_quitar": lambda c: propio or (s.contacto is not None and c.contacto_id == s.contacto.id)}


def _poner_copias(s: Sesion, t: Ticket, texto: str, avisar: bool = True) -> list[str]:
    return svc.poner_varias(s.db, s.tenant, t, texto, puesto_por=s.contacto.nombre if s.contacto else s.usuario.nombre, avisar=avisar)


@router.post("/portal/tickets/{numero}/copias")
async def poner_copia(numero: int, request: Request, s: Sesion = Depends(cliente)):
    t = _ticket(s, numero)
    f = await request.form()
    try:
        c = svc.poner_en_copia(s.db, s.tenant, t, str(f.get("email", "")), str(f.get("nombre", "")),
                               puesto_por=s.contacto.nombre if s.contacto else s.usuario.nombre)
    except svc.ErrorCopia as e:
        return redirigir(f"/portal/tickets/{numero}#copias", request, ("aviso", str(e)))
    auditar(s, "ticket_copia_anadida", "ticket", t.numero, email=c.email)
    s.db.commit()
    return redirigir(f"/portal/tickets/{numero}#copias", request, ("ok", f"{c.email} en copia: le hemos avisado por correo"))


@router.post("/portal/tickets/{numero}/copias/{copia_id}/quitar")
def quitar_copia(numero: int, copia_id: str, request: Request, s: Sesion = Depends(cliente)):
    t = _ticket(s, numero)
    cid = _uuid_o_none(copia_id)
    copia = next((c for c in svc.copias_de(s.db, t) if c.id == cid), None)
    if copia is None or not _copias_ctx(s, t)["puede_quitar"](copia):
        return redirigir(f"/portal/tickets/{numero}", request, ("aviso", "Solo quien abrió la solicitud puede quitar a otros de la copia"))
    svc.quitar_copia(s.db, t, copia.id, s.contacto.nombre if s.contacto else s.usuario.nombre)
    auditar(s, "ticket_copia_quitada", "ticket", t.numero, copia=str(copia.id))
    s.db.commit()
    # Quien se quita a sí mismo ya no ve la solicitud (si no tenía otro acceso).
    destino = f"/portal/tickets/{numero}" if s.db.execute(select(Ticket.id).where(filtro_tickets(s), Ticket.id == t.id)).first() else "/portal"
    return redirigir(destino, request, ("ok", "Quitado de la copia"))


@router.post("/portal/tickets/{numero}/responder")
async def responder(numero: int, request: Request, s: Sesion = Depends(cliente)):
    t = _ticket(s, numero)
    f = await request.form()
    cuerpo = str(f.get("cuerpo", "")).strip()[:20000]
    archivos = [x for x in f.getlist("adjuntos")[:10] if getattr(x, "filename", "")]
    if not cuerpo and not archivos:
        return redirigir(f"/portal/tickets/{numero}", request, ("aviso", "Escribe tu mensaje"))
    # Los nuevos en copia reciben ya este mensaje (sin el aviso de bienvenida aparte).
    errores = _poner_copias(s, t, str(f.get("copia", "")), avisar=False)
    m = svc.responder(s.db, s.tenant, t, cuerpo or "(adjuntos)", contacto=s.contacto)
    s.db.flush()
    for archivo in archivos:
        try:
            adj.guardar(s.db, s.tenant, archivo.filename, await archivo.read(), ticket_id=t.id, mensaje_id=m.id)
        except adj.AdjuntoNoValido:
            pass
    s.db.commit()
    return redirigir(f"/portal/tickets/{numero}", request, ("aviso", "Mensaje enviado. " + "; ".join(errores)) if errores else ("ok", "Mensaje enviado"))


@router.post("/portal/tickets/{numero}/cerrar")
def cerrar(numero: int, request: Request, s: Sesion = Depends(cliente)):
    t = _ticket(s, numero)
    if t.estado in svc.ABIERTOS:
        svc.mensaje_sistema(s.db, t, f"El cliente ({s.usuario.nombre}) indica que ya está resuelto")
        svc.cambiar_estado(s.db, s.tenant, t, "resuelto", avisar_cliente=False)
        if t.asignado_id:
            from app.modelos import Usuario
            avisos.notificar(s.db, s.tenant, s.db.get(Usuario, t.asignado_id), f"El cliente ha cerrado {t.codigo}", t.asunto, f"/tickets/{t.numero}")
        s.db.commit()
    return redirigir(f"/portal/tickets/{numero}", request, ("ok", "Gracias. La solicitud queda resuelta."))


@router.post("/portal/tickets/{numero}/reabrir")
def reabrir(numero: int, request: Request, s: Sesion = Depends(cliente)):
    t = _ticket(s, numero)
    if t.estado in ("resuelto", "cerrado"):
        svc.cambiar_estado(s.db, s.tenant, t, "abierto", avisar_cliente=False)
        svc.mensaje_sistema(s.db, t, f"Reabierto por el cliente ({s.usuario.nombre})")
        s.db.commit()
    return redirigir(f"/portal/tickets/{numero}", request, ("ok", "Solicitud reabierta"))


@router.get("/portal/tickets/{numero}/parte/{asistencia}")
def parte(numero: int, asistencia: int, s: Sesion = Depends(cliente)):
    t = _ticket(s, numero)
    a = s.db.execute(select(Asistencia).where(Asistencia.tenant_id == s.tid, Asistencia.ticket_id == t.id, Asistencia.numero == asistencia,
                                              Asistencia.estado == "validada")).scalar_one_or_none()
    if a is None:
        raise HTTPException(404)
    return Response(asvc.pdf_parte(s.db, s.tenant, a, t), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="parte_{a.numero}.pdf"'})


# ---- Solicitud de alta en el portal ----------------------------------------------------------------------------

@router.get("/portal/alta", response_class=HTMLResponse)
def form_alta(request: Request, tenant: Tenant = Depends(tenant_actual)):
    if not ajuste(tenant, "registro_portal"):
        raise HTTPException(404)
    return plantillas.respuesta(request, "portal/alta.html", {"enviado": False})


@router.post("/portal/alta")
@limitador.limit("5/hour")
def pedir_alta(request: Request, nombre: str = Form(""), email: str = Form(""), empresa: str = Form(""), telefono: str = Form(""),
               comentario: str = Form(""), acepto: str = Form(""), web: str = Form(""), db: Session = Depends(get_db),
               tenant: Tenant = Depends(tenant_actual)):
    if not ajuste(tenant, "registro_portal"):
        raise HTTPException(404)
    email = email.strip().lower()[:254]
    # «web» es un campo oculto: si viene relleno, lo ha rellenado un robot.
    if web or not nombre.strip() or "@" not in email or not acepto:
        if not web:
            return plantillas.respuesta(request, "portal/alta.html", {"enviado": False, "error": "Rellena tu nombre y correo y acepta la información de privacidad"}, 400)
        return plantillas.respuesta(request, "portal/alta.html", {"enviado": True})
    ya = db.execute(select(CorreoPendiente).where(CorreoPendiente.tenant_id == tenant.id, CorreoPendiente.remitente == email,
                                                  CorreoPendiente.motivo == "solicitud_alta", CorreoPendiente.estado == "pendiente")).first()
    if ya is None:
        db.add(CorreoPendiente(tenant_id=tenant.id, motivo="solicitud_alta", remitente=email, nombre_remitente=nombre.strip()[:160],
                               cuerpo=comentario.strip()[:2000], datos={"empresa": empresa.strip()[:160], "telefono": telefono.strip()[:40]}))
        avisos.notificar_varios(db, tenant, avisos.coordinadores(db, tenant.id), "Solicitud de acceso al portal", f"{nombre} · {email}", "/revisar")
        db.commit()
    return plantillas.respuesta(request, "portal/alta.html", {"enviado": True})


# ---- Diagnóstico del equipo --------------------------------------------------------------------------------

def _diagnostico(s: Sesion, did: str) -> DiagnosticoEquipo:
    ident = _uuid_o_none(did)
    d = s.db.execute(select(DiagnosticoEquipo).where(DiagnosticoEquipo.tenant_id == s.tid, DiagnosticoEquipo.id == ident,
                                                     DiagnosticoEquipo.usuario_id == s.uid)).scalar_one_or_none() if ident else None
    if d is None:
        raise HTTPException(404, "Diagnóstico no encontrado")
    return d


@router.post("/portal/diagnostico", response_class=HTMLResponse)
@limitador.limit("20/hour")
def diagnostico_nuevo(request: Request, s: Sesion = Depends(cliente)):
    d = diagnostico.nuevo(s.db, s.tenant, s.usuario)
    s.db.commit()
    return plantillas.respuesta(request, "portal/_diagnostico.html", {"d": d})


@router.get("/portal/diagnostico/{did}/archivo")
def diagnostico_archivo(did: str, s: Sesion = Depends(cliente)):
    d = _diagnostico(s, did)
    if d.recibido_en:
        raise HTTPException(409, "Este diagnóstico ya se recibió")
    token = diagnostico.renovar_token(d)
    url = svc.url_base(s.db, s.tenant, "usuarios") + f"/diagnostico/{token}"
    datos = diagnostico.archivo_bat(url, s.tenant.nombre)
    s.db.commit()
    return Response(datos, media_type="application/octet-stream",
                    headers={"Content-Disposition": 'attachment; filename="diagnostico-equipo.bat"', "Cache-Control": "no-store"})


@router.get("/portal/diagnostico/{did}", response_class=HTMLResponse)
def diagnostico_estado(did: str, request: Request, s: Sesion = Depends(cliente)):
    """Lo consulta el formulario cada pocos segundos hasta que llegan los datos."""
    d = _diagnostico(s, did)
    return plantillas.respuesta(request, "portal/_diagnostico.html", {"d": d})


@router_publico.get("/app/descargar/{codigo}")
def descargar_apk_movil(codigo: str, request: Request, db: Session = Depends(get_db), tenant: Tenant = Depends(tenant_actual)):
    """Descarga de la APK desde el QR del perfil (enlace firmado de 30 minutos de una persona de esta empresa)."""
    from fastapi.responses import FileResponse

    from app.modelos import Usuario
    from app.servicios import apk
    from app.servicios.auditoria import auditar_sin_sesion
    datos = apk.leer_enlace(codigo)
    info = apk.info()
    if not datos or datos.get("t") != str(tenant.id) or info is None:
        raise HTTPException(404, "El enlace ha caducado: vuelve a abrir tu perfil para generar otro")
    fijar_tenant(db, tenant.id)
    u = db.get(Usuario, uuid.UUID(datos["u"]))
    if u is None or not u.activo:
        raise HTTPException(404, "El enlace ya no es válido")
    from app.contexto import ip_de
    auditar_sin_sesion(db, tenant.id, "app_movil_descargada", ip_de(request), u, version=info["version"], desde="qr")
    db.commit()
    return FileResponse(apk.ARCHIVO, media_type=apk.MIME, filename=info["nombre"])


@router_publico.post("/diagnostico/{token}")
@limitador.limit("20/hour")
async def diagnostico_recibir(token: str, request: Request, db: Session = Depends(get_db), tenant: Tenant = Depends(tenant_actual)):
    largo = request.headers.get("content-length")
    if largo and largo.isdigit() and int(largo) > diagnostico.MAX_BYTES:
        raise HTTPException(413, "Demasiados datos")
    cuerpo = await request.body()
    if len(cuerpo) > diagnostico.MAX_BYTES:
        raise HTTPException(413, "Demasiados datos")
    fijar_tenant(db, tenant.id)
    d = diagnostico.por_token(db, tenant.id, token)
    if d is None:
        raise HTTPException(404, "El código no es válido o ha caducado: descarga de nuevo el archivo desde el portal")
    try:
        diagnostico.recibir(d, json.loads(cuerpo.decode("utf-8-sig")))
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(422, "Datos no válidos") from None
    db.commit()
    return {"ok": True}


# ---- Encuesta de satisfacción ---------------------------------------------------------------------------------

def _ticket_encuesta(db: Session, tenant: Tenant, token: str) -> Ticket:
    datos = svc.leer_token_encuesta(token)
    if datos is None or datos[0] != tenant.id:
        raise HTTPException(404, "El enlace no es válido o ha caducado")
    fijar_tenant(db, tenant.id)
    t = db.get(Ticket, datos[1])
    if t is None or t.tenant_id != tenant.id:
        raise HTTPException(404, "El enlace no es válido o ha caducado")
    return t


@router.get("/encuesta/{token}", response_class=HTMLResponse)
def encuesta(token: str, request: Request, db: Session = Depends(get_db), tenant: Tenant = Depends(tenant_actual)):
    t = _ticket_encuesta(db, tenant, token)
    return plantillas.respuesta(request, "portal/encuesta.html", {"t": t, "token": token, "hecho": t.satisfaccion is not None})


@router.post("/encuesta/{token}")
@limitador.limit("10/hour")
def votar(token: str, request: Request, nota: int = Form(0), comentario: str = Form(""), db: Session = Depends(get_db),
          tenant: Tenant = Depends(tenant_actual)):
    t = _ticket_encuesta(db, tenant, token)
    if 1 <= nota <= 5 and t.satisfaccion is None:
        t.satisfaccion = nota
        t.satisfaccion_comentario = comentario.strip()[:1000]
        db.commit()
    return plantillas.respuesta(request, "portal/encuesta.html", {"t": t, "token": token, "hecho": True})


_ = RedirectResponse
