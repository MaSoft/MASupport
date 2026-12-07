"""API de la APK de técnicos (propios y externos). JSON, token por dispositivo.

- Autenticación: «Authorization: Bearer mas_<prefijo>_<secreto>»; en la base de datos solo el hash. El dominio de la
  petición fija la empresa (igual que la web) y el token debe ser de esa empresa.
- Mismos permisos que la web (permisos.py). Sin cookies: no aplica CSRF.
- Sin cobertura: la APK guarda las operaciones y las reenvía con «Idempotency-Key»; una clave repetida devuelve la
  respuesta guardada y no aplica nada dos veces. Las horas tomadas sin conexión («momento») se aceptan si son de los
  últimos 7 días y no del futuro; si no, se usa la hora del servidor.
"""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.bd import get_db
from app.contexto import Sesion, ip_de, tenant_actual
from app.limites import limitador
from app.modelos import (
    Asistencia, Cita, CodigoVinculacion, Contacto, Empresa, EmpresaExterna, Mensaje, Notificacion, OperacionApi,
    RegistroTiempo, Tenant, Ticket, TicketMarca, TicketNovedad, TokenDispositivo, Usuario,
)
from app.permisos import ROLES_EXTERNOS, ROLES_STAFF, exige_2fa, filtro_asistencias, filtro_tickets
from app.seguridad.cifrado import descifrar
from app.seguridad.claves import comprobar_contrasena, comprobar_totp, coste_senuelo, huella, iguales, token_seguro
from app.servicios import asistencias as asvc
from app.servicios import it
from app.servicios import tickets as tsvc
from app.servicios import tiempo
from app.servicios.auditoria import auditar, auditar_sin_sesion
from app.version import VERSION

router = APIRouter(prefix="/api/v1")


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def _iso(d: datetime | None) -> str | None:
    return d.astimezone(timezone.utc).isoformat() if d else None


def _momento(texto: str | None) -> datetime:
    """Hora tomada en el móvil (sin conexión) si es razonable; si no, la del servidor."""
    if not texto:
        return ahora()
    try:
        d = datetime.fromisoformat(str(texto).replace("Z", "+00:00"))
    except ValueError:
        return ahora()
    if d.tzinfo is None:
        return ahora()
    if ahora() - timedelta(days=7) <= d <= ahora() + timedelta(minutes=5):
        return d
    return ahora()


def _emitir_token(db: Session, u: Usuario, nombre: str) -> str:
    import secrets
    prefijo = secrets.token_hex(4)  # solo [0-9a-f]: el token se separa por «_» y el secreto sí puede llevarlo
    secreto = token_seguro(32)
    completo = f"mas_{prefijo}_{secreto}"
    db.add(TokenDispositivo(tenant_id=u.tenant_id, usuario_id=u.id, nombre=(nombre or "Móvil")[:80], prefijo=prefijo, hash=huella(completo)))
    return completo


def sesion_api(request: Request, authorization: str = Header(""), db: Session = Depends(get_db),
               tenant: Tenant = Depends(tenant_actual)) -> Sesion:
    valor = authorization.removeprefix("Bearer ").strip()
    partes = valor.split("_", 2)
    if len(partes) != 3 or partes[0] != "mas":
        raise HTTPException(401, "Falta el token del dispositivo")
    t = db.execute(select(TokenDispositivo).where(TokenDispositivo.tenant_id == tenant.id, TokenDispositivo.prefijo == partes[1],
                                                  TokenDispositivo.revocado.is_(False))).scalar_one_or_none()
    if t is None or not iguales(t.hash, huella(valor)):
        raise HTTPException(401, "Dispositivo no vinculado o desvinculado")
    u = db.get(Usuario, t.usuario_id)
    # La aplicación es solo para el personal técnico y las subcontratas (lista de permitidos: un rol nuevo queda fuera).
    if u is None or not u.activo or u.tenant_id != tenant.id or u.rol not in ROLES_STAFF + ROLES_EXTERNOS:
        raise HTTPException(401, "Usuario sin acceso")
    if exige_2fa(u) and not u.totp_activo:
        raise HTTPException(403, "Activa el doble factor en la web para usar la aplicación")
    if t.ultimo_uso is None or ahora() - t.ultimo_uso > timedelta(minutes=5):
        t.ultimo_uso = ahora()
        db.commit()
    s = Sesion(usuario=u, tenant=tenant, db=db, ip=ip_de(request))
    s.extra["token_id"] = t.id
    return s


def idempotente(s: Sesion, clave: str | None):
    if not clave:
        return None
    op = s.db.execute(select(OperacionApi).where(OperacionApi.tenant_id == s.tid, OperacionApi.usuario_id == s.uid,
                                                 OperacionApi.clave == clave[:80])).scalar_one_or_none()
    return JSONResponse(op.respuesta) if op is not None else None


def guardar_op(s: Sesion, clave: str | None, respuesta: dict) -> dict:
    if clave:
        s.db.add(OperacionApi(tenant_id=s.tid, usuario_id=s.uid, clave=clave[:80], respuesta=respuesta))
    s.db.commit()
    return respuesta


# ---- Vinculación ----------------------------------------------------------------------------------------------------

