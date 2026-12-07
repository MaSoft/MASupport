"""Inicio de sesión, doble factor, salir, invitaciones, recuperar contraseña y Microsoft (Entra ID)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.bd import get_db
from app.config import ajustes
from app.contexto import Sesion, ip_de, sesion_opcional, sesion_sin_2fa, tenant_actual
from app.limites import limitador
from app.modelos import CodigoRecuperacion, ConfigSso, Tenant, TokenAcceso, Usuario
from app.permisos import es_cliente, es_staff
from app.ajustes_empresa import ajuste
from app.seguridad.cifrado import descifrar
from app.seguridad.claves import (
    comprobar_contrasena, comprobar_totp, coste_senuelo, hash_contrasena, huella, normalizar_codigo, problema_contrasena,
    token_seguro,
)
from app.seguridad.sesiones import (
    COOKIE_CONFIANZA, COOKIE_PRE2FA, COOKIE_SESION, crear_token, emitido_antes_de, leer_token, nombre_cookie, poner_cookie,
    quitar_cookie, verificar_csrf,
)
from app.servicios import correo_saliente
from app.servicios.auditoria import auditar_sin_sesion
from app.servicios.dominios import para_rol, redireccion_por_dominio, tipo_actual
from app.servicios.tickets import url_base
from app.web import avisar, plantillas, redirigir

router = APIRouter(dependencies=[Depends(verificar_csrf)])

MAX_FALLOS = 5
BLOQUEO = timedelta(minutes=15)
PRE2FA_MIN = 5


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def _destino(u: Usuario, siguiente: str = "") -> str:
    if siguiente.startswith("/") and not siguiente.startswith("//") and "\\" not in siguiente:
        return siguiente
    return "/portal" if es_cliente(u.rol) else "/inicio"


def _huella_2fa(u: Usuario) -> str:
    """Cambia si se cambia el doble factor o la contraseña: un dispositivo de confianza anterior deja de valer."""
    import hashlib
    return hashlib.sha256(f"{u.totp_secreto or ''}|{u.password_hash or ''}".encode()).hexdigest()[:24]


def dispositivo_de_confianza(request: Request, tenant: Tenant, u: Usuario) -> bool:
    if int(ajuste(tenant, "confiar_dispositivo_dias") or 0) <= 0:
        return False
    datos = leer_token(request.cookies.get(nombre_cookie(COOKIE_CONFIANZA)), "confianza")
    return bool(datos and datos.get("sub") == str(u.id) and datos.get("tid") == str(tenant.id)
                and datos.get("h") == _huella_2fa(u) and not emitido_antes_de(datos, u.sesiones_validas_desde))


def _otro_dominio(db: Session, request: Request, tenant: Tenant, u: Usuario) -> Response | None:
    """El personal que entra por el dominio de usuarios va al de soporte (y el cliente, al de usuarios si lo hay): sin
    sesión aquí. Se comprueba tras la contraseña (o Microsoft), igual que el doble factor, así que no revela nada más."""
    destino = redireccion_por_dominio(request, db, tenant, u.rol)
    if destino is None:
        return None
    auditar_sin_sesion(db, tenant.id, "acceso_otro_dominio", ip_de(request), u, hacia=destino.split("/login")[0])
    db.commit()
    resp = RedirectResponse(destino, status_code=303)
    quitar_cookie(resp, COOKIE_PRE2FA)
    return resp


def _pedir_2fa(db: Session, request: Request, tenant: Tenant, u: Usuario, destino: str) -> Response:
    otro = _otro_dominio(db, request, tenant, u)
    if otro is not None:
        return otro
    if dispositivo_de_confianza(request, tenant, u):
        auditar_sin_sesion(db, tenant.id, "doble_factor_dispositivo_de_confianza", ip_de(request), u)
        return emitir_sesion(db, request, u, destino)
    db.commit()
    resp = RedirectResponse("/login/doble-factor", status_code=303)
    poner_cookie(resp, COOKIE_PRE2FA, crear_token("pre2fa", u.id, tenant.id, PRE2FA_MIN, destino=destino), PRE2FA_MIN)
    return resp


def emitir_sesion(db: Session, request: Request, u: Usuario, destino: str) -> Response:
    otro = _otro_dominio(db, request, tenant_de(request, u), u)
    if otro is not None:
        return otro
    u.ultimo_acceso = ahora()
    u.intentos_fallidos = 0
    u.bloqueado_hasta = None
    auditar_sin_sesion(db, u.tenant_id, "acceso", ip_de(request), u)
    db.commit()
    minutos = ajustes().jwt_expire_minutes
    resp = RedirectResponse(destino, status_code=303)
    # «act»: última actividad, para el cierre por inactividad (contexto._leer_sesion; se renueva en main.py).
    poner_cookie(resp, COOKIE_SESION, crear_token("usuario", u.id, u.tenant_id, minutos, act=int(ahora().timestamp())), minutos)
    quitar_cookie(resp, COOKIE_PRE2FA)
    return resp


def tenant_de(request: Request, u: Usuario) -> Tenant:
    """La empresa del dominio de la petición (siempre la de la persona: lo comprueba quien llama)."""
    t = getattr(request.state, "tenant", None)
    if t is None or t.id != u.tenant_id:
        raise RuntimeError("Se intenta abrir una sesión fuera de la empresa del dominio")
    return t


def _config_sso(db: Session, tenant: Tenant) -> ConfigSso | None:
    c = db.execute(select(ConfigSso).where(ConfigSso.tenant_id == tenant.id)).scalar_one_or_none()
    return c if c is not None and c.activo else None


def aviso_dominio(desde: str, host: str) -> str:
    """Por qué se ha llevado a la persona a este dominio (redireccion_por_dominio): texto del usuario, 19/10/2026."""
    if desde in ("soporte", "usuarios"):
        return f"Has usado una dirección errónea de acceso. Por favor, debes utilizar esta: {host}"
    return ""


def _pagina_login(request: Request, db: Session, tenant: Tenant, error: str | None = None, email: str = "", estado: int = 200):
    host = request.headers.get("host", "").split(":")[0]
    return plantillas.respuesta(request, "acceso/login.html", {
        "error": error, "email": email, "sso": _config_sso(db, tenant) is not None,
        "aviso_dominio": aviso_dominio(request.query_params.get("desde", ""), host), "host": host,
        "siguiente": request.query_params.get("siguiente", ""), "por_inactividad": request.query_params.get("inactividad") == "1",
        "registro": bool((tenant.ajustes or {}).get("registro_portal"))}, estado)


@router.get("/", include_in_schema=False)
def raiz(s: Sesion | None = Depends(sesion_opcional)):
    if s is None:
        return RedirectResponse("/login", status_code=303)
    return RedirectResponse(_destino(s.usuario), status_code=303)


@router.get("/login", response_class=HTMLResponse)
def form_login(request: Request, db: Session = Depends(get_db), tenant: Tenant = Depends(tenant_actual),
               s: Sesion | None = Depends(sesion_opcional)):
    if s is not None:
        # Ya tenía sesión en este dominio: el aviso de «esta es tu dirección» va a la página siguiente (si no, se perdía).
        resp = RedirectResponse(_destino(s.usuario), status_code=303)
        texto = aviso_dominio(request.query_params.get("desde", ""), request.headers.get("host", "").split(":")[0])
        return avisar(resp, "aviso", texto) if texto else resp
    return _pagina_login(request, db, tenant)


@router.post("/login")
@limitador.limit("10/minute")
def entrar(request: Request, email: str = Form(""), clave: str = Form(""), siguiente: str = Form(""),
           db: Session = Depends(get_db), tenant: Tenant = Depends(tenant_actual)):
    email = email.strip().lower()[:254]
    u = db.execute(select(Usuario).where(Usuario.tenant_id == tenant.id, Usuario.email == email)).scalar_one_or_none()
    error = "Correo o contraseña incorrectos"
    if u is None or not u.activo or not u.password_hash:
        coste_senuelo(clave)
        return _pagina_login(request, db, tenant, error, email, 401)
    if u.bloqueado_hasta and u.bloqueado_hasta > ahora():
        coste_senuelo(clave)
        return _pagina_login(request, db, tenant, "Demasiados intentos. Vuelve a intentarlo dentro de unos minutos "
                             "o recupera la contraseña.", email, 429)
    if not comprobar_contrasena(clave, u.password_hash):
        u.intentos_fallidos += 1
        if u.intentos_fallidos >= MAX_FALLOS:
            u.bloqueado_hasta = ahora() + BLOQUEO
            u.intentos_fallidos = 0
            auditar_sin_sesion(db, tenant.id, "bloqueo_por_intentos", ip_de(request), u)
        db.commit()
        return _pagina_login(request, db, tenant, error, email, 401)
    destino = _destino(u, siguiente)
    if u.totp_activo:
        return _pedir_2fa(db, request, tenant, u, destino)
    return emitir_sesion(db, request, u, destino)


def _usuario_pre2fa(request: Request, db: Session, tenant: Tenant) -> tuple[Usuario | None, str]:
    datos = leer_token(request.cookies.get(nombre_cookie(COOKIE_PRE2FA)), "pre2fa")
    if not datos or datos.get("tid") != str(tenant.id):
        return None, "/inicio"
    u = db.get(Usuario, uuid.UUID(datos["sub"]))
    if u is None or not u.activo or u.tenant_id != tenant.id:
        return None, "/inicio"
    return u, datos.get("destino", "/inicio")


@router.get("/login/doble-factor", response_class=HTMLResponse)
def form_2fa(request: Request, db: Session = Depends(get_db), tenant: Tenant = Depends(tenant_actual)):
    u, _ = _usuario_pre2fa(request, db, tenant)
    if u is None:
        return RedirectResponse("/login", status_code=303)
    return plantillas.respuesta(request, "acceso/doble_factor.html", {"error": None, "dias": int(ajuste(tenant, "confiar_dispositivo_dias") or 0)})


@router.post("/login/doble-factor")
@limitador.limit("10/minute")
def comprobar_2fa(request: Request, codigo: str = Form(""), confiar: str = Form(""), db: Session = Depends(get_db),
                  tenant: Tenant = Depends(tenant_actual)):
    u, destino = _usuario_pre2fa(request, db, tenant)
    if u is None:
        return RedirectResponse("/login", status_code=303)
    if u.bloqueado_hasta and u.bloqueado_hasta > ahora():
        return plantillas.respuesta(request, "acceso/doble_factor.html", {"error": "Demasiados intentos. Espera unos minutos.", "dias": 0}, 429)
    ok = comprobar_totp(descifrar(u.totp_secreto, "totp"), codigo)
    if not ok:
        normal = normalizar_codigo(codigo)
        rec = db.execute(select(CodigoRecuperacion).where(
            CodigoRecuperacion.tenant_id == tenant.id, CodigoRecuperacion.usuario_id == u.id,
            CodigoRecuperacion.hash == huella(normal), CodigoRecuperacion.usado.is_(False))).scalar_one_or_none()
        if rec is not None:
            rec.usado = True
            ok = True
            auditar_sin_sesion(db, tenant.id, "codigo_recuperacion_usado", ip_de(request), u)
    if not ok:
        u.intentos_fallidos += 1
        if u.intentos_fallidos >= MAX_FALLOS:
            u.bloqueado_hasta = ahora() + BLOQUEO
            u.intentos_fallidos = 0
            auditar_sin_sesion(db, tenant.id, "bloqueo_por_intentos_2fa", ip_de(request), u)
        db.commit()
        return plantillas.respuesta(request, "acceso/doble_factor.html", {"error": "Código incorrecto",
                                    "dias": int(ajuste(tenant, "confiar_dispositivo_dias") or 0)}, 401)
    resp = emitir_sesion(db, request, u, destino)
    dias = int(ajuste(tenant, "confiar_dispositivo_dias") or 0)
    if confiar == "1" and dias > 0:
        poner_cookie(resp, COOKIE_CONFIANZA, crear_token("confianza", u.id, tenant.id, dias * 24 * 60, h=_huella_2fa(u)), dias * 24 * 60)
        auditar_sin_sesion(db, tenant.id, "dispositivo_de_confianza", ip_de(request), u, dias=dias)
        db.commit()
    return resp


@router.post("/salir")
async def salir(request: Request):
    try:
        motivo = str((await request.form()).get("motivo", ""))
    except Exception:  # noqa: BLE001 - cuerpo que no es un formulario
        motivo = ""
    resp = RedirectResponse("/login?inactividad=1" if motivo == "inactividad" else "/login", status_code=303)
    quitar_cookie(resp, COOKIE_SESION)
    quitar_cookie(resp, COOKIE_PRE2FA)
    return resp


@router.get("/sesion/actividad", include_in_schema=False)
def actividad(s: Sesion = Depends(sesion_sin_2fa)):
    """La página avisa de que la persona sigue trabajando en ella (escribe, se desplaza…): main.py renueva la sesión."""
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


# ---- Invitación y recuperación --------------------------------------------------------------------------------

def _token_valido(db: Session, tenant: Tenant, token: str, tipo: str) -> TokenAcceso | None:
    t = db.execute(select(TokenAcceso).where(TokenAcceso.tenant_id == tenant.id, TokenAcceso.hash == huella(token),
                                             TokenAcceso.tipo == tipo)).scalar_one_or_none()
    if t is None or t.usado or t.caduca < ahora():
        return None
    return t


def crear_token_acceso(db: Session, tenant: Tenant, u: Usuario, tipo: str, horas: int) -> str:
    token = token_seguro(32)
    db.add(TokenAcceso(tenant_id=tenant.id, usuario_id=u.id, tipo=tipo, hash=huella(token), caduca=ahora() + timedelta(hours=horas)))
    return token


def enviar_invitacion(db: Session, tenant: Tenant, u: Usuario) -> None:
    token = crear_token_acceso(db, tenant, u, "invitacion", 72)
    enlace = f"{url_base(db, tenant, para_rol(u.rol))}/invitacion/{token}"
    correo_saliente.encolar(db, tenant.id, u.email, f"Acceso a {tenant.nombre}",
                            f"Hola {u.nombre}:\n\nSe le ha dado acceso a la plataforma de soporte de {tenant.nombre}.\n"
                            f"Para activarlo y elegir su contraseña, abra este enlace (caduca en 72 horas):\n{enlace}\n\n"
                            "Si no esperaba este correo, puede ignorarlo.")


def _form_clave(request: Request, titulo: str, error: str | None = None, estado: int = 200, u: Usuario | None = None):
    return plantillas.respuesta(request, "acceso/poner_clave.html", {"titulo": titulo, "error": error, "u": u}, estado)


@router.get("/invitacion/{token}", response_class=HTMLResponse)
def ver_invitacion(token: str, request: Request, db: Session = Depends(get_db), tenant: Tenant = Depends(tenant_actual)):
    t = _token_valido(db, tenant, token, "invitacion")
    if t is None:
        return plantillas.respuesta(request, "acceso/enlace_caducado.html", {}, 410)
    return _form_clave(request, "Activa tu acceso", u=db.get(Usuario, t.usuario_id))


@router.post("/invitacion/{token}")
@limitador.limit("10/minute")
def aceptar_invitacion(token: str, request: Request, clave: str = Form(""), clave2: str = Form(""),
                       acepto: str = Form(""), db: Session = Depends(get_db), tenant: Tenant = Depends(tenant_actual)):
    t = _token_valido(db, tenant, token, "invitacion")
    if t is None:
        return plantillas.respuesta(request, "acceso/enlace_caducado.html", {}, 410)
    u = db.get(Usuario, t.usuario_id)
    problema = problema_contrasena(clave, u.email, u.nombre) or ("Las contraseñas no coinciden" if clave != clave2 else None)
    if not problema and not acepto:
        problema = "Debes leer y aceptar la información de privacidad"
    if problema:
        return _form_clave(request, "Activa tu acceso", problema, 400, u)
    u.password_hash = hash_contrasena(clave)
    u.activo = True
    t.usado = True
    auditar_sin_sesion(db, tenant.id, "invitacion_aceptada", ip_de(request), u)
    return emitir_sesion(db, request, u, _destino(u))


@router.get("/recuperar", response_class=HTMLResponse)
def form_recuperar(request: Request, tenant: Tenant = Depends(tenant_actual)):
    return plantillas.respuesta(request, "acceso/recuperar.html", {"enviado": False})


@router.post("/recuperar")
@limitador.limit("5/minute")
def pedir_recuperar(request: Request, email: str = Form(""), db: Session = Depends(get_db), tenant: Tenant = Depends(tenant_actual)):
    email = email.strip().lower()[:254]
    u = db.execute(select(Usuario).where(Usuario.tenant_id == tenant.id, Usuario.email == email, Usuario.activo.is_(True))).scalar_one_or_none()
    if u is not None and u.password_hash:
        token = crear_token_acceso(db, tenant, u, "recuperar", 1)
        correo_saliente.encolar(db, tenant.id, u.email, f"Cambiar la contraseña · {tenant.nombre}",
                                f"Hola {u.nombre}:\n\nPara poner una contraseña nueva abra este enlace (caduca en 1 hora):\n"
                                f"{url_base(db, tenant, para_rol(u.rol))}/recuperar/{token}\n\nSi no lo ha pedido usted, ignore este correo: "
                                "su contraseña no cambia.")
        auditar_sin_sesion(db, tenant.id, "recuperacion_pedida", ip_de(request), u)
        db.commit()
    # Siempre la misma respuesta: no revela si el correo existe.
    return plantillas.respuesta(request, "acceso/recuperar.html", {"enviado": True})


@router.get("/recuperar/{token}", response_class=HTMLResponse)
def ver_recuperar(token: str, request: Request, db: Session = Depends(get_db), tenant: Tenant = Depends(tenant_actual)):
    t = _token_valido(db, tenant, token, "recuperar")
    if t is None:
        return plantillas.respuesta(request, "acceso/enlace_caducado.html", {}, 410)
    return _form_clave(request, "Nueva contraseña", u=db.get(Usuario, t.usuario_id))


@router.post("/recuperar/{token}")
@limitador.limit("10/minute")
def poner_recuperar(token: str, request: Request, clave: str = Form(""), clave2: str = Form(""),
                    db: Session = Depends(get_db), tenant: Tenant = Depends(tenant_actual)):
    t = _token_valido(db, tenant, token, "recuperar")
    if t is None:
        return plantillas.respuesta(request, "acceso/enlace_caducado.html", {}, 410)
    u = db.get(Usuario, t.usuario_id)
    problema = problema_contrasena(clave, u.email, u.nombre) or ("Las contraseñas no coinciden" if clave != clave2 else None)
    if problema:
        return _form_clave(request, "Nueva contraseña", problema, 400, u)
    u.password_hash = hash_contrasena(clave)
    u.sesiones_validas_desde = ahora()  # cierra las sesiones abiertas en otros sitios
    u.intentos_fallidos = 0
    u.bloqueado_hasta = None
    t.usado = True
    auditar_sin_sesion(db, tenant.id, "contrasena_cambiada_por_recuperacion", ip_de(request), u)
    db.commit()
    return redirigir("/login", aviso=("ok", "Contraseña cambiada. Ya puedes entrar."))


# ---- Microsoft (Entra ID) ---------------------------------------------------------------------------------------

def _firmador() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(ajustes().jwt_secret_key, salt="masupport-entra")


COOKIE_ENTRA = "mas_entra"


def _redirect_uri(request: Request, db: Session, tenant: Tenant) -> str:
    # El dominio de la petición ya está validado (tenant_actual): es uno de los dados de alta para esta empresa.
    return f"{ajustes().esquema_publico}://{request.headers.get('host', '')}/login/microsoft/vuelta"


def _iniciar_microsoft(request: Request, db: Session, tenant: Tenant, modo: str, usuario_id: str = ""):
    from app.servicios import entra
    cfg = _config_sso(db, tenant)
    if cfg is None:
        return redirigir("/login", aviso=("aviso", "El inicio de sesión con Microsoft no está activado"))
    estado, nonce = token_seguro(24), token_seguro(24)
    verificador, reto = entra.pkce()
    resp = RedirectResponse(entra.url_autorizar(cfg.client_id, _redirect_uri(request, db, tenant), estado, nonce, reto), status_code=303)
    valor = _firmador().dumps({"e": estado, "n": nonce, "v": verificador, "m": modo, "u": usuario_id, "t": str(tenant.id)})
    resp.set_cookie(nombre_cookie(COOKIE_ENTRA), valor, max_age=600, httponly=True, secure=ajustes().produccion, samesite="lax", path="/")
    return resp


@router.get("/login/microsoft")
@limitador.limit("20/minute")
def login_microsoft(request: Request, db: Session = Depends(get_db), tenant: Tenant = Depends(tenant_actual)):
    return _iniciar_microsoft(request, db, tenant, "entrar")


@router.get("/perfil/microsoft/vincular")
def vincular_microsoft(request: Request, s: Sesion = Depends(sesion_sin_2fa)):
    return _iniciar_microsoft(request, s.db, s.tenant, "vincular", str(s.uid))


@router.get("/login/microsoft/vuelta")
@limitador.limit("20/minute")
def vuelta_microsoft(request: Request, code: str = "", state: str = "", db: Session = Depends(get_db),
                     tenant: Tenant = Depends(tenant_actual)):
    from app.servicios import entra
    cfg = _config_sso(db, tenant)
    try:
        datos = _firmador().loads(request.cookies.get(nombre_cookie(COOKIE_ENTRA), ""), max_age=600)
    except (BadSignature, SignatureExpired):
        datos = None
    if cfg is None or not datos or datos.get("t") != str(tenant.id) or not code or state != datos.get("e"):
        return redirigir("/login", aviso=("peligro", "No se ha podido completar el inicio de sesión con Microsoft"))
    try:
        respuesta = entra.canjear_codigo(cfg.client_id, descifrar(cfg.secreto_cifrado, "entra") or "", code,
                                         _redirect_uri(request, db, tenant), datos["v"])
        token = entra.validar_id_token(respuesta.get("id_token", ""), cfg.client_id, datos["n"])
    except Exception:  # noqa: BLE001 - cualquier fallo de Microsoft = no se entra
        return redirigir("/login", aviso=("peligro", "Microsoft no ha validado el inicio de sesión"))
    tid, oid = str(token.get("tid", "")), str(token.get("oid", ""))
    upn = str(token.get("preferred_username") or "").strip().lower()
    if datos.get("m") == "vincular":
        u = db.get(Usuario, uuid.UUID(datos["u"])) if datos.get("u") else None
        if u is None or u.tenant_id != tenant.id:
            return redirigir("/login")
        u.ms_tid, u.ms_oid = tid, oid
        auditar_sin_sesion(db, tenant.id, "microsoft_vinculado", ip_de(request), u, cuenta=upn)
        db.commit()
        return redirigir("/perfil", aviso=("ok", f"Cuenta de Microsoft vinculada ({upn})"))
    u = db.execute(select(Usuario).where(Usuario.tenant_id == tenant.id, Usuario.ms_tid == tid, Usuario.ms_oid == oid)).scalar_one_or_none()
    if u is None and tid.lower() == cfg.entra_tenant_id.strip().lower() and upn:
        u = db.execute(select(Usuario).where(Usuario.tenant_id == tenant.id, Usuario.email == upn)).scalar_one_or_none()
        # El inquilino es el de la propia empresa: su UPN es fiable. Personal siempre; en IT interno también los empleados
        # (clientes del portal), que son de ese mismo inquilino. En multicliente un cliente tiene que vincularla antes.
        if u is not None and (es_staff(u.rol) or (u.rol == "cliente" and tenant.tipo == "it_interno")):
            u.ms_tid, u.ms_oid = tid, oid
        else:
            u = None
    if u is None or not u.activo:
        return redirigir("/login", aviso=("aviso", "Esta cuenta de Microsoft no está vinculada a ningún usuario. "
                                                  "Entra con tu contraseña y vincúlala desde tu perfil."))
    # Microsoft no sustituye al doble factor propio: si la persona lo tiene activo, se pide igualmente.
    if u.totp_activo:
        resp = _pedir_2fa(db, request, tenant, u, _destino(u))
    else:
        resp = emitir_sesion(db, request, u, _destino(u))
    resp.delete_cookie(nombre_cookie(COOKIE_ENTRA), path="/")
    return resp
