"""Mi perfil: datos, horario y avisos, contraseña, doble factor, sesiones, móviles vinculados y mis datos (RGPD)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import delete, select

from app.contexto import Sesion, sesion, sesion_sin_2fa
from app.modelos import CodigoRecuperacion, CodigoVinculacion, Notificacion, RegistroTiempo, TokenDispositivo
from app.permisos import exige_2fa
from app.seguridad.cifrado import cifrar, descifrar
from app.seguridad.claves import (
    comprobar_contrasena, comprobar_totp, hash_contrasena, huella, nueva_semilla_totp, nuevos_codigos_recuperacion,
    problema_contrasena, token_seguro, uri_totp,
)
from app.seguridad.sesiones import verificar_csrf
from app.servicios import qr
from app.servicios.auditoria import auditar
from app.servicios.tickets import url_base
from app.web import plantillas, redirigir

router = APIRouter(prefix="/perfil", dependencies=[Depends(verificar_csrf)])
DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def _base(s: Sesion) -> str:
    return "portal/base.html" if s.cliente else "base.html"


@router.get("")
def ver(request: Request, s: Sesion = Depends(sesion)):
    dispositivos = s.db.execute(select(TokenDispositivo).where(
        TokenDispositivo.tenant_id == s.tid, TokenDispositivo.usuario_id == s.uid, TokenDispositivo.revocado.is_(False))
        .order_by(TokenDispositivo.creado.desc())).scalars().all()
    from app.ajustes_empresa import ajuste
    from app.servicios import apk
    app_movil = apk.info() if usa_app(s) else None
    qr_apk = qr.data_uri(f"{url_base(s.db, s.tenant)}/app/descargar/{apk.enlace(s.uid, s.tid)}", 5) if app_movil else None
    return plantillas.respuesta(request, "perfil/perfil.html", {
        "base": _base(s), "dispositivos": dispositivos, "DIAS": DIAS, "usa_app": usa_app(s), "app_movil": app_movil, "qr_apk": qr_apk,
        "horario": s.usuario.horario or ajuste(s.tenant, "horario"), "horario_propio": bool(s.usuario.horario)})


@router.post("/datos")
def guardar_datos(request: Request, nombre: str = Form(""), telefono: str = Form(""), s: Sesion = Depends(sesion)):
    nombre = nombre.strip()[:120]
    if len(nombre) < 2:
        return redirigir("/perfil", request, ("peligro", "Escribe tu nombre"))
    s.usuario.nombre = nombre
    s.usuario.telefono = telefono.strip()[:40]
    s.db.commit()
    return redirigir("/perfil", request, ("ok", "Datos guardados"))


@router.post("/preferencias")
async def guardar_preferencia(request: Request, s: Sesion = Depends(sesion)):
    """Preferencias de pantalla (plegar filtros o la columna derecha de la ficha, orden y apartados ocultos). Desde el
    JavaScript responde 204; desde un formulario vuelve a la página de origen."""
    from urllib.parse import urlsplit

    from app.servicios import preferencias
    if not s.staff:
        raise HTTPException(404)
    f = await request.form()
    try:
        s.usuario.preferencias = preferencias.guardar(s.usuario.preferencias, str(f.get("clave", "")), f)
    except ValueError:
        raise HTTPException(400, "Preferencia no válida") from None
    s.db.commit()
    if request.headers.get("x-csrf"):
        return Response(status_code=204)
    volver = urlsplit(str(f.get("volver", ""))).path
    return redirigir(volver if volver.startswith("/") and not volver.startswith("//") else "/inicio", request, ("ok", "Panel organizado"))


@router.post("/avisos")
async def guardar_avisos(request: Request, s: Sesion = Depends(sesion)):
    f = await request.form()
    u = s.usuario
    u.avisos_correo = f.get("avisos_correo") == "1"
    u.urgentes_fuera_horario = f.get("urgentes_fuera_horario") == "1"
    tema = "".join(c for c in str(f.get("ntfy_tema", "")) if c.isalnum() or c in "-_")[:80]
    u.ntfy_tema = tema
    if s.staff:
        u.disponible = f.get("disponible") == "1"
    if f.get("horario_propio") == "1":
        dias = sorted({int(d) for d in f.getlist("dias") if str(d).isdigit() and 0 <= int(d) <= 6})
        inicio, fin = str(f.get("inicio", "08:00"))[:5], str(f.get("fin", "17:00"))[:5]
        u.horario = {"dias": dias, "inicio": inicio, "fin": fin}
    else:
        u.horario = {}
    s.db.commit()
    return redirigir("/perfil", request, ("ok", "Preferencias guardadas"))


@router.post("/clave")
def cambiar_clave(request: Request, actual: str = Form(""), clave: str = Form(""), clave2: str = Form(""),
                  s: Sesion = Depends(sesion)):
    u = s.usuario
    if u.password_hash and not comprobar_contrasena(actual, u.password_hash):
        return redirigir("/perfil", request, ("peligro", "La contraseña actual no es correcta"))
    problema = problema_contrasena(clave, u.email, u.nombre) or ("Las contraseñas no coinciden" if clave != clave2 else None)
    if problema:
        return redirigir("/perfil", request, ("peligro", problema))
    u.password_hash = hash_contrasena(clave)
    auditar(s, "contrasena_cambiada", "usuario", u.id)
    s.db.commit()
    return redirigir("/perfil", request, ("ok", "Contraseña cambiada"))


@router.post("/cerrar-sesiones")
def cerrar_sesiones(request: Request, s: Sesion = Depends(sesion_sin_2fa)):
    s.usuario.sesiones_validas_desde = ahora()
    auditar(s, "sesiones_cerradas", "usuario", s.uid)
    s.db.commit()
    return redirigir("/login", request, ("ok", "Se han cerrado todas tus sesiones. Vuelve a entrar."))


# ---- Doble factor ------------------------------------------------------------------------------------------

@router.get("/doble-factor")
def ver_2fa(request: Request, obligatorio: str = "", s: Sesion = Depends(sesion_sin_2fa)):
    u = s.usuario
    ctx = {"base": _base(s), "obligatorio": bool(obligatorio) or (exige_2fa(u) and not u.totp_activo),
           "activo": u.totp_activo, "puede_quitar": not exige_2fa(u)}
    if not u.totp_activo:
        semilla = descifrar(u.totp_secreto, "totp")
        if not semilla:
            semilla = nueva_semilla_totp()
            u.totp_secreto = cifrar(semilla, "totp")
            s.db.commit()
        uri = uri_totp(semilla, u.email, f"MASupport {s.tenant.nombre}")
        ctx.update({"qr": qr.data_uri(uri, 5), "semilla": " ".join(semilla[i:i + 4] for i in range(0, len(semilla), 4))})
    return plantillas.respuesta(request, "perfil/doble_factor.html", ctx)


def _codigos_nuevos(s: Sesion) -> list[str]:
    s.db.execute(delete(CodigoRecuperacion).where(CodigoRecuperacion.tenant_id == s.tid, CodigoRecuperacion.usuario_id == s.uid))
    codigos = nuevos_codigos_recuperacion()
    for c in codigos:
        s.db.add(CodigoRecuperacion(tenant_id=s.tid, usuario_id=s.uid, hash=huella(c)))
    return codigos


@router.post("/doble-factor/activar")
def activar_2fa(request: Request, codigo: str = Form(""), s: Sesion = Depends(sesion_sin_2fa)):
    u = s.usuario
    if not comprobar_totp(descifrar(u.totp_secreto, "totp"), codigo):
        return redirigir("/perfil/doble-factor", request, ("peligro", "El código no es correcto. Comprueba la hora del móvil."))
    u.totp_activo = True
    codigos = _codigos_nuevos(s)
    auditar(s, "doble_factor_activado", "usuario", u.id)
    s.db.commit()
    return plantillas.respuesta(request, "perfil/codigos.html", {"base": _base(s), "codigos": codigos})


@router.post("/doble-factor/codigos")
def regenerar_codigos(request: Request, codigo: str = Form(""), s: Sesion = Depends(sesion)):
    if not comprobar_totp(descifrar(s.usuario.totp_secreto, "totp"), codigo):
        return redirigir("/perfil/doble-factor", request, ("peligro", "El código no es correcto"))
    codigos = _codigos_nuevos(s)
    auditar(s, "codigos_recuperacion_nuevos", "usuario", s.uid)
    s.db.commit()
    return plantillas.respuesta(request, "perfil/codigos.html", {"base": _base(s), "codigos": codigos})


@router.post("/doble-factor/quitar")
def quitar_2fa(request: Request, codigo: str = Form(""), s: Sesion = Depends(sesion)):
    if exige_2fa(s.usuario):
        return redirigir("/perfil/doble-factor", request, ("aviso", "Para tu cuenta el doble factor es obligatorio"))
    if not comprobar_totp(descifrar(s.usuario.totp_secreto, "totp"), codigo):
        return redirigir("/perfil/doble-factor", request, ("peligro", "El código no es correcto"))
    s.usuario.totp_activo = False
    s.usuario.totp_secreto = None
    s.db.execute(delete(CodigoRecuperacion).where(CodigoRecuperacion.tenant_id == s.tid, CodigoRecuperacion.usuario_id == s.uid))
    auditar(s, "doble_factor_quitado", "usuario", s.uid)
    s.db.commit()
    return redirigir("/perfil", request, ("ok", "Doble factor desactivado"))


# ---- Móvil (APK de técnicos) -----------------------------------------------------------------------------------

def usa_app(s: Sesion) -> bool:
    """Técnicos, supervisión, coordinación, administración del soporte y técnicos externos (no clientes ni el
    departamento de administración de pedidos)."""
    return (s.staff or s.externo) and s.rol != "administracion"


@router.get("/app.apk")
def descargar_apk(s: Sesion = Depends(sesion)):
    from fastapi.responses import FileResponse
    from app.servicios import apk
    datos = apk.info() if usa_app(s) else None
    if datos is None:
        raise HTTPException(404, "La aplicación móvil no está disponible")
    auditar(s, "app_movil_descargada", "usuario", s.uid, version=datos["version"])
    s.db.commit()
    return FileResponse(apk.ARCHIVO, media_type=apk.MIME, filename=datos["nombre"])


@router.post("/movil/vincular")
def vincular_movil(request: Request, s: Sesion = Depends(sesion)):
    """QR de un solo uso (10 min) que la APK escanea para quedar vinculada a esta persona."""
    if not (s.staff or s.externo):
        return redirigir("/perfil", request, ("aviso", "La aplicación móvil es para técnicos"))
    codigo = token_seguro(24)
    s.db.add(CodigoVinculacion(tenant_id=s.tid, usuario_id=s.uid, hash=huella(codigo), caduca=ahora() + timedelta(minutes=10)))
    auditar(s, "movil_codigo_vinculacion", "usuario", s.uid)
    s.db.commit()
    contenido = json.dumps({"masupport": 1, "url": url_base(s.db, s.tenant), "codigo": codigo}, separators=(",", ":"))
    return plantillas.respuesta(request, "perfil/vincular_movil.html", {"base": _base(s), "qr": qr.data_uri(contenido, 6)})


@router.post("/movil/{token_id}/quitar")
def quitar_movil(token_id: str, request: Request, s: Sesion = Depends(sesion)):
    t = s.db.execute(select(TokenDispositivo).where(TokenDispositivo.tenant_id == s.tid, TokenDispositivo.usuario_id == s.uid,
                                                    TokenDispositivo.id == _uuid(token_id))).scalar_one_or_none()
    if t is not None:
        t.revocado = True
        auditar(s, "movil_desvinculado", "dispositivo", t.id, nombre=t.nombre)
        s.db.commit()
    return redirigir("/perfil", request, ("ok", "Móvil desvinculado"))


def _uuid(v: str):
    import uuid
    try:
        return uuid.UUID(v)
    except ValueError:
        return uuid.UUID(int=0)


@router.post("/microsoft/desvincular")
def desvincular_microsoft(request: Request, s: Sesion = Depends(sesion)):
    s.usuario.ms_tid = None
    s.usuario.ms_oid = None
    auditar(s, "microsoft_desvinculado", "usuario", s.uid)
    s.db.commit()
    return redirigir("/perfil", request, ("ok", "Cuenta de Microsoft desvinculada"))


# ---- Mis datos (RGPD art. 15 y 20) --------------------------------------------------------------------------

@router.get("/mis-datos")
def mis_datos(s: Sesion = Depends(sesion)):
    u = s.usuario
    datos = {
        "usuario": {"nombre": u.nombre, "email": u.email, "telefono": u.telefono, "rol": u.rol,
                    "alta": u.creado.isoformat(), "ultimo_acceso": u.ultimo_acceso.isoformat() if u.ultimo_acceso else None,
                    "horario": u.horario, "avisos_correo": u.avisos_correo, "ntfy_tema": u.ntfy_tema},
        "avisos": [{"titulo": n.titulo, "texto": n.texto, "fecha": n.creado.isoformat()} for n in s.db.execute(
            select(Notificacion).where(Notificacion.tenant_id == s.tid, Notificacion.usuario_id == s.uid)).scalars()],
        "tiempo": [{"inicio": r.inicio.isoformat(), "minutos": r.minutos, "nota": r.nota} for r in s.db.execute(
            select(RegistroTiempo).where(RegistroTiempo.tenant_id == s.tid, RegistroTiempo.usuario_id == s.uid)).scalars()],
    }
    if s.contacto is not None:
        from app.servicios.rgpd import datos_contacto
        datos["contacto"] = datos_contacto(s.db, s.tenant, s.contacto)
    auditar(s, "exportacion_mis_datos", "usuario", s.uid)
    s.db.commit()
    return Response(json.dumps(datos, ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="mis_datos_masupport.json"'})