@router.get("/info")
def info(tenant: Tenant = Depends(tenant_actual)):
    return {"nombre": tenant.nombre, "color": tenant.color, "version": VERSION}


@router.post("/vincular")
@limitador.limit("10/minute")
async def vincular(request: Request, db: Session = Depends(get_db), tenant: Tenant = Depends(tenant_actual)):
    datos = await request.json()
    codigo = str(datos.get("codigo", ""))
    c = db.execute(select(CodigoVinculacion).where(CodigoVinculacion.tenant_id == tenant.id, CodigoVinculacion.hash == huella(codigo))).scalar_one_or_none()
    if c is None or c.usado or c.caduca < ahora():
        raise HTTPException(400, "El código QR no es válido o ha caducado. Genera otro en la web.")
    u = db.get(Usuario, c.usuario_id)
    if u is None or not u.activo:
        raise HTTPException(400, "Usuario sin acceso")
    c.usado = True
    token = _emitir_token(db, u, str(datos.get("dispositivo", "Móvil")))
    auditar_sin_sesion(db, tenant.id, "movil_vinculado_qr", ip_de(request), u, dispositivo=str(datos.get("dispositivo", ""))[:80])
    db.commit()
    return {"token": token, "usuario": {"nombre": u.nombre, "rol": u.rol}}


@router.post("/sesion")
@limitador.limit("10/minute")
async def iniciar_sesion(request: Request, db: Session = Depends(get_db), tenant: Tenant = Depends(tenant_actual)):
    datos = await request.json()
    email = str(datos.get("email", "")).strip().lower()
    clave = str(datos.get("clave", ""))
    u = db.execute(select(Usuario).where(Usuario.tenant_id == tenant.id, Usuario.email == email)).scalar_one_or_none()
    if u is None or not u.activo or not u.password_hash or u.rol not in ROLES_STAFF + ROLES_EXTERNOS:
        coste_senuelo(clave)
        raise HTTPException(401, "Correo o contraseña incorrectos")
    if u.bloqueado_hasta and u.bloqueado_hasta > ahora():
        raise HTTPException(429, "Demasiados intentos. Espera unos minutos.")
    if not comprobar_contrasena(clave, u.password_hash):
        u.intentos_fallidos += 1
        if u.intentos_fallidos >= 5:
            u.bloqueado_hasta, u.intentos_fallidos = ahora() + timedelta(minutes=15), 0
        db.commit()
        raise HTTPException(401, "Correo o contraseña incorrectos")
    if exige_2fa(u) and not u.totp_activo:
        raise HTTPException(403, "Activa el doble factor en la web antes de usar la aplicación")
    if u.totp_activo:
        if not datos.get("codigo"):
            return JSONResponse({"detail": "Falta el código del doble factor", "necesita_codigo": True}, status_code=401)
        if not comprobar_totp(descifrar(u.totp_secreto, "totp"), str(datos.get("codigo"))):
            u.intentos_fallidos += 1
            db.commit()
            raise HTTPException(401, "Código incorrecto")
    u.intentos_fallidos = 0
    token = _emitir_token(db, u, str(datos.get("dispositivo", "Móvil")))
    auditar_sin_sesion(db, tenant.id, "movil_vinculado_clave", ip_de(request), u)
    db.commit()
    return {"token": token, "usuario": {"nombre": u.nombre, "rol": u.rol}}


@router.delete("/sesion")
def cerrar_sesion(s: Sesion = Depends(sesion_api)):
    s.db.execute(update(TokenDispositivo).where(TokenDispositivo.id == s.extra["token_id"]).values(revocado=True))
    auditar(s, "movil_desvinculado_desde_app", "dispositivo", s.extra["token_id"])
    s.db.commit()
    return {"ok": True}


def _cronos_json(s: Sesion) -> list[dict]:
    lista = []
    for c in tiempo.cronometros_de(s.db, s.tid, s.uid):
        t = s.db.get(Ticket, c.ticket_id)
        if t is not None:
            lista.append({"ticket": t.numero, "ticket_codigo": t.codigo, "asunto": t.asunto, "estado": c.estado, "inicio": _iso(c.inicio),
                          "acumulado_seg": c.acumulado_seg or 0, "segundos": tiempo.segundos(c)})
    return lista


def _fichaje_json(s: Sesion) -> dict:
    from app.servicios import fichajes
    f = fichajes.estado(s.db, s.tenant, s.usuario)
    if not f.get("aplica"):
        return {"aplica": False}
    return {"aplica": True, "estado": f["estado"], "nombre": f["nombre"], "desde": _iso(f["desde"]), "entrada": _iso(f["entrada"]),
            "trabajado_seg": f["trabajado_seg"], "hoy_min": f["hoy_min"], "fichado_hoy": f["fichado_hoy"],
            "dia": fichajes.date_local(s.tenant).isoformat()}


