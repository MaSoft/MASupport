"""Motor de plantillas y utilidades de las páginas (fechas DD/MM/AAAA y hora aparte, en la zona de la empresa)."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, URLSafeSerializer

from app.config import ajustes
from app.permisos import NOMBRES_ROL, es_gestion, gestiona_jornada, puede_pedir
from app.seguridad.sesiones import guardar_csrf_si_nuevo, token_csrf
from app.servicios.marcas import NOMBRES_ESCALADO, TIPOS_ESCALADO
from app.servicios.tickets import MODOS_CIERRE, NOMBRES_ESTADO, NOMBRES_ORIGEN, NOMBRES_PRIORIDAD, NOMBRES_TIPO
from app.version import VERSION

RAIZ = Path(__file__).resolve().parent
ESTATICOS = RAIZ / "estaticos"


def _zona(request: Request | None) -> ZoneInfo:
    tenant = getattr(getattr(request, "state", None), "tenant", None) if request is not None else None
    try:
        return ZoneInfo(getattr(tenant, "zona_horaria", None) or "Europe/Madrid")
    except Exception:  # noqa: BLE001
        return ZoneInfo("Europe/Madrid")


def _local(valor: datetime, zona: ZoneInfo) -> datetime:
    if valor.tzinfo is None:
        valor = valor.replace(tzinfo=timezone.utc)
    return valor.astimezone(zona)


def duracion(minutos: int | float | None) -> str:
    m = int(minutos or 0)
    if m < 60:
        return f"{m} min"
    h, r = divmod(m, 60)
    return f"{h} h" if r == 0 else f"{h} h {r:02d} min"


@lru_cache(maxsize=None)
def estatico(ruta: str) -> str:
    """URL con la huella del contenido: al cambiar el archivo, el navegador no usa la copia vieja."""
    try:
        h = hashlib.sha256((ESTATICOS / ruta).read_bytes()).hexdigest()[:12]
    except OSError:
        return f"/estaticos/{ruta}"
    return f"/estaticos/{ruta}?v={h}"


COOKIE_FLASH = "mas_flash"


def _firma_flash() -> URLSafeSerializer:
    return URLSafeSerializer(ajustes().app_secret_key, salt="masupport-flash")


def avisar(resp, tipo: str, texto: str):
    """Mensaje para la página siguiente («Guardado», «No se ha podido…»). Firmado: nadie puede inyectar textos."""
    resp.set_cookie(COOKIE_FLASH, _firma_flash().dumps([tipo, texto[:300]]), max_age=60, httponly=True,
                    secure=ajustes().produccion, samesite="lax", path="/")
    return resp


def _leer_flash(request: Request) -> list[tuple[str, str]]:
    valor = request.cookies.get(COOKIE_FLASH)
    if not valor:
        return []
    try:
        tipo, texto = _firma_flash().loads(valor)
        return [(tipo if tipo in ("ok", "info", "aviso", "peligro") else "info", str(texto))]
    except (BadSignature, ValueError, TypeError):
        return []


class Plantillas(Jinja2Templates):
    def respuesta(self, request: Request, nombre: str, contexto: dict | None = None, estado: int = 200) -> HTMLResponse:
        ctx = dict(contexto or {})
        s = getattr(request.state, "sesion", None)
        ctx.setdefault("sesion", s)
        ctx.setdefault("tenant", getattr(request.state, "tenant", None))
        # Tipo de empresa (soporte multicliente o IT interno): textos y secciones que se ven (app/vocabulario.py).
        from app import vocabulario
        ctx.setdefault("V", vocabulario.de(ctx["tenant"]))
        ctx.setdefault("es_it", vocabulario.es_it(ctx["tenant"]))
        ctx.setdefault("sedes_activas", vocabulario.sedes_activas(ctx["tenant"]))
        ctx.setdefault("NIVELES_V", vocabulario.niveles(ctx["tenant"]))
        # Dominio de usuarios: portada propia para los contactos, sin nada del equipo (servicios/dominios.py).
        ctx.setdefault("dominio_usuarios", getattr(request.state, "tipo_dominio", "soporte") == "usuarios")
        flash = _leer_flash(request)
        ctx["avisos_pagina"] = list(ctx.get("avisos_pagina") or []) + flash
        ctx["csrf"] = token_csrf(request)
        if s is not None:
            # Cierre por inactividad: segundos hasta cerrar y de aviso (masupport.js; el servidor lo comprueba también).
            from app.ajustes_empresa import inactividad
            ctx.setdefault("inactividad", inactividad(s.tenant, s.usuario.rol))
        if s is not None and "menu" not in ctx:
            from app.servicios.menu import menu_de
            ctx["menu"] = menu_de(s)
        ctx.setdefault("menu", {})
        marca = vocabulario.TIPO_PINTANDO.set(vocabulario.tipo_de(ctx["tenant"]))
        try:
            resp = self.TemplateResponse(request, nombre, ctx, status_code=estado)
        finally:
            vocabulario.TIPO_PINTANDO.reset(marca)
        guardar_csrf_si_nuevo(request, resp)
        if flash:
            resp.delete_cookie(COOKIE_FLASH, path="/")
        return resp


from app.vocabulario import TEXTOS  # noqa: E402  (textos sueltos según el tipo de empresa, para las macros)

def crear() -> Plantillas:
    p = Plantillas(directory=str(RAIZ / "plantillas"))
    env = p.env
    env.globals.update(estatico=estatico, VERSION=VERSION, NOMBRES_ROL=NOMBRES_ROL, NOMBRES_ESTADO=NOMBRES_ESTADO,
                       NOMBRES_PRIORIDAD=NOMBRES_PRIORIDAD, NOMBRES_ORIGEN=NOMBRES_ORIGEN, NOMBRES_TIPO=NOMBRES_TIPO,
                       es_gestion=es_gestion, gestiona_jornada=gestiona_jornada, puede_pedir=puede_pedir, ahora=lambda: datetime.now(timezone.utc),
                       MODOS_CIERRE=MODOS_CIERRE, TIPOS_ESCALADO=TIPOS_ESCALADO, NOMBRES_ESCALADO=NOMBRES_ESCALADO,
                       TEXTOS=TEXTOS)

    def _fecha(valor, request=None, vacio="—"):
        return _local(valor, _zona(request)).strftime("%d/%m/%Y") if valor else vacio

    def _hora(valor, request=None, vacio=""):
        return _local(valor, _zona(request)).strftime("%H:%M") if valor else vacio

    def _fecha_iso(valor, request=None):
        return _local(valor, _zona(request)).strftime("%Y-%m-%d") if valor else ""

    env.filters["fecha"] = _fecha
    env.filters["fecha_iso"] = _fecha_iso
    env.filters["hora"] = _hora
    env.filters["duracion"] = duracion

    def _fecha_hora_iso(valor, request=None):
        """Fecha y hora guardadas como texto ISO (p. ej. en ticket.cierre). Nombre propio: con «fecha_iso» pisaba al filtro
        de arriba y los <input type=date> (p. ej. la fecha prevista de una asistencia) salían vacíos."""
        try:
            d = datetime.fromisoformat(str(valor))
        except ValueError:
            return "—"
        return _local(d, _zona(request)).strftime("%d/%m/%Y %H:%M")

    env.filters["fecha_hora_iso"] = _fecha_hora_iso

    def _hace(valor, request=None):
        if not valor:
            return ""
        seg = int((datetime.now(timezone.utc) - _local(valor, timezone.utc)).total_seconds())
        if seg < 0:
            seg = -seg
            m = seg // 60
            if m < 60:
                return f"en {m} min"
            if m < 1440:
                return f"en {m // 60} h"
            return f"en {m // 1440} d"
        m = seg // 60
        if m < 1:
            return "ahora"
        if m < 60:
            return f"hace {m} min"
        if m < 1440:
            return f"hace {m // 60} h"
        return f"hace {m // 1440} d"

    env.filters["hace"] = _hace
    return p


plantillas = crear()


def redirigir(url: str, request: Request | None = None, aviso: tuple[str, str] | None = None) -> RedirectResponse | HTMLResponse:
    """Redirección que también funciona en peticiones htmx (HX-Redirect), con mensaje opcional (tipo, texto)."""
    if request is not None and request.headers.get("hx-request"):
        r = HTMLResponse("", status_code=200)
        r.headers["HX-Redirect"] = url
    else:
        r = RedirectResponse(url, status_code=303)
    if aviso:
        avisar(r, *aviso)
    return r


def local_a_utc(texto_fecha: str, texto_hora: str, request: Request) -> datetime | None:
    """«2026-10-16» + «09:30» (campos date/time del formulario) en la zona de la empresa -> UTC."""
    try:
        d = datetime.strptime(f"{texto_fecha.strip()} {texto_hora.strip() or '00:00'}", "%Y-%m-%d %H:%M")
    except ValueError:
        return None
    return d.replace(tzinfo=_zona(request)).astimezone(timezone.utc)


def en_zona(valor: datetime, request: Request) -> datetime:
    return _local(valor, _zona(request))
