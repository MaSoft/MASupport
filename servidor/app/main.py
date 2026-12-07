"""Aplicación web de MASupport."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.bd import get_db
from app.config import ajustes
from app.contexto import DominioDesconocido, NecesitaDobleFactor, NecesitaLogin, host_de
from app.limites import limitador
from app.seguridad.sesiones import COOKIE_SESION, nombre_cookie, poner_cookie, renovar_actividad, ultima_actividad
from app.modelos import Dominio
from app.version import VERSION
from app.web import ESTATICOS, plantillas

app = FastAPI(title="MASupport", version=VERSION, docs_url=None, redoc_url=None, openapi_url=None)
app.state.limiter = limitador
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)


@app.middleware("http")
async def limitar_tamano(request: Request, call_next):
    largo = request.headers.get("content-length")
    if largo:
        try:
            if int(largo) > ajustes().peticion_max_bytes:
                return JSONResponse({"detail": "Petición demasiado grande"}, status_code=413)
        except ValueError:
            return JSONResponse({"detail": "Cabecera Content-Length no válida"}, status_code=400)
    return await call_next(request)


@app.middleware("http")
async def cabeceras_seguridad(request: Request, call_next):
    resp = await call_next(request)
    h = resp.headers
    h["X-Content-Type-Options"] = "nosniff"
    h.setdefault("X-Frame-Options", "DENY")
    h["Referrer-Policy"] = "strict-origin-when-cross-origin"
    h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
    # Sin scripts ni estilos en línea: un texto malicioso en un ticket no puede ejecutar nada.
    # En el acceso, form-action admite además los otros dominios verificados de la empresa (contexto.tenant_actual): sin
    # ellos Chrome cortaba EN SILENCIO la redirección del cliente al dominio de usuarios (caso real 18/10/2026).
    otros = " ".join(f"{ajustes().esquema_publico}://{x}" for x in getattr(request.state, "hosts_empresa", ()))
    h.setdefault("Content-Security-Policy",
                 "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; script-src 'self'; "
                 f"frame-ancestors 'none'; form-action 'self' {otros + ' ' if otros else ''}https://login.microsoftonline.com; "
                 "base-uri 'none'; object-src 'none'")
    if ajustes().produccion:
        h["Strict-Transport-Security"] = "max-age=63072000"
    if request.url.path.startswith(("/tickets", "/portal", "/admin", "/plataforma", "/perfil", "/asistencias", "/api", "/pedidos",
                                    "/equipos", "/inventario", "/cambios")):
        h.setdefault("Cache-Control", "no-store")
    _renovar_actividad(request, resp)
    return resp


def _renovar_actividad(request: Request, resp) -> None:
    """Cierre por inactividad (Ajustes): cada petición de la persona renueva la marca de actividad de su sesión, como mucho
    una vez por minuto. Las que la página hace sola (refrescos automáticos, cabecera X-Sondeo) no cuentan."""
    datos = getattr(request.state, "sesion_token", None)
    if not datos or request.headers.get("x-sondeo"):
        return
    nombre = nombre_cookie(COOKIE_SESION)
    if any(v.decode("latin-1").startswith(nombre + "=") for k, v in resp.raw_headers if k == b"set-cookie"):
        return  # la respuesta ya pone o quita la sesión (entrar, salir)
    if datetime.now(timezone.utc).timestamp() - ultima_actividad(datos) < 60:
        return
    nuevo = renovar_actividad(datos)
    if nuevo is not None:
        poner_cookie(resp, COOKIE_SESION, nuevo[0], nuevo[1])


@app.exception_handler(NecesitaLogin)
async def _a_login(request: Request, exc: NecesitaLogin):
    from urllib.parse import quote
    params = []
    if exc.siguiente and exc.siguiente.startswith("/") and not exc.siguiente.startswith("//") and exc.siguiente != "/":
        params.append("siguiente=" + quote(exc.siguiente))
    if getattr(request.state, "sesion_caducada", False):
        params.append("inactividad=1")
    destino = "/login" + ("?" + "&".join(params) if params else "")
    if request.headers.get("hx-request"):
        r = HTMLResponse("", status_code=200)
        r.headers["HX-Redirect"] = destino
        return r
    return RedirectResponse(destino, status_code=303)


@app.exception_handler(NecesitaDobleFactor)
async def _a_2fa(request: Request, exc: NecesitaDobleFactor):
    return RedirectResponse("/perfil/doble-factor?obligatorio=1", status_code=303)


@app.exception_handler(DominioDesconocido)
async def _dominio(request: Request, exc: DominioDesconocido):
    # El dominio de la plataforma no es de ninguna empresa: su raíz (y lo que no sea /plataforma) lleva al acceso.
    if host_de(request) == ajustes().plataforma_host:
        return RedirectResponse("/plataforma/login", status_code=303)
    return HTMLResponse("<!doctype html><meta charset=utf-8><title>MASupport</title><p>Este dominio no está configurado en MASupport.</p>",
                        status_code=404)


@app.exception_handler(HTTPException)
async def _error(request: Request, exc: HTTPException):
    if exc.status_code in (301, 302, 303, 307) and (exc.headers or {}).get("Location", "").startswith("/"):
        return RedirectResponse(exc.headers["Location"], status_code=303)
    if request.url.path.startswith("/api/") or request.url.path.startswith("/_"):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))
    titulo = {403: "Sin permiso", 404: "No encontrado"}.get(exc.status_code, "No se ha podido completar")
    try:
        return plantillas.respuesta(request, "error.html", {"titulo": titulo, "detalle": exc.detail}, estado=exc.status_code)
    finally:
        # Este manejador corre DESPUÉS de cerrar la sesión de la BD (get_db), pero el menú de la página de error vuelve a
        # consultar y abría una conexión que nadie devolvía: con ~15 respuestas 403/404 seguidas se agotaba el grupo de
        # conexiones y el servidor dejaba de responder a todos durante 30 s.
        s = getattr(request.state, "sesion", None)
        if s is not None:
            s.db.close()


app.mount("/estaticos", StaticFiles(directory=str(ESTATICOS)), name="estaticos")


@app.get("/salud", include_in_schema=False)
def salud():
    return {"estado": "ok", "version": VERSION}


@app.get("/_caddy/dominio", include_in_schema=False)
def caddy_dominio(request: Request, domain: str = "", db: Session = Depends(get_db)):
    """Caddy pregunta antes de pedir un certificado HTTPS: solo para dominios dados de alta y verificados (si no,
    cualquiera podría apuntar dominios al servidor y agotar el límite de certificados). Solo desde la red interna."""
    if request.client is None or not (request.client.host.startswith(("127.", "172.", "10.", "192.168.")) or request.client.host == "::1"):
        return PlainTextResponse("no", status_code=403)
    host = domain.strip().lower().rstrip(".")
    if host == ajustes().plataforma_host:
        return PlainTextResponse("ok")
    d = db.execute(select(Dominio).where(Dominio.host == host, Dominio.verificado.is_(True))).scalar_one_or_none()
    return PlainTextResponse("ok") if d else PlainTextResponse("no", status_code=404)


from app.rutas import (  # noqa: E402
    acceso, admin, adjuntos_web, agenda, api, api_it, asistencias, avisos_web, ciclo, clientes, conocimiento, cuentas, datos, documentacion, estadisticas, externos, fotos, informes, inicio, it, it_cliente, marcas,
    fichajes, legal, perfil, plataforma, portal, proyectos, tickets_web, tiempo,
)

# api_it antes que api: «/asistencias/{n}/equipos» no debe caer en «/asistencias/{n}/{accion}».
for modulo in (acceso, perfil, fotos, informes, inicio, fichajes, conocimiento, proyectos, marcas, tickets_web, clientes, cuentas, ciclo, tiempo, agenda, asistencias, externos, datos, documentacion, admin, estadisticas,
               portal, legal, plataforma, avisos_web, adjuntos_web, it, it_cliente, api_it, api):
    app.include_router(modulo.router)
app.include_router(portal.router_publico)
app.include_router(fichajes.router_publico)