@router.get("/yo")
def yo(s: Sesion = Depends(sesion_api)):
    c = tiempo.cronometro_de(s.db, s.tid, s.uid) if s.staff else None
    t = s.db.get(Ticket, c.ticket_id) if c else None
    no_leidos = len(s.db.execute(select(Notificacion.id).where(Notificacion.tenant_id == s.tid, Notificacion.usuario_id == s.uid,
                                                               Notificacion.leida.is_(False))).all())
    return {"nombre": s.usuario.nombre, "email": s.usuario.email, "rol": s.rol, "externo": s.externo,
            "empresa": {"nombre": s.tenant.nombre, "color": s.tenant.color, "tipo": s.tenant.tipo or "soporte"},
            "dia": tiempo.resumen_dia(s.db, s.tenant, s.usuario) if s.staff else None,
            "cronometro": {"ticket": t.numero, "ticket_codigo": t.codigo, "asunto": t.asunto, "inicio": _iso(c.inicio)} if c and t else None,
            "cronometros": _cronos_json(s) if s.staff else [], "max_cronometros": tiempo.MAX_EN_MARCHA,
            "fichaje": _fichaje_json(s), "avisos_sin_leer": no_leidos}


# ---- Tickets (personal propio) -------------------------------------------------------------------------------------

def _solo_staff(s: Sesion) -> None:
    if not s.staff:
        raise HTTPException(403, "Solo para el personal")


def _ticket(s: Sesion, numero: int) -> Ticket:
    # También por el número que tenía antes de renumerar (enlaces y correos antiguos): nunca coincide con uno actual.
    t = s.db.execute(select(Ticket).where(filtro_tickets(s), or_(Ticket.numero == numero, Ticket.numero_anterior == numero))).scalar_one_or_none()
    if t is None:
        raise HTTPException(404, "Ticket no encontrado")
    return t


def _t_json(s: Sesion, t: Ticket, empresas: dict | None = None) -> dict:
    e = (empresas or {}).get(t.empresa_id) if empresas is not None else (s.db.get(Empresa, t.empresa_id) if t.empresa_id else None)
    from app.modelos import Categoria
    cat = s.db.get(Categoria, t.categoria_id) if t.categoria_id else None
    return {"numero": t.numero, "codigo": t.codigo, "asunto": t.asunto, "estado": t.estado, "prioridad": t.prioridad, "empresa": e.nombre if e else None,
            "tipo": t.tipo, "categoria": cat.nombre if cat else None, "motivo_espera": t.motivo_espera or None,
            "asignado_a_mi": t.asignado_id == s.uid, "actualizado": _iso(t.actualizado),
            # «reabierto» (rojo) o «respuesta» del cliente (azul); null si no espera nada del equipo.
            "atencion": t.atencion or None,
            "vence": _iso(t.vence_respuesta if not t.primera_respuesta_en else t.vence_resolucion)}


@router.get("/tickets")
def tickets(vista: str = "mios", s: Sesion = Depends(sesion_api)):
    _solo_staff(s)
    cond = [filtro_tickets(s), Ticket.estado.in_(tsvc.ABIERTOS)]
    if vista == "mios":
        cond.append(Ticket.asignado_id == s.uid)
    lista = s.db.execute(select(Ticket).where(*cond).order_by(Ticket.actualizado.desc()).limit(200)).scalars().all()
    empresas = {e.id: e for e in s.db.execute(select(Empresa).where(Empresa.id.in_({t.empresa_id for t in lista if t.empresa_id}))).scalars()}
    from app.modelos import Escalado
    escalados = set(s.db.execute(select(Escalado.ticket_id).where(Escalado.ticket_id.in_([t.id for t in lista]), Escalado.atendido_en.is_(None))).scalars()) if lista else set()
    return {"tickets": [_t_json(s, t, empresas) | {"escalado": t.id in escalados} for t in lista]}


@router.get("/tickets/{numero}")
def ticket(numero: int, s: Sesion = Depends(sesion_api)):
    _solo_staff(s)
    t = _ticket(s, numero)
    contacto = s.db.get(Contacto, t.contacto_id) if t.contacto_id else None
    mensajes = s.db.execute(select(Mensaje).where(Mensaje.ticket_id == t.id).order_by(Mensaje.creado)).scalars().all()
    regs = s.db.execute(select(RegistroTiempo).where(RegistroTiempo.ticket_id == t.id, RegistroTiempo.usuario_id == s.uid)).scalars().all()
    autores = {m.autor_contacto_id for m in mensajes if m.autor_contacto_id}
    directivos = set(s.db.execute(select(Contacto.id).where(Contacto.id.in_(autores), Contacto.nivel == "directivo")).scalars()) if autores else set()
    coordinacion = tsvc.autores_de_coordinacion(s.db, t, mensajes)
    from app.servicios import marcas as mk
    esc = mk.escalado_abierto(s.db, t)
    esc_por = s.db.get(Usuario, esc.por_id) if esc and esc.por_id else None
    destacado, seguido = mk.marca(s.db, s.uid, t, "destacado"), mk.marca(s.db, s.uid, t, "seguimiento")
    return _t_json(s, t) | {
        "escalado": {"tipo": esc.tipo, "tipo_texto": mk.TIPOS_ESCALADO[esc.tipo], "motivo": esc.motivo, "por": esc_por.nombre if esc_por else "",
                     "fecha": _iso(esc.creado)} if esc else None,
        "destacado": {"nota": destacado.nota} if destacado else None, "seguido": seguido is not None,
        "puede_seguir": s.rol in mk.ROLES_SEGUIMIENTO,
        "contacto": None if contacto is None or contacto.bloqueado_en else {"nombre": contacto.nombre, "email": contacto.email, "telefono": contacto.telefono},
        "mensajes": [{"tipo": m.tipo, "autor": m.autor_nombre, "texto": m.cuerpo, "fecha": _iso(m.creado), "de_cliente": bool(m.autor_contacto_id),
                      "directivo": m.autor_contacto_id in directivos,
                      "de_coordinacion": m.tipo == "interno" and m.autor_usuario_id in coordinacion} for m in mensajes],
        "mi_tiempo": sum(r.minutos for r in regs)}


