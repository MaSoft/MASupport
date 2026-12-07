"""Panel de la plataforma (superadministrador de la instalación): empresas de soporte, dominios y planes.

Solo en PLATAFORMA_HOST, con su propia cookie y doble factor OBLIGATORIO. El superadministrador NO ve el contenido de
los tickets ni los datos de los clientes de cada empresa (solo recuentos): quien administra la plataforma es encargado del tratamiento y solo
accede a datos cuando lo pide el responsable (RGPD art. 28.3.a).
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.bd import fijar_tenant, get_db
from app.config import ajustes
from app.contexto import host_de, ip_de
from app.limites import limitador
from app.modelos import AuditoriaPlataforma, Contacto, Dominio, Empresa, SuperAdmin, Tenant, Ticket, Usuario
from app.permisos import ROLES_EQUIPO, ROLES_STAFF
from app.vocabulario import TIPOS_EMPRESA
from app.seguridad.cifrado import descifrar
from app.seguridad.claves import comprobar_contrasena, comprobar_totp, coste_senuelo, token_seguro
from app.seguridad.sesiones import COOKIE_PLATAFORMA, crear_token, emitido_antes_de, leer_token, nombre_cookie, poner_cookie, quitar_cookie, verificar_csrf
from app.servicios.auditoria import auditar_plataforma
from app.web import plantillas, redirigir

router = APIRouter(prefix="/plataforma", dependencies=[Depends(verificar_csrf)])
SESION_MIN = 120


_AVISO_SERVIDOR = ("{host} es el dominio base de MASupport (al que apuntan los CNAME de todas las empresas): "
                   "no puede ser el dominio de una empresa. Usa otro, p. ej. soporte.suempresa.es")


def _solo_plataforma(request: Request) -> None:
    if host_de(request) != ajustes().plataforma_host:
        raise HTTPException(404)


class _Sa:
    def __init__(self, sa: SuperAdmin, db: Session, ip):
        self.sa, self.db, self.ip = sa, db, ip


def superadmin(request: Request, db: Session = Depends(get_db)) -> _Sa:
    _solo_plataforma(request)
    datos = leer_token(request.cookies.get(nombre_cookie(COOKIE_PLATAFORMA)), "superadmin")
    sa = db.get(SuperAdmin, uuid.UUID(datos["sub"])) if datos else None
    if sa is None or not sa.activo or emitido_antes_de(datos, sa.sesiones_validas_desde):
        raise HTTPException(303, headers={"Location": "/plataforma/login"})
    return _Sa(sa, db, ip_de(request))


@router.get("/login", response_class=HTMLResponse)
def form_login(request: Request):
    _solo_plataforma(request)
    return plantillas.respuesta(request, "plataforma/login.html", {"error": None})


@router.post("/login")
@limitador.limit("5/minute")
def entrar(request: Request, email: str = Form(""), clave: str = Form(""), codigo: str = Form(""), db: Session = Depends(get_db)):
    _solo_plataforma(request)
    sa = db.execute(select(SuperAdmin).where(SuperAdmin.email == email.strip().lower())).scalar_one_or_none()
    ahora = datetime.now(timezone.utc)
    error = "Datos incorrectos"
    if sa is None or not sa.activo:
        coste_senuelo(clave)
        return plantillas.respuesta(request, "plataforma/login.html", {"error": error}, 401)
    if sa.bloqueado_hasta and sa.bloqueado_hasta > ahora:
        return plantillas.respuesta(request, "plataforma/login.html", {"error": "Bloqueado temporalmente"}, 429)
    if not comprobar_contrasena(clave, sa.password_hash) or not sa.totp_activo or not comprobar_totp(descifrar(sa.totp_secreto, "totp"), codigo):
        sa.intentos_fallidos += 1
        if sa.intentos_fallidos >= 5:
            sa.bloqueado_hasta, sa.intentos_fallidos = ahora + timedelta(minutes=30), 0
        auditar_plataforma(db, sa.id, "acceso_fallido", ip_de(request))
        db.commit()
        return plantillas.respuesta(request, "plataforma/login.html", {"error": error}, 401)
    sa.intentos_fallidos, sa.bloqueado_hasta = 0, None
    auditar_plataforma(db, sa.id, "acceso", ip_de(request))
    db.commit()
    resp = RedirectResponse("/plataforma", status_code=303)
    poner_cookie(resp, COOKIE_PLATAFORMA, crear_token("superadmin", sa.id, minutos=SESION_MIN), SESION_MIN)
    return resp


@router.post("/salir")
def salir(request: Request):
    resp = RedirectResponse("/plataforma/login", status_code=303)
    quitar_cookie(resp, COOKIE_PLATAFORMA)
    return resp


def _prueba(t: Tenant) -> dict | None:
    from app.servicios import plan as plansvc, tiempo
    p = plansvc.prueba(t)
    if p is None:
        return None
    return {**p, "quedan": (p["fin"] - tiempo.hoy_local(t)).days}


def _contenido(db: Session, tid) -> dict:
    from app.servicios.borrado_empresa import contenido
    return contenido(db, tid)


def _recuentos(db: Session, t: Tenant) -> dict:
    fijar_tenant(db, t.id)
    datos = {"tecnicos": db.execute(select(func.count()).select_from(Usuario).where(Usuario.tenant_id == t.id, Usuario.activo.is_(True),
                                                                                    Usuario.rol.in_(ROLES_STAFF))).scalar(),
             "clientes": db.execute(select(func.count()).select_from(Usuario).where(Usuario.tenant_id == t.id, Usuario.rol == "cliente")).scalar(),
             "tickets": db.execute(select(func.count()).select_from(Ticket).where(Ticket.tenant_id == t.id)).scalar(),
             # El tipo (soporte multicliente / IT interno) solo se cambia mientras no hay tickets, clientes ni contactos.
             "con_datos": any(db.execute(select(m.id).where(m.tenant_id == t.id).limit(1)).first() for m in (Ticket, Empresa, Contacto)),
             # Versión de prueba: fecha de fin, días que quedan y avisos (servicios/plan.py).
             "prueba": _prueba(t),
             # Datos que tiene (si no tiene ninguno, se puede borrar desde aquí: servicios/borrado_empresa.py).
             "contenido": _contenido(db, t.id),
             # Administradores (para cambiarles el correo desde aquí).
             "admins": [(u.id, u.email, bool(u.password_hash or u.ms_oid)) for u in db.execute(
                 select(Usuario).where(Usuario.tenant_id == t.id, Usuario.rol == "admin", Usuario.activo.is_(True)).order_by(Usuario.creado)).scalars()],
             # Administradores invitados que aún no han puesto contraseña (para darles el enlace sin correo).
             "admin_pendiente": db.execute(select(func.count()).select_from(Usuario).where(
                 Usuario.tenant_id == t.id, Usuario.rol == "admin", Usuario.activo.is_(True), Usuario.password_hash.is_(None))).scalar()}
    fijar_tenant(db, None)
    return datos


@router.get("", response_class=HTMLResponse)
def panel(request: Request, a: _Sa = Depends(superadmin)):
    tenants = a.db.execute(select(Tenant).order_by(Tenant.nombre)).scalars().all()
    dominios: dict = {}
    for d in a.db.execute(select(Dominio).order_by(Dominio.host)).scalars():
        dominios.setdefault(d.tenant_id, []).append(d)
    recuentos = {t.id: _recuentos(a.db, t) for t in tenants}
    from app.servicios.dominios import es_automatico, ip_servidor
    return plantillas.respuesta(request, "plataforma/panel.html", {"tenants": tenants, "dominios": dominios, "recuentos": recuentos, "sa": a.sa, "TIPOS_EMPRESA": TIPOS_EMPRESA,
                                                             "plataforma": ajustes().plataforma_host, "ip_servidor": ip_servidor(),
                                                             "es_automatico": es_automatico,
                                                             "con_automatico": {d.tenant_id for ds in dominios.values() for d in ds if es_automatico(d.host)}})


@router.post("/empresas")
async def crear_empresa(request: Request, a: _Sa = Depends(superadmin)):
    f = await request.form()
    nombre = str(f.get("nombre", "")).strip()[:160]
    email = str(f.get("admin_email", "")).strip().lower()
    admin_nombre = str(f.get("admin_nombre", "")).strip()[:120]
    if not nombre or "@" not in email or not admin_nombre:
        return redirigir("/plataforma", request, ("peligro", "Nombre, dirección de acceso, nombre y correo del administrador son obligatorios"))
    # 0.22.0: la empresa nace con su dirección automática «nombre.<base>», verificada y funcionando sin tocar ningún DNS; sus
    # dominios propios (soporte.suempresa.es, clientes.suempresa.es…) los añade después su administrador en Dominios.
    from app.servicios.dominios import direccion_automatica, quedarse
    host, motivo = direccion_automatica(str(f.get("acceso", "")))
    if host is None:
        return redirigir("/plataforma", request, ("peligro", motivo))
    if a.db.execute(select(Dominio.id).where(Dominio.host == host)).first():
        return redirigir("/plataforma", request, ("peligro", f"{host} ya es de otra empresa: elige otro nombre"))
    slug = re.sub(r"[^a-z0-9]+", "-", nombre.lower()).strip("-")[:40] + "-" + token_seguro(3).lower()[:4]
    tipo = str(f.get("tipo", "soporte"))
    t = Tenant(nombre=nombre, slug=slug, plan={}, ajustes={}, datos_legales={}, tipo=tipo if tipo in TIPOS_EMPRESA else "soporte")
    a.db.add(t)
    a.db.flush()
    d = Dominio(tenant_id=t.id, host=host, verificado=False, principal=True, token_verificacion=token_seguro(18))
    a.db.add(d)
    quedarse(a.db, d)
    fijar_tenant(a.db, t.id)
    u = Usuario(tenant_id=t.id, email=email, nombre=admin_nombre, rol="admin")
    a.db.add(u)
    a.db.flush()
    prueba_txt = ""
    dias = str(f.get("prueba_dias", "")).strip()
    if dias.isdigit() and 1 <= int(dias) <= 365:
        from app.servicios import plan as plansvc, tiempo
        fin = tiempo.hoy_local(t) + timedelta(days=int(dias))
        plansvc.poner_prueba(t, fin, plansvc.leer_avisos(str(f.get("prueba_avisos", "7, 1"))), str(f.get("prueba_texto", "")))
        prueba_txt = f" Versión de prueba hasta el {fin:%d/%m/%Y}: ese día se desactiva sola."
    from app.rutas.acceso import crear_token_acceso, enviar_invitacion
    enviar_invitacion(a.db, t, u)
    # Una empresa recién creada no tiene buzón: la invitación sale por el correo de la plataforma (SMTP_* del .env) y, si no
    # está configurado, no sale. Antes se decía «invitación enviada» igualmente (caso real 20/10/2026); ahora sale siempre el
    # enlace para pasárselo y se dice la verdad sobre el correo.
    enlace = f"https://{host}/invitacion/{crear_token_acceso(a.db, t, u, 'invitacion', 72)}"
    fijar_tenant(a.db, None)
    auditar_plataforma(a.db, a.sa.id, "empresa_creada", a.ip, empresa=nombre, dominio=host, tipo=t.tipo,
                       prueba=(t.plan or {}).get("prueba", {}).get("fin", ""))
    a.db.commit()
    conf = ajustes()
    smtp = bool(conf.smtp_host and conf.smtp_remitente)
    correo = (f"También se le ha enviado por correo a {email}." if smtp else
              "El correo NO se ha enviado: el servidor no tiene configurado el correo de la plataforma (SMTP en .env). Pásale este enlace.")
    return plantillas.respuesta(request, "plataforma/enlace.html", {
        "t": t, "enlaces": [(u, enlace)], "sa": a.sa,
        "aviso": ("ok" if smtp else "aviso", f"Empresa creada. Entra por https://{host}; sus dominios propios los añade su "
                                             f"administrador en Dominios.{prueba_txt} {correo}")})


@router.post("/empresas/{tid}")
async def cambiar_empresa(tid: str, request: Request, a: _Sa = Depends(superadmin)):
    t = a.db.get(Tenant, uuid.UUID(tid)) if re.fullmatch(r"[0-9a-f-]{36}", tid) else None
    if t is None:
        raise HTTPException(404)
    f = await request.form()
    accion = str(f.get("accion", ""))
    if accion == "activo":
        t.activo = not t.activo
        auditar_plataforma(a.db, a.sa.id, "empresa_" + ("activada" if t.activo else "desactivada"), a.ip, empresa=t.nombre)
        from app.servicios import plan as plansvc, tiempo
        quedan = plansvc.quedan_dias(t, tiempo.hoy_local(t))
        if t.activo and quedan is not None and quedan <= 0:
            plansvc.poner_prueba(t, None, [], "")
            auditar_plataforma(a.db, a.sa.id, "prueba_quitada", a.ip, empresa=t.nombre, motivo="reactivada tras terminar la prueba")
            a.db.commit()
            return redirigir("/plataforma", request, ("ok", f"{t.nombre} reactivada. Su prueba había terminado: ya no tiene fecha de fin "
                                                      "(si es otra prueba, ponle una nueva)."))
    elif accion == "plan":
        def lim(campo):
            v = str(f.get(campo, "")).strip()
            return int(v) if v.isdigit() and int(v) > 0 else None
        prueba_actual = (t.plan or {}).get("prueba")
        t.plan = {k: v for k, v in {"nombre": str(f.get("plan_nombre", "")).strip()[:40] or None, "max_tecnicos": lim("max_tecnicos"),
                                    "max_empresas": lim("max_empresas"), "max_adjuntos_mb": lim("max_adjuntos_mb"),
                                    "prueba": prueba_actual}.items() if v}
        auditar_plataforma(a.db, a.sa.id, "plan_cambiado", a.ip, empresa=t.nombre, plan=t.plan)
    elif accion == "prueba":
        from datetime import date

        from app.servicios import plan as plansvc
        if f.get("quitar") == "1":
            plansvc.poner_prueba(t, None, [], "")
            auditar_plataforma(a.db, a.sa.id, "prueba_quitada", a.ip, empresa=t.nombre)
            a.db.commit()
            return redirigir("/plataforma", request, ("ok", f"{t.nombre} ya no está en prueba: sigue sin fecha de fin"))
        try:
            fin = date.fromisoformat(str(f.get("fin", "")))
        except ValueError:
            return redirigir("/plataforma", request, ("peligro", "Elige la fecha de fin de la prueba"))
        avisos_dias = plansvc.leer_avisos(str(f.get("avisos", "")))
        plansvc.poner_prueba(t, fin, avisos_dias, str(f.get("texto", "")))
        auditar_plataforma(a.db, a.sa.id, "prueba_cambiada", a.ip, empresa=t.nombre, fin=fin.isoformat(), avisos=avisos_dias)
        a.db.commit()
        return redirigir("/plataforma", request, ("ok", f"Prueba de {t.nombre} hasta el {fin:%d/%m/%Y}"
                                                  + (f", con avisos {', '.join(map(str, avisos_dias))} días antes" if avisos_dias else ", sin avisos")))
    elif accion == "tipo":
        nuevo = str(f.get("tipo", ""))
        if nuevo not in TIPOS_EMPRESA:
            return redirigir("/plataforma", request, ("peligro", "Tipo no válido"))
        if _recuentos(a.db, t)["con_datos"]:
            return redirigir("/plataforma", request, ("aviso", "El tipo solo se cambia mientras la empresa no tiene tickets, clientes ni contactos"))
        if nuevo != t.tipo:
            auditar_plataforma(a.db, a.sa.id, "tipo_empresa_cambiado", a.ip, empresa=t.nombre, antes=t.tipo, despues=nuevo)
            t.tipo = nuevo
    elif accion == "direccion_automatica":
        from app.servicios.dominios import automatico_de, direccion_automatica, quedarse
        if automatico_de(a.db, t.id):
            return redirigir("/plataforma", request, ("aviso", f"{t.nombre} ya tiene su dirección automática"))
        host, motivo = direccion_automatica(str(f.get("acceso", "")))
        if host is None:
            return redirigir("/plataforma", request, ("peligro", motivo))
        if a.db.execute(select(Dominio.id).where(Dominio.host == host)).first():
            return redirigir("/plataforma", request, ("peligro", f"{host} ya es de otra empresa: elige otro nombre"))
        sin_principal = not a.db.execute(select(Dominio.id).where(Dominio.tenant_id == t.id, Dominio.tipo == "soporte",
                                                                  Dominio.verificado.is_(True), Dominio.principal.is_(True))).first()
        if sin_principal:
            for otro in a.db.execute(select(Dominio).where(Dominio.tenant_id == t.id)).scalars():
                otro.principal = False
        d = Dominio(tenant_id=t.id, host=host, verificado=False, principal=sin_principal, token_verificacion=token_seguro(18))
        a.db.add(d)
        quedarse(a.db, d)
        auditar_plataforma(a.db, a.sa.id, "direccion_automatica", a.ip, empresa=t.nombre, dominio=host)
        a.db.commit()
        return redirigir("/plataforma", request, ("ok", f"{t.nombre} ya entra por https://{host}"))
    elif accion == "cambiar_dominio":
        # Corregir el dominio de una empresa mientras NO está verificado (caso real 20/10/2026: alta con el dominio raíz
        # soporteejemplo.es, que tiene su web en otro alojamiento; sin esto había que borrar la empresa y crearla de nuevo).
        try:
            did = uuid.UUID(str(f.get("dominio")))
        except ValueError:
            raise HTTPException(404) from None
        d = a.db.execute(select(Dominio).where(Dominio.tenant_id == t.id, Dominio.id == did)).scalar_one_or_none()
        if d is None:
            raise HTTPException(404)
        nuevo = str(f.get("host", "")).strip().lower().rstrip(".").removeprefix("https://").removeprefix("http://").split("/")[0]
        from app.servicios.dominios import es_automatico, es_el_servidor, verificado_por_otra
        if d.verificado:
            return redirigir("/plataforma", request, ("aviso", f"{d.host} está verificado: retira antes la verificación para cambiarlo"))
        if not re.fullmatch(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", nuevo):
            return redirigir("/plataforma", request, ("peligro", "Escribe un dominio válido, p. ej. soporte.suempresa.es"))
        if es_el_servidor(nuevo):
            return redirigir("/plataforma", request, ("peligro", _AVISO_SERVIDOR.format(host=nuevo)))
        if es_automatico(nuevo):
            return redirigir("/plataforma", request, ("peligro", "Las direcciones de " + ajustes().plataforma_host
                                                      + " se dan con «Dar dirección automática», no aquí"))
        if nuevo == d.host:
            return redirigir("/plataforma", request, ("aviso", "Es el mismo dominio"))
        if a.db.execute(select(Dominio.id).where(Dominio.tenant_id == t.id, Dominio.host == nuevo)).first():
            return redirigir("/plataforma", request, ("aviso", f"{t.nombre} ya tiene {nuevo} en su lista"))
        if verificado_por_otra(a.db, nuevo, t.id):
            return redirigir("/plataforma", request, ("peligro", "Ese dominio ya está verificado por otra empresa"))
        antes, d.host = d.host, nuevo
        auditar_plataforma(a.db, a.sa.id, "dominio_cambiado", a.ip, empresa=t.nombre, antes=antes, despues=nuevo)
        a.db.commit()
        return redirigir("/plataforma", request, ("ok", f"Dominio de {t.nombre} cambiado: {antes} → {nuevo}."
                                                  + ("" if d.verificado else " Crea su CNAME y pulsa «Comprobar el DNS».")))
    elif accion in ("verificar", "retirar_verificacion"):
        try:
            did = uuid.UUID(str(f.get("dominio")))
        except ValueError:
            raise HTTPException(404) from None
        d = a.db.execute(select(Dominio).where(Dominio.tenant_id == t.id, Dominio.id == did)).scalar_one_or_none()
        if d is None:
            raise HTTPException(404)
        from app.servicios.dominios import diagnostico, es_automatico, quedarse, verificado_por_otra
        if accion == "retirar_verificacion":
            if es_automatico(d.host):
                return redirigir("/plataforma", request, ("aviso", f"{d.host} es su dirección automática: no se retira. "
                                                          "Para que nadie entre, desactiva la empresa."))
            d.verificado = False
            auditar_plataforma(a.db, a.sa.id, "dominio_verificacion_retirada", a.ip, empresa=t.nombre, dominio=d.host)
            a.db.commit()
            return redirigir("/plataforma", request, ("aviso", f"{d.host} ya no está verificado: no se puede entrar por él hasta comprobarlo de nuevo."))
        if verificado_por_otra(a.db, d.host, t.id):
            return redirigir("/plataforma", request, ("peligro", "Ese dominio ya está verificado por otra empresa"))
        # Antes se marcaba sin mirar nada (caso real 19/10/2026: soporteejemplo.es apuntaba a su alojamiento web y quedó
        # verificado). Ahora el DNS tiene que demostrarlo: el TXT de verificación o que el dominio apunte a este servidor
        # (CNAME a la plataforma o la misma IP), algo que solo puede poner quien controla ese DNS.
        diag = diagnostico(d.host, d.token_verificacion, ajustes().plataforma_host)
        if not (diag["verificado"] or diag["apunta"]):
            auditar_plataforma(a.db, a.sa.id, "dominio_no_verificado", a.ip, empresa=t.nombre, dominio=d.host, dns=diag["mensaje"][:500])
            a.db.commit()
            return redirigir("/plataforma", request, ("aviso", f"{d.host} no se ha verificado. Lo que se ve ahora en el DNS público: {diag['mensaje']}."))
        retiradas = quedarse(a.db, d)
        auditar_plataforma(a.db, a.sa.id, "dominio_verificado", a.ip, dominio=d.host, solicitudes_retiradas=retiradas,
                           por="txt" if diag["verificado"] else "apunta")
        a.db.commit()
        return redirigir("/plataforma", request, ("ok", f"{d.host} verificado" + ("." if diag["apunta"] else
                                                   f"; aún no llega a este servidor ({diag['mensaje']}): crea el CNAME para poder entrar.")))
    elif accion == "borrar":
        # Solo una empresa VACÍA (sin datos de clientes, tickets, jornada…) y escribiendo su nombre. Con datos: BORRAR_EMPRESA.bat.
        from app.servicios import borrado_empresa
        if str(f.get("confirmar", "")).strip() != t.nombre:
            return redirigir("/plataforma", request, ("peligro", f"Para borrar escribe el nombre exacto: {t.nombre}"))
        fijar_tenant(a.db, t.id)
        tiene = borrado_empresa.contenido(a.db, t.id)
        if tiene:
            fijar_tenant(a.db, None)
            return redirigir("/plataforma", request, ("aviso", f"{t.nombre} tiene datos ({', '.join(f'{n} {k}' for k, n in tiene.items())}): "
                                                      "solo se puede borrar desde el PC con BORRAR_EMPRESA.bat"))
        nombre, tid_borrar = t.nombre, t.id
        hosts = [d.host for d in a.db.execute(select(Dominio).where(Dominio.tenant_id == tid_borrar)).scalars()]
        a.db.expunge(t)
        filas = borrado_empresa.borrar_filas(a.db, tid_borrar, vacia=True)
        fijar_tenant(a.db, None)
        auditar_plataforma(a.db, a.sa.id, "empresa_borrada", a.ip, empresa=nombre, dominios=hosts, filas=filas, vacia=True)
        a.db.commit()
        borrado_empresa.borrar_archivos(tid_borrar)
        return redirigir("/plataforma", request, ("ok", f"Empresa «{nombre}» borrada con su configuración, sus cuentas y sus dominios"))
    elif accion == "correo_admin":
        # Corregir el correo de un administrador (p. ej. mal escrito al crear la empresa). Si aún no tiene contraseña, se le
        # vuelve a enviar la invitación al correo nuevo y sale el enlace para pasárselo.
        try:
            uid = uuid.UUID(str(f.get("usuario")))
        except ValueError:
            raise HTTPException(404) from None
        nuevo = str(f.get("email", "")).strip().lower()[:254]
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,24}", nuevo):
            return redirigir("/plataforma", request, ("peligro", "Escribe un correo válido"))
        fijar_tenant(a.db, t.id)
        u = a.db.execute(select(Usuario).where(Usuario.tenant_id == t.id, Usuario.id == uid, Usuario.rol == "admin")).scalar_one_or_none()
        if u is None:
            fijar_tenant(a.db, None)
            raise HTTPException(404)
        if a.db.execute(select(Usuario.id).where(Usuario.tenant_id == t.id, Usuario.email == nuevo, Usuario.id != u.id)).first():
            fijar_tenant(a.db, None)
            return redirigir("/plataforma", request, ("peligro", f"{nuevo} ya es de otra persona de {t.nombre}"))
        antes, u.email = u.email, nuevo
        u.sesiones_validas_desde = datetime.now(timezone.utc)
        enlaces = []
        if not u.password_hash and not u.ms_oid:
            from app.rutas.acceso import crear_token_acceso, enviar_invitacion
            from app.servicios.tickets import url_base
            enviar_invitacion(a.db, t, u)
            enlaces = [(u, f"{url_base(a.db, t)}/invitacion/{crear_token_acceso(a.db, t, u, 'invitacion', 72)}")]
        fijar_tenant(a.db, None)
        auditar_plataforma(a.db, a.sa.id, "correo_admin_cambiado", a.ip, empresa=t.nombre, antes=antes, despues=nuevo)
        a.db.commit()
        if enlaces:
            return plantillas.respuesta(request, "plataforma/enlace.html", {"t": t, "enlaces": enlaces, "sa": a.sa})
        return redirigir("/plataforma", request, ("ok", f"Correo del administrador cambiado a {nuevo}: entra con él y su contraseña de siempre"))
    elif accion == "restaurar_admin":
        # Recuperación: una persona del equipo de la empresa vuelve a ser administradora (por ejemplo, si se quitó el
        # rol a sí misma). Solo cambia su rol y su acceso; el superadministrador sigue sin ver el contenido.
        email = str(f.get("email", "")).strip().lower()[:254]
        fijar_tenant(a.db, t.id)
        u = a.db.execute(select(Usuario).where(Usuario.tenant_id == t.id, Usuario.email == email)).scalar_one_or_none()
        if u is None or u.rol not in ROLES_EQUIPO:
            fijar_tenant(a.db, None)
            return redirigir("/plataforma", request, ("peligro", "Ese correo no es de nadie del equipo de " + t.nombre))
        antes = u.rol
        u.rol, u.activo, u.externa_id = "admin", True, None
        u.sesiones_validas_desde = datetime.now(timezone.utc)
        enlaces = []
        if not u.password_hash and not u.ms_oid:
            from app.rutas.acceso import crear_token_acceso
            from app.servicios.tickets import url_base
            enlaces = [(u, f"{url_base(a.db, t)}/invitacion/{crear_token_acceso(a.db, t, u, 'invitacion', 72)}")]
        fijar_tenant(a.db, None)
        auditar_plataforma(a.db, a.sa.id, "administrador_restaurado", a.ip, empresa=t.nombre, usuario=email, antes=antes)
        a.db.commit()
        if enlaces:
            return plantillas.respuesta(request, "plataforma/enlace.html", {"t": t, "enlaces": enlaces, "sa": a.sa})
        return redirigir("/plataforma", request, ("ok", f"{email} vuelve a ser administrador de {t.nombre}: ya puede entrar con su contraseña"))
    elif accion == "invitacion":
        # Sin SMTP la invitación no llega: el superadministrador saca un enlace nuevo (72 h) y se lo pasa al administrador.
        from app.rutas.acceso import crear_token_acceso
        from app.servicios.tickets import url_base
        fijar_tenant(a.db, t.id)
        pendientes = a.db.execute(select(Usuario).where(Usuario.tenant_id == t.id, Usuario.rol == "admin", Usuario.activo.is_(True),
                                                        Usuario.password_hash.is_(None)).order_by(Usuario.creado)).scalars().all()
        base = url_base(a.db, t)
        enlaces = [(u, f"{base}/invitacion/{crear_token_acceso(a.db, t, u, 'invitacion', 72)}") for u in pendientes]
        fijar_tenant(a.db, None)
        for u, _ in enlaces:
            auditar_plataforma(a.db, a.sa.id, "enlace_invitacion", a.ip, empresa=t.nombre, usuario=u.email)
        a.db.commit()
        if not enlaces:
            return redirigir("/plataforma", request, ("info", "No hay administradores pendientes de activar"))
        return plantillas.respuesta(request, "plataforma/enlace.html", {"t": t, "enlaces": enlaces, "sa": a.sa})
    a.db.commit()
    return redirigir("/plataforma", request, ("ok", "Hecho"))


@router.get("/auditoria", response_class=HTMLResponse)
def auditoria(request: Request, a: _Sa = Depends(superadmin)):
    filas = a.db.execute(select(AuditoriaPlataforma).order_by(AuditoriaPlataforma.creado.desc()).limit(300)).scalars().all()
    return plantillas.respuesta(request, "plataforma/auditoria.html", {"filas": filas, "sa": a.sa})
