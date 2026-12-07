"""Sesiones web (JWT firmado en cookie httpOnly) y protección CSRF.

- Cada tipo de token lleva su «tipo» y se comprueba: uno de empresa no vale como superadministrador ni al revés, y uno
  «pendiente del doble factor» no vale como sesión completa.
- El token lleva la empresa (tid) y se compara con la del dominio: una cookie copiada a otro dominio no sirve.
- En producción las cookies usan el prefijo ``__Host-`` (Secure, Path=/, sin Domain): ningún subdominio puede
  colocarlas ni pisarlas.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import HTTPException, Request, Response, status

from app.config import ajustes
from app.seguridad.claves import iguales, token_seguro


def _nombre(base: str) -> str:
    return f"__Host-{base}" if ajustes().produccion else base


COOKIE_SESION = "mas_sesion"
COOKIE_PRE2FA = "mas_pre2fa"
COOKIE_PLATAFORMA = "mas_plataforma"
COOKIE_CSRF = "mas_csrf"
# «Confiar en este dispositivo»: evita pedir el código del doble factor en este navegador durante unos días.
COOKIE_CONFIANZA = "mas_confianza"


def nombre_cookie(base: str) -> str:
    return _nombre(base)


def crear_token(tipo: str, sub: uuid.UUID, tid: uuid.UUID | None = None, minutos: int | None = None, **extra) -> str:
    a = ajustes()
    ahora = datetime.now(timezone.utc)
    datos = {"tipo": tipo, "sub": str(sub), "iat": ahora,
             "exp": ahora + timedelta(minutes=minutos or a.jwt_expire_minutes), **extra}
    if tid is not None:
        datos["tid"] = str(tid)
    return jwt.encode(datos, a.jwt_secret_key, algorithm="HS256")


def leer_token(valor: str | None, tipo: str) -> dict | None:
    if not valor:
        return None
    try:
        datos = jwt.decode(valor, ajustes().jwt_secret_key, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    return datos if datos.get("tipo") == tipo else None


def emitido_antes_de(datos: dict, corte: datetime | None) -> bool:
    """True si el token es anterior a «cerrar todas las sesiones» (iat en segundos enteros)."""
    if corte is None:
        return False
    return datetime.fromtimestamp(int(datos.get("iat", 0)), tz=timezone.utc) < corte.replace(microsecond=0)


def renovar_actividad(datos: dict) -> tuple[str, int] | None:
    """El mismo token de sesión con la actividad («act») puesta a ahora: (token, minutos que le quedan) o None si ya ha
    caducado. Conserva iat (cerrar todas las sesiones) y exp (la duración máxima de la sesión no se alarga)."""
    ahora = int(datetime.now(timezone.utc).timestamp())
    quedan = int(datos.get("exp", 0)) - ahora
    if quedan <= 60:
        return None
    return jwt.encode({**datos, "act": ahora}, ajustes().jwt_secret_key, algorithm="HS256"), quedan // 60


def ultima_actividad(datos: dict) -> int:
    """Momento (epoch) de la última interacción registrada en el token; los anteriores a la 0.21.0, el de emisión."""
    return int(datos.get("act") or datos.get("iat") or 0)


def poner_cookie(resp: Response, base: str, valor: str, minutos: int) -> None:
    resp.set_cookie(_nombre(base), valor, max_age=minutos * 60, httponly=True, secure=ajustes().produccion,
                    samesite="lax", path="/")


def quitar_cookie(resp: Response, base: str) -> None:
    resp.delete_cookie(_nombre(base), path="/", secure=ajustes().produccion, httponly=True, samesite="lax")


# ---- CSRF ---------------------------------------------------------------------------------------------------------

def token_csrf(request: Request) -> str:
    """El valor de la cookie CSRF de esta visita (se crea si falta; la respuesta la guarda, ver main.py)."""
    actual = request.cookies.get(_nombre(COOKIE_CSRF))
    if actual and len(actual) >= 32:
        return actual
    nuevo = getattr(request.state, "csrf_nuevo", None)
    if not nuevo:
        nuevo = token_seguro(32)
        request.state.csrf_nuevo = nuevo
    return nuevo


def guardar_csrf_si_nuevo(request: Request, resp: Response) -> None:
    nuevo = getattr(request.state, "csrf_nuevo", None)
    if nuevo:
        resp.set_cookie(_nombre(COOKIE_CSRF), nuevo, max_age=12 * 3600, httponly=True, secure=ajustes().produccion,
                        samesite="strict", path="/")


async def verificar_csrf(request: Request) -> None:
    """Dependencia de todas las rutas web: en POST el campo «csrf» (o la cabecera X-CSRF) debe coincidir con la cookie."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    cookie = request.cookies.get(_nombre(COOKIE_CSRF)) or ""
    enviado = request.headers.get("x-csrf", "")
    if not enviado:
        try:
            formulario = await request.form()
            enviado = str(formulario.get("csrf", ""))
        except Exception:  # noqa: BLE001 - cuerpo que no es un formulario
            enviado = ""
    if len(cookie) < 32 or not enviado or not iguales(cookie, enviado):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "La página ha caducado: vuelve a cargarla e inténtalo otra vez")