@router.post("/tickets/{numero}/mensajes")
async def mensaje(numero: int, request: Request, idempotency_key: str | None = Header(None), s: Sesion = Depends(sesion_api)):
    _solo_staff(s)
    if (r := idempotente(s, idempotency_key)) is not None:
        return r
    t = _ticket(s, numero)
    datos = await request.json()
    texto = str(datos.get("texto", "")).strip()[:20000]
    if not texto:
        raise HTTPException(400, "Escribe el mensaje")
    estado = str(datos.get("estado_despues", ""))
    motivo = str(datos.get("motivo", ""))
    if estado in tsvc.ESPERAS and not motivo.strip():
        raise HTTPException(400, f"Indica el motivo para «{tsvc.NOMBRES_ESTADO[estado]}»")
    tsvc.responder(s.db, s.tenant, t, texto, usuario=s.usuario, interno=bool(datos.get("interno")) or t.contacto_id is None, origen="api")
    if estado in ("pendiente", "tercero"):
        tsvc.cambiar_estado(s.db, s.tenant, t, estado, s.usuario, motivo=motivo)
    elif estado == "resuelto":
        _resolver(s, t, datos)
    return guardar_op(s, idempotency_key, {"ok": True})


def _resolver(s: Sesion, t: Ticket, datos: dict) -> None:
    """Desde el móvil: encuesta de valoración (por defecto), resumen («cierre_modo»: resumen, «cierre_texto») o sin
    notificar («cierre_modo»: sin_aviso)."""
    try:
        tsvc.resolver(s.db, s.tenant, t, s.usuario, str(datos.get("cierre_modo", "encuesta")), str(datos.get("cierre_texto", "")),
                      detalle=bool(datos.get("cierre_detalle", True)), desde="movil")
    except tsvc.ErrorEstado as e:
        raise HTTPException(400, str(e)) from e


@router.post("/tickets/{numero}/estado")
async def estado(numero: int, request: Request, idempotency_key: str | None = Header(None), s: Sesion = Depends(sesion_api)):
    _solo_staff(s)
    if (r := idempotente(s, idempotency_key)) is not None:
        return r
    t = _ticket(s, numero)
    datos = await request.json()
    nuevo = str(datos.get("estado", ""))
    if nuevo not in tsvc.NOMBRES_ESTADO:
        raise HTTPException(400, "Estado no válido")
    try:
        if nuevo == "resuelto" and t.estado != "resuelto":
            _resolver(s, t, datos)
        else:
            tsvc.cambiar_estado(s.db, s.tenant, t, nuevo, s.usuario, motivo=str(datos.get("motivo", "")))
    except tsvc.ErrorEstado as e:
        raise HTTPException(400, str(e)) from e
    auditar(s, "ticket_modificado", "ticket", t.numero, estado=nuevo, desde="movil")
    return guardar_op(s, idempotency_key, {"ok": True, "estado": t.estado})


# ---- Cronómetro y tiempo -------------------------------------------------------------------------------------------

@router.post("/cronometro/iniciar")
async def crono_iniciar(request: Request, idempotency_key: str | None = Header(None), s: Sesion = Depends(sesion_api)):
    _solo_staff(s)
    if (r := idempotente(s, idempotency_key)) is not None:
        return r
    datos = await request.json()
    t = _ticket(s, int(datos.get("ticket", 0)))
    momento = _momento(datos.get("momento"))
    ya = tiempo.cronometro_en(s.db, s.tid, s.uid, t.id)
    seguia = ya is not None and ya.estado == "en_marcha"
    if datos.get("varios"):
        # Aplicación 0.3.0 o posterior: hasta dos en marcha, como en la web.
        try:
            c = tiempo.iniciar(s.db, s.tenant, s.usuario, t)
        except tiempo.ErrorCronometro as e:
            s.db.rollback()
            raise HTTPException(409, str(e)) from None
    else:
        # Aplicaciones anteriores trabajan con un cronómetro: empezar otro detiene los que estaban en marcha.
        for otro in tiempo.en_marcha_de(s.db, s.tid, s.uid):
            if otro.ticket_id != t.id:
                tiempo.detener(s.db, s.tenant, otro, fin=max(momento, otro.inicio))
        c = tiempo.iniciar(s.db, s.tenant, s.usuario, t, liberar=True)
    c.inicio = momento if c.inicio > momento and not seguia else c.inicio
    return guardar_op(s, idempotency_key, {"ok": True, "ticket": t.numero, "inicio": _iso(c.inicio)})


