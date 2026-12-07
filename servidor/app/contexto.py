"""Empresa por dominio y persona de la sesión (dependencias de FastAPI).

El dominio de la petición decide la empresa de soporte (tabla ``dominios``). Toda la sesión de base de datos de la
petición queda fijada a esa empresa (RLS). La persona sale de la cookie de sesión y debe ser de esa misma empresa.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.bd import fijar_tenant, get_db
from app.config import ajustes
from app.modelos import Contacto, Dominio, Tenant, Usuario
from app.permisos import es_cliente, es_externo, es_staff, exige_2fa
from app.seguridad.sesiones import COOKIE_SESION, emitido_antes_de, leer_token, nombre_cookie, ultima_actividad

# Margen del servidor sobre el tiempo de inactividad: la página cierra la sesión a su hora y avisa al servidor de la
# actividad como mucho cada minuto (masupport.js); el servidor no la da por caducada hasta pasado este margen.
MARGEN_INACTIVIDAD = 120


class NecesitaLogin(Exception):
    """La ruta web necesita sesión: se redirige al inicio de sesión (ver main.py)."""

    def __init__(self, siguiente: str = "/"):
        self.siguiente = siguiente


class NecesitaDobleFactor(Exception):
    """Rol con doble factor obligatorio y aún sin activar: solo puede ir a activarlo."""


class DominioDesconocido(Exception):
    pass


def host_de(request: Request) -> str:
    return (request.headers.get("host") or "").split(":")[0].strip().lower().rstrip(".")


def tenant_actual(request: Request, db: Session = Depends(get_db)) -> Tenant:
    host = host_de(request)
    from app.servicios.dominios import por_host
    dominio = por_host(db, host)
    if dominio is None or (ajustes().produccion and not dominio.verificado):
        raise DominioDesconocido()
    tenant = db.get(Tenant, dominio.tenant_id)
    if tenant is None or not tenant.activo:
        raise DominioDesconocido()
    fijar_tenant(db, tenant.id)
    request.state.tenant = tenant
    request.state.tipo_dominio = dominio.tipo  # «soporte» o «usuarios» (servicios/dominios.py)
    if request.url.path.startswith("/login"):
        # El acceso puede mandar a la persona al otro dominio de su empresa (soporte <-> usuarios) tras enviar el
        # formulario: la CSP (form-action, main.py) tiene que admitirlo o el navegador corta la redirección sin avisar.
        request.state.hosts_empresa = db.execute(select(Dominio.host).where(
            Dominio.tenant_id == tenant.id, Dominio.verificado.is_(True), Dominio.host != host)).scalars().all()
    return tenant


@dataclass
class Sesion:
    usuario: Usuario
    tenant: Tenant
    db: Session
    ip: str | None
    contacto: Contacto | None = None
    extra: dict = field(default_factory=dict)

    @property
    def rol(self) -> str:
        return self.usuario.rol

    @property
    def uid(self) -> uuid.UUID:
        return self.usuario.id

    @property
    def tid(self) -> uuid.UUID:
        return self.tenant.id

    @property
    def staff(self) -> bool:
        return es_staff(self.rol)

    @property
    def externo(self) -> bool:
        return es_externo(self.rol)

    @property
    def cliente(self) -> bool:
        return es_cliente(self.rol)


def ip_de(request: Request) -> str | None:
    # La IP real la pone uvicorn con --proxy-headers solo para el proxy de confianza (Caddy): ver despliegue.
    return request.client.host if request.client else None


def _leer_sesion(request: Request, db: Session, tenant: Tenant) -> Sesion | None:
    datos = leer_token(request.cookies.get(nombre_cookie(COOKIE_SESION)), "usuario")
    if not datos or datos.get("tid") != str(tenant.id):
        return None
    try:
        usuario = db.get(Usuario, uuid.UUID(datos["sub"]))
    except (ValueError, KeyError):
        return None
    if usuario is None or not usuario.activo or usuario.tenant_id != tenant.id:
        return None
    if emitido_antes_de(datos, usuario.sesiones_validas_desde):
        return None
    from app.ajustes_empresa import inactividad
    limite, _aviso = inactividad(tenant, usuario.rol)
    # Las sesiones abiertas antes de la 0.21.0 no llevan «act»: siguen y la primera petición se la pone (main.py).
    if limite and "act" in datos and datetime.now(timezone.utc).timestamp() - ultima_actividad(datos) > limite + MARGEN_INACTIVIDAD:
        request.state.sesion_caducada = True  # main._a_login lo explica en la página de acceso
        return None
    contacto = db.get(Contacto, usuario.contacto_id) if usuario.contacto_id else None
    if es_cliente(usuario.rol) and (contacto is None or not contacto.activo or contacto.bloqueado_en):
        return None
    s = Sesion(usuario=usuario, tenant=tenant, db=db, ip=ip_de(request), contacto=contacto, extra={"web": True})  # web: el selector de sede de la cabecera filtra los listados (servicios/sedes.py)
    request.state.sesion = s
    request.state.sesion_token = datos  # main.cabeceras_seguridad renueva la actividad
    return s


def sesion_opcional(request: Request, db: Session = Depends(get_db), tenant: Tenant = Depends(tenant_actual)) -> Sesion | None:
    return _leer_sesion(request, db, tenant)


def sesion_sin_2fa(request: Request, db: Session = Depends(get_db), tenant: Tenant = Depends(tenant_actual)) -> Sesion:
    """Sesión válida aunque falte activar el doble factor obligatorio (pantallas para activarlo y salir)."""
    s = _leer_sesion(request, db, tenant)
    if s is None:
        raise NecesitaLogin(request.url.path)
    return s


def sesion(s: Sesion = Depends(sesion_sin_2fa)) -> Sesion:
    if exige_2fa(s.usuario) and not s.usuario.totp_activo:
        raise NecesitaDobleFactor()
    return s


def requiere(*roles: str):
    def _dep(s: Sesion = Depends(sesion)) -> Sesion:
        if s.rol not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "No tienes permiso para esto")
        return s

    return _dep


def excepto_administracion(s: Sesion = Depends(sesion)) -> Sesion:
    """Administración solo ve los pedidos: ni agenda ni asistencias."""
    if s.rol == "administracion":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No tienes permiso para esto")
    return s


def ahora() -> datetime:
    return datetime.now(timezone.utc)