@router.post("/cronometro/pausar")
async def crono_pausar(request: Request, idempotency_key: str | None = Header(None), s: Sesion = Depends(sesion_api)):
    return await _crono_pausar_reanudar("pausar", request, idempotency_key, s)


@router.post("/cronometro/reanudar")
async def crono_reanudar(request: Request, idempotency_key: str | None = Header(None), s: Sesion = Depends(sesion_api)):
    return await _crono_pausar_reanudar("reanudar", request, idempotency_key, s)


async def _crono_pausar_reanudar(accion: str, request: Request, idempotency_key: str | None, s: Sesion):
    """Pausar o reanudar el cronómetro de un ticket (aplicación 0.3.0 o posterior)."""
    _solo_staff(s)
    if (r := idempotente(s, idempotency_key)) is not None:
        return r
    datos = await request.json()
    t = _ticket(s, int(datos.get("ticket", 0)))
    c = tiempo.cronometro_en(s.db, s.tid, s.uid, t.id)
    if c is None:
        return guardar_op(s, idempotency_key, {"ok": True, "estado": "sin_cronometro"})
    momento = _momento(datos.get("momento"))
    try:
        if accion == "pausar":
            r = tiempo.pausar(s.db, s.tenant, c, fin=max(momento, c.inicio) if c.estado == "en_marcha" else None)
            resp = {"ok": True, "estado": "pausado", "minutos": r.minutos if r else 0}
        else:
            tiempo.reanudar(s.db, s.tenant, c)
            c.inicio = max(momento, ahora() - timedelta(hours=24))
            resp = {"ok": True, "estado": "en_marcha", "inicio": _iso(c.inicio)}
    except tiempo.ErrorCronometro as e:
        s.db.rollback()
        raise HTTPException(409, str(e)) from None
    return guardar_op(s, idempotency_key, resp)


# ---- Control horario -----------------------------------------------------------------------------------------------

@router.get("/fichaje")
def fichaje(s: Sesion = Depends(sesion_api)):
    return _fichaje_json(s)


@router.post("/fichaje")
async def fichar(request: Request, idempotency_key: str | None = Header(None), s: Sesion = Depends(sesion_api)):
    """Fichar desde la aplicación. Sin cobertura, la operación se guarda en el móvil y llega después con su hora."""
    from app.servicios import fichajes
    if (r := idempotente(s, idempotency_key)) is not None:
        return r
    datos = await request.json()
    momento = _momento(datos.get("momento")) if datos.get("momento") else None
    try:
        f = fichajes.registrar(s.db, s.tenant, s.usuario, str(datos.get("accion", "")), origen="app", ip=s.ip,
                               motivo=str(datos.get("motivo", ""))[:300], momento=momento)
    except fichajes.ErrorFichaje as e:
        s.db.rollback()
        # Repetida desde el móvil (p. ej. ya fichó en la web): se responde con el estado actual, sin error en bucle.
        return guardar_op(s, idempotency_key, {"ok": False, "error": str(e), "fichaje": _fichaje_json(s)})
    s.db.flush()
    return guardar_op(s, idempotency_key, {"ok": True, "momento": _iso(f.momento), "fichaje": _fichaje_json(s)})


@router.post("/cronometro/parar")
async def crono_parar(request: Request, idempotency_key: str | None = Header(None), s: Sesion = Depends(sesion_api)):
    _solo_staff(s)
    if (r := idempotente(s, idempotency_key)) is not None:
        return r
    datos = await request.json() if (await request.body()) else {}
    c = None
    if str(datos.get("ticket", "")).isdigit():
        t = _ticket(s, int(datos["ticket"]))
        c = tiempo.cronometro_en(s.db, s.tid, s.uid, t.id)
    c = c or tiempo.cronometro_de(s.db, s.tid, s.uid)
    fin = _momento(datos.get("momento")) if c else ahora()
    reg = tiempo.detener(s.db, s.tenant, c, fin=max(fin, c.inicio), nota=str(datos.get("nota", ""))[:500]) if c else None
    return guardar_op(s, idempotency_key, {"ok": True, "minutos": reg.minutos if reg else 0})


# ---- Escalado, destacados y seguimiento (como en la web: servicios/marcas.py) -----------------------------------------

@router.get("/escalado/tipos")
def tipos_escalado(s: Sesion = Depends(sesion_api)):
    from app.servicios import marcas as mk
    return {"tipos": [{"clave": k, "texto": v} for k, v in mk.TIPOS_ESCALADO.items()]}


@router.post("/tickets/{numero}/escalar")
async def escalar(numero: int, request: Request, idempotency_key: str | None = Header(None), s: Sesion = Depends(sesion_api)):
    from app.servicios import marcas as mk
    _solo_staff(s)
    if (r := idempotente(s, idempotency_key)) is not None:
        return r
    t = _ticket(s, numero)
    datos = await request.json()
    try:
        e = mk.escalar(s.db, s.tenant, t, s.usuario, str(datos.get("tipo", "")), str(datos.get("motivo", "")))
    except mk.ErrorMarca as err:
        raise HTTPException(400, str(err)) from None
    auditar(s, "ticket_escalado", "ticket", t.numero, tipo=e.tipo, desde="movil")
    return guardar_op(s, idempotency_key, {"ok": True})


@router.post("/tickets/{numero}/marca/{tipo}")
async def marcar(numero: int, tipo: str, request: Request, idempotency_key: str | None = Header(None), s: Sesion = Depends(sesion_api)):
    """Destacar (con «nota») o seguir; con «quitar»: true se quita la marca."""
    from app.servicios import marcas as mk
    _solo_staff(s)
    if (r := idempotente(s, idempotency_key)) is not None:
        return r
    t = _ticket(s, numero)
    datos = await request.json()
    if datos.get("quitar"):
        m = mk.marca(s.db, s.uid, t, tipo)
        if m is not None:
            if tipo == "seguimiento":
                s.db.execute(TicketNovedad.__table__.delete().where(TicketNovedad.usuario_id == s.uid, TicketNovedad.ticket_id == t.id))
            s.db.delete(m)
    else:
        try:
            mk.marcar(s.db, s.usuario, t, tipo, str(datos.get("nota", "")))
        except mk.ErrorMarca as err:
            raise HTTPException(403, str(err)) from None
    return guardar_op(s, idempotency_key, {"ok": True})


@router.get("/marcas")
def marcas(s: Sesion = Depends(sesion_api)):
    """Destacados y seguimiento de la persona (con los archivados marcados) y las últimas novedades de seguimiento."""
    _solo_staff(s)
    filas = s.db.execute(select(TicketMarca, Ticket).join(Ticket, Ticket.id == TicketMarca.ticket_id).where(
        TicketMarca.tenant_id == s.tid, TicketMarca.usuario_id == s.uid).order_by(TicketMarca.archivado, TicketMarca.creado.desc())).all()
    empresas = {e.id: e for e in s.db.execute(select(Empresa).where(Empresa.id.in_({t.empresa_id for _, t in filas if t.empresa_id}))).scalars()} if filas else {}
    sin_leer = dict(s.db.execute(select(TicketNovedad.ticket_id, func.count()).where(
        TicketNovedad.usuario_id == s.uid, TicketNovedad.leida.is_(False)).group_by(TicketNovedad.ticket_id)).all())
    novedades = s.db.execute(select(TicketNovedad, Ticket).join(Ticket, Ticket.id == TicketNovedad.ticket_id).where(
        TicketNovedad.usuario_id == s.uid).order_by(TicketNovedad.creado.desc()).limit(50)).all()

    def fila(m, t):
        return _t_json(s, t, empresas) | {"nota": m.nota, "archivado": m.archivado, "sin_leer": sin_leer.get(t.id, 0)}
    return {"destacados": [fila(m, t) for m, t in filas if m.tipo == "destacado"],
            "seguimiento": [fila(m, t) for m, t in filas if m.tipo == "seguimiento"],
            "novedades": [{"ticket": t.numero, "ticket_codigo": t.codigo, "asunto": t.asunto, "texto": n.texto, "fecha": _iso(n.creado), "leida": n.leida} for n, t in novedades]}


@router.post("/marcas/leidas")
def marcas_leidas(s: Sesion = Depends(sesion_api)):
    _solo_staff(s)
    s.db.execute(TicketNovedad.__table__.update().where(TicketNovedad.usuario_id == s.uid, TicketNovedad.leida.is_(False)).values(leida=True))
    s.db.commit()
    return {"ok": True}


@router.post("/tickets/{numero}/tiempo")
async def tiempo_manual(numero: int, request: Request, idempotency_key: str | None = Header(None), s: Sesion = Depends(sesion_api)):
    _solo_staff(s)
    if (r := idempotente(s, idempotency_key)) is not None:
        return r
    t = _ticket(s, numero)
    datos = await request.json()
    try:
        minutos = int(datos.get("minutos", 0))
    except (TypeError, ValueError):
        minutos = 0
    if minutos <= 0:
        raise HTTPException(400, "Indica los minutos")
    tiempo.manual(s.db, s.tenant, s.usuario, t, _momento(datos.get("inicio")), minutos, str(datos.get("nota", "")))
    return guardar_op(s, idempotency_key, {"ok": True})


# ---- Agenda ----------------------------------------------------------------------------------------------------------

@router.get("/agenda")
def agenda(dias: int = 14, s: Sesion = Depends(sesion_api)):
    desde = ahora() - timedelta(days=1)
    hasta = ahora() + timedelta(days=max(1, min(dias, 60)))
    citas = s.db.execute(select(Cita).where(Cita.tenant_id == s.tid, Cita.usuario_id == s.uid, Cita.inicio >= desde, Cita.inicio < hasta)
                         .order_by(Cita.inicio)).scalars().all()
    numeros = {a.id: a.numero for a in s.db.execute(select(Asistencia).where(Asistencia.id.in_({c.asistencia_id for c in citas if c.asistencia_id}))).scalars()}
    tickets_n = {t.id: t.numero for t in s.db.execute(select(Ticket).where(Ticket.id.in_({c.ticket_id for c in citas if c.ticket_id}))).scalars()}
    return {"citas": [{"titulo": c.titulo, "inicio": _iso(c.inicio), "fin": _iso(c.fin), "lugar": c.lugar, "notas": c.notas,
                       "asistencia": numeros.get(c.asistencia_id), "ticket": tickets_n.get(c.ticket_id) if s.staff else None} for c in citas]}


# ---- Asistencias -----------------------------------------------------------------------------------------------------

def _asistencia(s: Sesion, numero: int) -> Asistencia:
    a = s.db.execute(select(Asistencia).where(filtro_asistencias(s), Asistencia.numero == numero)).scalar_one_or_none()
    if a is None:
        raise HTTPException(404, "Asistencia no encontrada")
    return a


def _es_ejecutor(s: Sesion, a: Asistencia) -> bool:
    return a.ejecutor_id == s.uid or (s.rol == "externo_responsable" and a.externa_id == s.usuario.externa_id)


def _a_json(s: Sesion, a: Asistencia, completo: bool = False) -> dict:
    t = s.db.get(Ticket, a.ticket_id)
    e = s.db.get(Empresa, t.empresa_id) if t and t.empresa_id else None
    datos = {"numero": a.numero, "estado": a.estado, "estado_texto": asvc.NOMBRES_ESTADO.get(a.estado, a.estado), "asunto": t.asunto if t else "",
             "cliente": e.nombre if e else None, "modalidad": a.modalidad, "fecha": _iso(a.fecha_prevista), "direccion": a.direccion,
             "es_mia": _es_ejecutor(s, a)}
    if completo:
        primero = s.db.execute(select(Mensaje).where(Mensaje.ticket_id == a.ticket_id, Mensaje.tipo == "publico").order_by(Mensaje.creado)).scalars().first()
        ext = s.db.get(EmpresaExterna, a.externa_id) if a.externa_id else None
        datos |= {"persona": a.persona_contacto, "telefono": a.telefono_contacto, "instrucciones": a.instrucciones,
                  "problema": primero.cuerpo if primero else "", "subcontrata": ext.nombre if ext else None,
                  "duracion_prevista": a.duracion_prevista_min, "llegada": _iso(a.llegada_en), "salida": _iso(a.salida_en),
                  "trabajo": a.trabajo_realizado, "materiales": a.materiales, "minutos": a.minutos, "km": a.km, "firmante": a.firmante_nombre,
                  "motivo_devolucion": a.motivo_devolucion, "motivo_rechazo": a.motivo_rechazo, "equipos_parte": a.equipos_parte}
        from app.rutas.api_it import it_de_asistencia
        datos |= it_de_asistencia(s, a)
    return datos


@router.get("/asistencias")
def asistencias(s: Sesion = Depends(sesion_api)):
    lista = s.db.execute(select(Asistencia).where(filtro_asistencias(s), Asistencia.estado.in_(
        ("propuesta", "aceptada", "en_curso", "devuelta", "terminada"))).order_by(Asistencia.fecha_prevista.asc().nulls_last()).limit(200)).scalars().all()
    esperas = it.esperas(s.db, lista)
    return {"asistencias": [_a_json(s, a) | {"espera": esperas.get(a.id, "")} for a in lista]}


@router.get("/asistencias/{numero}")
def asistencia(numero: int, s: Sesion = Depends(sesion_api)):
    return _a_json(s, _asistencia(s, numero), completo=True)


@router.post("/asistencias/{numero}/{accion}")
async def accion_asistencia(numero: int, accion: str, request: Request, idempotency_key: str | None = Header(None),
                            s: Sesion = Depends(sesion_api)):
    if (r := idempotente(s, idempotency_key)) is not None:
        return r
    a = _asistencia(s, numero)
    t = s.db.get(Ticket, a.ticket_id)
    if not _es_ejecutor(s, a):
        raise HTTPException(403, "No es una asistencia tuya")
    if accion == "parte":
        return await _parte(request, s, a, t, idempotency_key)
    datos = await request.json() if (await request.body()) else {}
    if accion == "aceptar" and a.estado == "propuesta":
        a.estado, a.aceptada_en = "aceptada", ahora()
        if a.ejecutor_id is None and s.rol == "externo_tecnico":
            a.ejecutor_id = s.uid
        tsvc.mensaje_sistema(s.db, t, f"Asistencia {a.numero} aceptada ({s.usuario.nombre}, móvil)")
    elif accion == "rechazar" and a.estado in ("propuesta", "aceptada"):
        motivo = str(datos.get("motivo", "")).strip()[:500]
        if not motivo:
            raise HTTPException(400, "Indica el motivo")
        a.estado, a.motivo_rechazo = "rechazada", motivo
        tsvc.mensaje_sistema(s.db, t, f"Asistencia {a.numero} rechazada: {motivo}")
        from app.servicios import avisos
        avisos.notificar_varios(s.db, s.tenant, avisos.coordinadores(s.db, s.tid, t.sede_id), f"Asistencia {a.numero} rechazada", motivo,
                                f"/asistencias/{a.numero}", urgente=True)
    elif accion == "llegada" and a.estado == "aceptada":
        if (falta := it.bloqueo_inicio(s.db, a)) is not None:
            raise HTTPException(409, falta)
        a.estado, a.llegada_en = "en_curso", _momento(datos.get("momento"))
        if a.ejecutor_id is None:
            a.ejecutor_id = s.uid
        tsvc.mensaje_sistema(s.db, t, f"Asistencia {a.numero}: inicio ({s.usuario.nombre}, móvil)")
    else:
        raise HTTPException(409, "Esa acción no se puede hacer ahora")
    asvc.sincronizar_cita(s.db, a, t)
    auditar(s, f"asistencia_{accion}", "asistencia", a.numero, desde="movil")
    return guardar_op(s, idempotency_key, _a_json(s, a, completo=True))


async def _parte(request: Request, s: Sesion, a: Asistencia, t: Ticket, clave: str | None):
    if a.estado not in ("en_curso", "devuelta"):
        raise HTTPException(409, "Registra primero el inicio")
    f = await request.form()
    a.trabajo_realizado = str(f.get("trabajo", "")).strip()[:8000]
    if not a.trabajo_realizado:
        raise HTTPException(400, "Describe el trabajo realizado")
    a.materiales = str(f.get("materiales", "")).strip()[:4000]
    a.desplazamiento = str(f.get("desplazamiento", "1")) == "1"
    a.km = asvc.leer_km(f.get("km")) if a.modalidad == "presencial" else 0
    a.salida_en = _momento(str(f.get("salida", "") or "")) if a.salida_en is None or a.estado == "devuelta" else a.salida_en
    if a.llegada_en and a.salida_en < a.llegada_en:
        a.salida_en = a.llegada_en
    try:
        a.minutos = max(1, min(1440, int(str(f.get("minutos", "")) or asvc.minutos_entre(a) or 1)))
    except ValueError:
        a.minutos = asvc.minutos_entre(a) or 1
    from app.servicios import adjuntos as adj
    for foto in f.getlist("fotos")[:10]:
        if getattr(foto, "filename", ""):
            try:
                adj.guardar(s.db, s.tenant, foto.filename, await foto.read(), subido_por_id=s.uid, asistencia_id=a.id, ticket_id=a.ticket_id, interno=True)
            except adj.AdjuntoNoValido:
                pass
    a.parte_por_id = s.uid  # recuadro «Técnico» del PDF
    if str(f.get("sin_firma", "")) == "1":
        motivo = str(f.get("motivo_sin_firma", "")).strip()[:300]
        if not motivo:
            raise HTTPException(400, "Indica por qué no hay firma")
        a.estado, a.firmante_nombre, a.firmado_en = "terminada", f"Sin firma: {motivo}", ahora()
        asvc.preparar_parte(s.db, a)
        a.huella = asvc.huella_parte(a, t, "")
    else:
        firmante = str(f.get("firmante", "")).strip()
        firma = f.get("firma")
        datos_firma = await firma.read() if getattr(firma, "filename", None) is not None else b""
        if not datos_firma and str(f.get("firma_base64", "")):
            try:
                datos_firma = base64.b64decode(str(f.get("firma_base64")), validate=True)
            except ValueError:
                datos_firma = b""
        if not firmante or not datos_firma:
            raise HTTPException(400, "Falta la firma o el nombre de quien firma")
        try:
            png = asvc.leer_firma("data:image/png;base64," + base64.b64encode(datos_firma).decode())
        except Exception:  # noqa: BLE001
            raise HTTPException(400, "La firma no es válida")
        asvc.firmar(s.db, s.tenant, a, t, png, firmante)
    it.al_firmar(s.db, a, s.usuario)
    tsvc.mensaje_sistema(s.db, t, f"Parte de la asistencia {a.numero} enviado ({s.usuario.nombre}, móvil)")
    from app.servicios import avisos
    avisos.notificar_varios(s.db, s.tenant, avisos.coordinadores(s.db, s.tid, t.sede_id), f"Parte de la asistencia {a.numero} por validar", t.asunto, f"/asistencias/{a.numero}")
    asvc.sincronizar_cita(s.db, a, t)
    auditar(s, "asistencia_parte", "asistencia", a.numero, huella=a.huella, desde="movil")
    return guardar_op(s, clave, _a_json(s, a, completo=True))


# ---- Avisos -------------------------------------------------------------------------------------------------------

@router.get("/avisos")
def avisos_lista(s: Sesion = Depends(sesion_api)):
    lista = s.db.execute(select(Notificacion).where(Notificacion.tenant_id == s.tid, Notificacion.usuario_id == s.uid)
                         .order_by(Notificacion.creado.desc()).limit(50)).scalars().all()
    # «notificar»: el móvil solo saca la notificación cuando ya ha empezado la jornada de la persona (desconexión
    # digital, art. 88 LOPDGDD); antes, el aviso se ve dentro de la app pero no suena.
    ahora_ = ahora()
    return {"avisos": [{"id": str(n.id), "titulo": n.titulo, "texto": n.texto, "enlace": n.enlace, "urgente": n.urgente, "leido": n.leida,
                        "fecha": _iso(n.creado), "notificar": n.enviar_desde <= ahora_} for n in lista]}


@router.post("/avisos/leidos")
def avisos_leidos(s: Sesion = Depends(sesion_api)):
    s.db.execute(update(Notificacion).where(Notificacion.tenant_id == s.tid, Notificacion.usuario_id == s.uid).values(leida=True))
    s.db.commit()
    return {"ok": True}

