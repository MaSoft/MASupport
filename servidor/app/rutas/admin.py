"""Administración de la empresa de soporte (solo rol admin)."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import delete, func, or_, select

from app.ajustes_empresa import POR_DEFECTO, todos
from app.contexto import Sesion, requiere
from app.modelos import (
    PRIORIDADES, Auditoria, Buzon, CodigoRecuperacion, ConfigSso, Dominio, Empresa, EmpresaExterna, Grupo, GrupoMiembro, PoliticaSla,
    RespuestaPredefinida, Sede, Usuario, UsuarioSede,
)
from app.permisos import NOMBRES_ROL, ROL_IT_INTERINO, ROLES_2FA_OBLIGATORIO, ROLES_EQUIPO, ROLES_EXTERNOS, ROLES_STAFF, exige_2fa
from app.rutas.acceso import crear_token_acceso, enviar_invitacion
from app.seguridad.cifrado import cifrar, cifrar_json, descifrar_json
from app.seguridad.claves import token_seguro
from app.seguridad.sesiones import verificar_csrf
from app.servicios import adjuntos as adj
from app.servicios.auditoria import auditar
from app.servicios.sla import HORARIO_POR_DEFECTO, OBJETIVOS_POR_DEFECTO
from app.servicios.tickets import url_base
from app import vocabulario
from app.web import plantillas, redirigir

router = APIRouter(prefix="/admin", dependencies=[Depends(verificar_csrf)])
admin = requiere("admin")
DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]


def _uuid(v):
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None


def _ahora():
    return datetime.now(timezone.utc)


@router.get("", response_class=HTMLResponse)
def portada(request: Request, s: Sesion = Depends(admin)):
    cuentas = {
        "usuarios": s.db.execute(select(func.count()).select_from(Usuario).where(Usuario.tenant_id == s.tid, Usuario.rol.in_(ROLES_STAFF), Usuario.activo.is_(True))).scalar(),
        "grupos": s.db.execute(select(func.count()).select_from(Grupo).where(Grupo.tenant_id == s.tid)).scalar(),
        "buzones": s.db.execute(select(func.count()).select_from(Buzon).where(Buzon.tenant_id == s.tid)).scalar(),
        "dominios": s.db.execute(select(func.count()).select_from(Dominio).where(Dominio.tenant_id == s.tid)).scalar(),
    }
    errores = s.db.execute(select(Buzon).where(Buzon.tenant_id == s.tid, Buzon.ultimo_error != "")).scalars().all()
    return plantillas.respuesta(request, "admin/portada.html", {"cuentas": cuentas, "errores_buzon": errores,
                                                                "legal_incompleto": not (s.tenant.datos_legales or {}).get("razon_social")})


# ---- Usuarios del equipo ----------------------------------------------------------------------------------------

@router.get("/usuarios", response_class=HTMLResponse)
def usuarios(request: Request, s: Sesion = Depends(admin)):
    lista = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.rol.in_(ROLES_EQUIPO)).order_by(Usuario.activo.desc(), Usuario.nombre)).scalars().all()
    grupos = s.db.execute(select(Grupo).where(Grupo.tenant_id == s.tid).order_by(Grupo.nombre)).scalars().all()
    externas = s.db.execute(select(EmpresaExterna).where(EmpresaExterna.tenant_id == s.tid).order_by(EmpresaExterna.nombre)).scalars().all()
    externos = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.rol.in_(ROLES_EXTERNOS))
                            .order_by(Usuario.activo.desc(), Usuario.nombre)).scalars().all()
    its = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.rol == ROL_IT_INTERINO)
                       .order_by(Usuario.activo.desc(), Usuario.nombre)).scalars().all()
    empresas = s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid).order_by(Empresa.nombre)).scalars().all()
    from app.servicios import ia as ia_svc
    from app.servicios import sedes as sedes_svc
    con_sedes = vocabulario.sedes_activas(s.tenant)
    return plantillas.respuesta(request, "admin/usuarios.html", {
        # IT interno con sedes (0.23.0): las sedes de cada persona (sin ninguna = todas).
        "con_sedes": con_sedes, "ROLES_CON_SEDE": sedes_svc.ROLES_CON_SEDE,
        "sedes_de": sedes_svc.de_personas(s.db, s.tid) if con_sedes else {},
        "nombres_sede": {x.id: x.nombre for x in s.db.execute(select(Sede).where(Sede.tenant_id == s.tid)).scalars()} if con_sedes else {},
        "ROLES_IA": ia_svc.ROLES_IA, "ia_roles": todos(s.tenant)["ia_roles"],
        "exige_2fa": exige_2fa, "lista": lista, "grupos": grupos, "ROLES": ROLES_EQUIPO, "ROLES_EXTERNOS": ROLES_EXTERNOS, "NOMBRES_ROL": NOMBRES_ROL,
        "activas": [e for e in externas if e.activo], "externas_por_id": {e.id: e for e in externas}, "externos": externos,
        "its": its, "empresas_activas": [e for e in empresas if e.activo], "empresas_por_id": {e.id: e for e in empresas}})


def _cuentas_2fa(s: Sesion) -> list[tuple[str, list[Usuario]]]:
    todas = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.activo.is_(True))
                         .order_by(Usuario.nombre)).scalars().all()
    return [("Equipo", [u for u in todas if u.rol in ROLES_EQUIPO]),
            ("Personal de subcontratas", [u for u in todas if u.rol in ROLES_EXTERNOS]),
            ("IT interino de clientes", [u for u in todas if u.rol == ROL_IT_INTERINO]),
            ("Empleados con acceso al portal" if s.tenant.tipo == "it_interno" else "Clientes con acceso al portal",
             [u for u in todas if u.rol == "cliente"])]


@router.get("/doble-factor", response_class=HTMLResponse)
def doble_factor(request: Request, s: Sesion = Depends(admin)):
    return plantillas.respuesta(request, "admin/doble_factor.html", {
        "secciones": _cuentas_2fa(s), "exige_2fa": exige_2fa, "NOMBRES_ROL": NOMBRES_ROL,
        "por_defecto": ", ".join(NOMBRES_ROL[r] for r in ROLES_2FA_OBLIGATORIO) or "ninguna"})


@router.post("/doble-factor")
async def guardar_doble_factor(request: Request, s: Sesion = Depends(admin)):
    f = await request.form()
    marcadas = {str(x) for x in f.getlist("obligatorio")}
    cambios = []
    for _, cuentas in _cuentas_2fa(s):
        for u in cuentas:
            quiere = str(u.id) in marcadas
            if quiere != exige_2fa(u):
                cambios.append(f"{u.email}:{'si' if quiere else 'no'}")
            # Si coincide con lo de su rol se guarda «según el rol»: un cambio de rol sigue la regla del rol nuevo.
            u.exige_2fa = None if quiere == (u.rol in ROLES_2FA_OBLIGATORIO) else quiere
    if cambios:
        auditar(s, "doble_factor_obligatorio", "empresa", s.tid, cambios=cambios[:200])
    s.db.commit()
    return redirigir("/admin/doble-factor", request, ("ok", f"Guardado ({len(cambios)} cambio{'s' if len(cambios) != 1 else ''})"))


@router.post("/doble-factor/{uid}/quitar")
def quitar_doble_factor(uid: str, request: Request, s: Sesion = Depends(admin)):
    """Desactiva el doble factor ya configurado de cualquier cuenta de la empresa (equipo, subcontratas, IT interino o
    cliente): desmarcar «Obligatorio» no lo quita, y la web y la app lo siguen pidiendo mientras esté configurado.
    Si la cuenta lo tiene obligatorio, tendrá que volver a activarlo al entrar. Cierra sus sesiones."""
    u = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.id == _uuid(uid))).scalar_one_or_none()
    if u is None:
        raise HTTPException(404, "Usuario no encontrado")
    if u.totp_activo:
        u.totp_activo, u.totp_secreto = False, None
        u.sesiones_validas_desde = _ahora()
        s.db.execute(delete(CodigoRecuperacion).where(CodigoRecuperacion.usuario_id == u.id))
        auditar(s, "doble_factor_quitado_por_admin", "usuario", u.id)
        s.db.commit()
    aviso = " Lo tiene obligatorio: lo activará de nuevo al entrar." if exige_2fa(u) else ""
    return redirigir("/admin/doble-factor", request, ("ok", f"Doble factor quitado a {u.nombre}.{aviso}"))


@router.post("/usuarios/nuevo")
async def invitar(request: Request, s: Sesion = Depends(admin)):
    f = await request.form()
    nombre, email, rol = str(f.get("nombre", "")).strip()[:120], str(f.get("email", "")).strip().lower()[:254], str(f.get("rol", "tecnico"))
    if not nombre or "@" not in email or rol not in ROLES_EQUIPO + ROLES_EXTERNOS + (ROL_IT_INTERINO,):
        return redirigir("/admin/usuarios", request, ("peligro", "Nombre, correo y rol son obligatorios"))
    externa = empresa = None
    if rol == ROL_IT_INTERINO and s.tenant.tipo == "it_interno":
        # En una empresa de IT interno el IT ES el equipo: no hay «IT interino del cliente».
        return redirigir("/admin/usuarios", request, ("peligro", "Rol no válido"))
    if rol == ROL_IT_INTERINO:
        # El IT propio de UNA empresa cliente: ve sus tickets y su inventario y solo añade notas.
        empresa = s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, Empresa.id == _uuid(f.get("empresa")),
                                                     Empresa.activo.is_(True))).scalar_one_or_none()
        if empresa is None:
            return redirigir("/admin/usuarios", request, ("peligro", "Elige la empresa cliente de la que es el IT"))
    if rol in ROLES_EXTERNOS:
        # Personal de subcontrata: siempre ligado a una subcontrata activa (un autónomo es su propio responsable).
        externa = s.db.execute(select(EmpresaExterna).where(EmpresaExterna.tenant_id == s.tid, EmpresaExterna.id == _uuid(f.get("externa")),
                                                            EmpresaExterna.activo.is_(True))).scalar_one_or_none()
        if externa is None:
            return redirigir("/admin/usuarios", request, ("peligro", "Elige la subcontrata de esa persona"))
        if externa.tipo == "autonomo":
            rol = "externo_responsable"
    from app.servicios import plan
    if rol in ROLES_STAFF:
        try:
            plan.comprobar_equipo(s.db, s.tenant)
        except plan.LimitePlan as e:
            return redirigir("/admin/usuarios", request, ("aviso", str(e)))
    if s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.email == email)).scalar_one_or_none():
        return redirigir("/admin/usuarios", request, ("peligro", "Ese correo ya tiene usuario"))
    u = Usuario(tenant_id=s.tid, email=email, nombre=nombre, rol=rol, externa_id=externa.id if externa else None,
                empresa_id=empresa.id if empresa else None)
    if empresa:
        u.registra_jornada = False  # no es personal propio: no ficha
    s.db.add(u)
    s.db.flush()
    enviar_invitacion(s.db, s.tenant, u)
    if empresa:
        auditar(s, "usuario_it_interino_creado", "usuario", u.id, email=email, empresa=empresa.nombre)
    elif externa:
        auditar(s, "usuario_externo_creado", "usuario", u.id, rol=rol, externa=externa.nombre)
    else:
        auditar(s, "usuario_invitado", "usuario", u.id, rol=rol, email=email)
    s.db.commit()
    return redirigir("/admin/usuarios", request, ("ok", f"Invitación enviada a {email}"))


def _usuario(s: Sesion, uid: str) -> Usuario:
    u = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.id == _uuid(uid),
                                           Usuario.rol.in_(ROLES_EQUIPO + (ROL_IT_INTERINO,)))).scalar_one_or_none()
    if u is None:
        raise HTTPException(404, "Usuario no encontrado")
    return u


# Lo que se puede hacer con una cuenta de IT interino: su rol y su empresa no cambian (se da de baja y se invita de nuevo).
ACCIONES_IT_INTERINO = ("activo", "reiniciar_2fa", "reenviar")


def _quedan_admins(s: Sesion, excepto: Usuario) -> bool:
    """¿Queda otro administrador que pueda entrar de verdad? Un invitado que aún no ha puesto contraseña (ni entra con
    Microsoft) no cuenta: si se quitara al último que entra, la empresa se quedaría sin nadie que la administre."""
    return s.db.execute(select(func.count()).select_from(Usuario).where(
        Usuario.tenant_id == s.tid, Usuario.rol == "admin", Usuario.activo.is_(True), Usuario.id != excepto.id,
        or_(Usuario.password_hash.is_not(None), Usuario.ms_oid.is_not(None)))).scalar() > 0


@router.post("/usuarios/{uid}")
async def cambiar_usuario(uid: str, request: Request, s: Sesion = Depends(admin)):
    u = _usuario(s, uid)
    f = await request.form()
    accion = str(f.get("accion", ""))
    if u.rol == ROL_IT_INTERINO and accion not in ACCIONES_IT_INTERINO:
        return redirigir("/admin/usuarios", request, ("aviso", "Eso no se puede cambiar en una cuenta de IT interino"))
    if accion == "rol":
        rol = str(f.get("rol", ""))
        if rol not in ROLES_EQUIPO:
            return redirigir("/admin/usuarios", request, ("peligro", "Rol no válido"))
        if u.id == s.uid and rol != u.rol:
            return redirigir("/admin/usuarios", request, ("aviso", "No puedes cambiar tu propio rol: tiene que hacerlo otro administrador"))
        if u.rol == "admin" and rol != "admin" and not _quedan_admins(s, u):
            return redirigir("/admin/usuarios", request, ("aviso", "Tiene que quedar al menos un administrador"))
        if rol in ROLES_STAFF and u.rol not in ROLES_STAFF and u.activo:
            from app.servicios import plan
            try:
                plan.comprobar_equipo(s.db, s.tenant)
            except plan.LimitePlan as e:
                return redirigir("/admin/usuarios", request, ("aviso", str(e)))
        auditar(s, "rol_cambiado", "usuario", u.id, antes=u.rol, despues=rol)
        u.rol = rol
        u.sesiones_validas_desde = _ahora()
    elif accion == "activo":
        if u.id == s.uid:
            return redirigir("/admin/usuarios", request, ("aviso", "No puedes darte de baja a ti mismo"))
        if u.activo and u.rol == "admin" and not _quedan_admins(s, u):
            return redirigir("/admin/usuarios", request, ("aviso", "Tiene que quedar al menos un administrador"))
        if not u.activo and u.rol in ROLES_STAFF:
            from app.servicios import plan
            try:
                plan.comprobar_equipo(s.db, s.tenant)
            except plan.LimitePlan as e:
                return redirigir("/admin/usuarios", request, ("aviso", str(e)))
        u.activo = not u.activo
        u.sesiones_validas_desde = _ahora()
        auditar(s, "usuario_" + ("alta" if u.activo else "baja"), "usuario", u.id)
    elif accion == "ia":
        valor = str(f.get("ia", ""))
        if valor not in ("", "si", "no"):
            return redirigir("/admin/usuarios", request, ("peligro", "Opción no válida"))
        auditar(s, "ia_permiso_cambiado", "usuario", u.id, antes=u.ia or "rol", despues=valor or "rol")
        u.ia = valor or None
    elif accion == "jornada":
        u.registra_jornada = not u.registra_jornada
        auditar(s, "registro_jornada_" + ("activado" if u.registra_jornada else "desactivado"), "usuario", u.id)
    elif accion == "reiniciar_2fa":
        u.totp_activo, u.totp_secreto = False, None
        u.sesiones_validas_desde = _ahora()
        s.db.execute(delete(CodigoRecuperacion).where(CodigoRecuperacion.usuario_id == u.id))
        auditar(s, "doble_factor_reiniciado_por_admin", "usuario", u.id)
    elif accion == "reenviar":
        enviar_invitacion(s.db, s.tenant, u)
        auditar(s, "invitacion_reenviada", "usuario", u.id)
    elif accion == "grupos":
        ids = {_uuid(g) for g in f.getlist("grupos")} - {None}
        supervisa = {_uuid(g) for g in f.getlist("supervisa")} - {None}
        s.db.execute(delete(GrupoMiembro).where(GrupoMiembro.tenant_id == s.tid, GrupoMiembro.usuario_id == u.id))
        for gid in ids:
            if s.db.get(Grupo, gid) is not None:
                s.db.add(GrupoMiembro(tenant_id=s.tid, grupo_id=gid, usuario_id=u.id, supervisa=gid in supervisa))
        auditar(s, "grupos_cambiados", "usuario", u.id)
    elif accion == "boveda":
        if s.tenant.tipo != "it_interno" or u.rol not in ROLES_STAFF or u.rol == "admin":
            return redirigir("/admin/usuarios", request, ("aviso", "Eso no se puede cambiar en esta cuenta"))
        u.acceso_boveda = not u.acceso_boveda
        auditar(s, "boveda_acceso_" + ("dado" if u.acceso_boveda else "quitado"), "usuario", u.id)
    elif accion == "sedes":
        # IT interno con sedes (0.23.0): lo que ve esta persona. Ninguna marcada = todas. El administrador, siempre todas.
        from app.servicios import sedes as sedes_svc
        if not vocabulario.sedes_activas(s.tenant) or u.rol not in sedes_svc.ROLES_CON_SEDE:
            return redirigir("/admin/usuarios", request, ("aviso", "A esta persona no se le asignan sedes: ve todas"))
        validas = {x.id for x in s.db.execute(select(Sede).where(Sede.tenant_id == s.tid)).scalars()}
        elegidas = ({_uuid(x) for x in f.getlist("sedes")} - {None}) & validas
        antes = set(sedes_svc.de_usuario(s.db, s.tid, u.id))
        s.db.execute(delete(UsuarioSede).where(UsuarioSede.tenant_id == s.tid, UsuarioSede.usuario_id == u.id))
        for sid in elegidas:
            s.db.add(UsuarioSede(tenant_id=s.tid, usuario_id=u.id, sede_id=sid))
        auditar(s, "sedes_cambiadas", "usuario", u.id, antes=sorted(str(x) for x in antes), despues=sorted(str(x) for x in elegidas))
    s.db.commit()
    return redirigir("/admin/usuarios", request, ("ok", "Hecho"))


@router.post("/enlace/{uid}", response_class=HTMLResponse)
def enlace_invitacion(uid: str, request: Request, s: Sesion = Depends(requiere("admin", "coordinador"))):
    """Enlace de invitación para copiarlo a mano (sin buzón de envío ni SMTP la invitación por correo no llega).
    Al personal propio solo lo invita el administrador; clientes y subcontratas, también el coordinador."""
    u = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.id == _uuid(uid))).scalar_one_or_none()
    if u is None:
        raise HTTPException(404, "Usuario no encontrado")
    volver = urlsplit(request.headers.get("referer") or "").path or "/"  # solo la ruta: nunca a otro sitio
    if u.password_hash or not u.activo:
        return redirigir(volver, request, ("info", "Esa persona ya tiene acceso o está de baja"))
    if u.rol in ROLES_EQUIPO + (ROL_IT_INTERINO,) and s.rol != "admin":
        raise HTTPException(403, "Solo el administrador invita al equipo")
    from app.servicios.dominios import para_rol
    enlace = f"{url_base(s.db, s.tenant, para_rol(u.rol))}/invitacion/{crear_token_acceso(s.db, s.tenant, u, 'invitacion', 72)}"
    auditar(s, "enlace_invitacion", "usuario", u.id)
    s.db.commit()
    return plantillas.respuesta(request, "acceso/enlace_invitacion.html", {"u": u, "enlace": enlace, "volver": volver})


@router.get("/usuarios/{uid}/sedes", response_class=HTMLResponse)
def sedes_de_usuario(uid: str, request: Request, s: Sesion = Depends(admin)):
    from app.servicios import sedes as sedes_svc
    u = _usuario(s, uid)
    if not vocabulario.sedes_activas(s.tenant):
        raise HTTPException(404)
    lista = s.db.execute(select(Sede).where(Sede.tenant_id == s.tid).order_by(Sede.activa.desc(), Sede.nombre)).scalars().all()
    return plantillas.respuesta(request, "admin/_sedes_usuario.html", {"u": u, "sedes": lista, "marcadas": set(sedes_svc.de_usuario(s.db, s.tid, u.id))})


@router.get("/usuarios/{uid}/grupos", response_class=HTMLResponse)
def grupos_de_usuario(uid: str, request: Request, s: Sesion = Depends(admin)):
    u = _usuario(s, uid)
    grupos = s.db.execute(select(Grupo).where(Grupo.tenant_id == s.tid).order_by(Grupo.nombre)).scalars().all()
    miembros = {m.grupo_id: m for m in s.db.execute(select(GrupoMiembro).where(GrupoMiembro.usuario_id == u.id)).scalars()}
    return plantillas.respuesta(request, "admin/_grupos_usuario.html", {"u": u, "grupos": grupos, "miembros": miembros})


# ---- Grupos -------------------------------------------------------------------------------------------------------

@router.get("/grupos", response_class=HTMLResponse)
def grupos(request: Request, s: Sesion = Depends(admin)):
    lista = s.db.execute(select(Grupo).where(Grupo.tenant_id == s.tid).order_by(Grupo.nombre)).scalars().all()
    miembros = dict(s.db.execute(select(GrupoMiembro.grupo_id, func.count()).where(GrupoMiembro.tenant_id == s.tid).group_by(GrupoMiembro.grupo_id)).all())
    return plantillas.respuesta(request, "admin/grupos.html", {"lista": lista, "miembros": miembros})


@router.post("/grupos")
async def guardar_grupo(request: Request, s: Sesion = Depends(admin)):
    f = await request.form()
    nombre = str(f.get("nombre", "")).strip()[:80]
    reparto = str(f.get("reparto", "manual"))
    if reparto not in ("manual", "turnos", "carga"):
        reparto = "manual"
    gid = _uuid(f.get("id"))
    if gid:
        g = s.db.execute(select(Grupo).where(Grupo.tenant_id == s.tid, Grupo.id == gid)).scalar_one_or_none()
        if g is None:
            raise HTTPException(404)
        if f.get("borrar") == "1":
            s.db.delete(g)
            auditar(s, "grupo_borrado", "grupo", gid)
            s.db.commit()
            return redirigir("/admin/grupos", request, ("ok", "Grupo quitado"))
    else:
        g = Grupo(tenant_id=s.tid, nombre="")
        s.db.add(g)
    if not nombre:
        return redirigir("/admin/grupos", request, ("peligro", "Escribe el nombre"))
    g.nombre, g.reparto = nombre, reparto
    auditar(s, "grupo_guardado", "grupo", g.id, nombre=nombre, reparto=reparto)
    s.db.commit()
    return redirigir("/admin/grupos", request, ("ok", "Grupo guardado"))


# ---- Plazos (SLA) -----------------------------------------------------------------------------------------------

@router.get("/sla", response_class=HTMLResponse)
def sla(request: Request, editar: str = "", s: Sesion = Depends(admin)):
    lista = s.db.execute(select(PoliticaSla).where(PoliticaSla.tenant_id == s.tid).order_by(PoliticaSla.nombre)).scalars().all()
    actual = next((p for p in lista if str(p.id) == editar), None)
    return plantillas.respuesta(request, "admin/sla.html", {"lista": lista, "p": actual, "DIAS": DIAS, "OBJ": OBJETIVOS_POR_DEFECTO,
                                                            "HOR": HORARIO_POR_DEFECTO, "nueva": editar == "nueva"})


@router.post("/sla")
async def guardar_sla(request: Request, s: Sesion = Depends(admin)):
    f = await request.form()
    pid = _uuid(f.get("id"))
    p = s.db.execute(select(PoliticaSla).where(PoliticaSla.tenant_id == s.tid, PoliticaSla.id == pid)).scalar_one_or_none() if pid else None
    if p is None:
        p = PoliticaSla(tenant_id=s.tid, nombre="")
        s.db.add(p)
    p.nombre = str(f.get("nombre", "")).strip()[:80] or "Plazos"
    objetivos = {}
    for pr in PRIORIDADES:
        def _min(campo):
            try:
                horas = float(str(f.get(f"{pr}_{campo}", "0")).replace(",", "."))
            except ValueError:
                horas = 0
            return max(5, int(round(horas * 60))) if horas > 0 else OBJETIVOS_POR_DEFECTO[pr][campo]
        objetivos[pr] = {"respuesta": _min("respuesta"), "resolucion": _min("resolucion")}
    p.objetivos = objetivos
    p.horario = {"dias": sorted({int(d) for d in f.getlist("dias") if str(d).isdigit() and 0 <= int(d) <= 6}),
                 "inicio": str(f.get("inicio", "08:00"))[:5], "fin": str(f.get("fin", "18:00"))[:5]}
    p.veinticuatro_siete = f.get("veinticuatro_siete") == "1"
    p.festivos = str(f.get("festivos", ""))[:5000]
    if f.get("por_defecto") == "1":
        for otra in s.db.execute(select(PoliticaSla).where(PoliticaSla.tenant_id == s.tid)).scalars():
            otra.por_defecto = False
        p.por_defecto = True
    auditar(s, "sla_guardado", "sla", p.id, nombre=p.nombre)
    s.db.commit()
    return redirigir("/admin/sla", request, ("ok", "Plazos guardados (se aplican a los tickets nuevos)"))


# ---- Buzones de correo ------------------------------------------------------------------------------------------

@router.get("/correo", response_class=HTMLResponse)
def correo(request: Request, s: Sesion = Depends(admin)):
    lista = s.db.execute(select(Buzon).where(Buzon.tenant_id == s.tid).order_by(Buzon.nombre)).scalars().all()
    grupos = s.db.execute(select(Grupo).where(Grupo.tenant_id == s.tid).order_by(Grupo.nombre)).scalars().all()
    configs = {b.id: {k: v for k, v in descifrar_json(b.config_cifrada, "buzon").items() if "clave" not in k and "secret" not in k} for b in lista}
    c = s.db.execute(select(ConfigSso).where(ConfigSso.tenant_id == s.tid)).scalar_one_or_none()
    return plantillas.respuesta(request, "admin/correo.html", {"lista": lista, "grupos": grupos, "configs": configs, "c": c,
                                                               "redirect": f"{url_base(s.db, s.tenant)}/login/microsoft/vuelta",
                                                               "redirect_usuarios": _redirect_usuarios(s)})


@router.post("/correo")
async def guardar_buzon(request: Request, s: Sesion = Depends(admin)):
    f = await request.form()
    bid = _uuid(f.get("id"))
    b = s.db.execute(select(Buzon).where(Buzon.tenant_id == s.tid, Buzon.id == bid)).scalar_one_or_none() if bid else None
    if b is not None and f.get("borrar") == "1":
        s.db.delete(b)
        auditar(s, "buzon_borrado", "buzon", bid)
        s.db.commit()
        return redirigir("/admin/correo", request, ("ok", "Buzón quitado"))
    tipo = "m365" if f.get("tipo") == "m365" else "imap"
    direccion = str(f.get("direccion", "")).strip().lower()[:254]
    if "@" not in direccion:
        return redirigir("/admin/correo", request, ("peligro", "Escribe la dirección del buzón"))
    anterior = descifrar_json(b.config_cifrada, "buzon") if b else {}
    if tipo == "m365" and f.get("cuenta") != "propia":
        # La cuenta de Microsoft 365 de la empresa (la de «Entrar con Microsoft»): no se repiten las credenciales.
        from app.servicios.buzones import cuenta_empresa
        if not cuenta_empresa(s.db, s.tid):
            return redirigir("/admin/correo", request, ("peligro", "Configura antes la cuenta de Microsoft 365 de la empresa (arriba) o elige «Otra cuenta»"))
        cfg = {"usar_cuenta_empresa": True}
    elif tipo == "m365":
        cfg = {"entra_tenant_id": str(f.get("entra_tenant_id", "")).strip(), "client_id": str(f.get("client_id", "")).strip(),
               "client_secret": str(f.get("client_secret", "")).strip() or anterior.get("client_secret", "")}
        if not cfg["entra_tenant_id"] or not cfg["client_id"] or not cfg["client_secret"]:
            return redirigir("/admin/correo", request, ("peligro", "Escribe el inquilino, la aplicación y el secreto de esa cuenta de Microsoft 365"))
    else:
        def num(campo, defecto):
            try:
                return int(str(f.get(campo, defecto)))
            except ValueError:
                return defecto
        cfg = {"imap_host": str(f.get("imap_host", "")).strip(), "imap_puerto": num("imap_puerto", 993),
               "usuario": str(f.get("usuario", "")).strip() or direccion, "clave": str(f.get("clave", "")) or anterior.get("clave", ""),
               "carpeta": str(f.get("carpeta", "INBOX")).strip() or "INBOX", "smtp_host": str(f.get("smtp_host", "")).strip(),
               "smtp_puerto": num("smtp_puerto", 587), "smtp_seguridad": str(f.get("smtp_seguridad", "starttls"))}
    if b is None:
        b = Buzon(tenant_id=s.tid, nombre="", direccion=direccion, tipo=tipo)
        s.db.add(b)
    b.nombre = str(f.get("nombre", "")).strip()[:80] or direccion
    b.direccion, b.tipo = direccion, tipo
    b.config_cifrada = cifrar_json(cfg, "buzon")
    b.grupo_id = _uuid(f.get("grupo_id")) if _uuid(f.get("grupo_id")) and s.db.get(Grupo, _uuid(f.get("grupo_id"))) else None
    b.activo = f.get("activo") == "1"
    b.para_envio = f.get("para_envio") == "1"
    b.ultimo_error = ""
    auditar(s, "buzon_guardado", "buzon", b.id, direccion=direccion, tipo=tipo)
    s.db.commit()
    return redirigir("/admin/correo", request, ("ok", "Buzón guardado. Pulsa «Probar» para comprobar la conexión."))


@router.post("/correo/{bid}/probar")
def probar_buzon(bid: str, request: Request, s: Sesion = Depends(admin)):
    b = s.db.execute(select(Buzon).where(Buzon.tenant_id == s.tid, Buzon.id == _uuid(bid))).scalar_one_or_none()
    if b is None:
        raise HTTPException(404)
    from app.servicios.buzones import config_buzon
    cfg = config_buzon(s.db, b)
    try:
        if b.tipo == "m365":
            from app.servicios import graph
            graph.probar(cfg, b.direccion)
        else:
            from app.servicios.correo_entrante import probar_imap
            probar_imap(cfg)
        b.ultimo_error = ""
        aviso = ("ok", "Conexión correcta")
    except Exception as e:  # noqa: BLE001
        b.ultimo_error = str(e)[:500]
        aviso = ("peligro", f"No conecta: {e}")
    s.db.commit()
    return redirigir("/admin/correo", request, aviso)


# ---- Microsoft (Entra ID) -----------------------------------------------------------------------------------------

@router.get("/microsoft", response_class=HTMLResponse)
def microsoft(request: Request, s: Sesion = Depends(admin)):
    """Antes pestaña propia: ahora está en «Correo y Microsoft 365»."""
    return redirigir("/admin/correo#microsoft", request)


@router.post("/organizacion/{que}")
def importar_organizacion(que: str, request: Request, s: Sesion = Depends(admin)):
    """IT interno: empleados (Entra ID) o equipos (Intune) de toda la empresa con su cuenta de Microsoft 365."""
    from app.servicios import organizacion
    if s.tenant.tipo != "it_interno" or que not in ("empleados", "equipos"):
        raise HTTPException(404)
    try:
        c = organizacion.importar_empleados(s.db, s.tenant, s.usuario) if que == "empleados" else organizacion.importar_equipos(s.db, s.tenant, s.usuario)
    except organizacion.ErrorOrganizacion as e:
        s.db.rollback()
        return redirigir("/admin/correo#organizacion", request, ("peligro", str(e)))
    auditar(s, f"m365_importados_{que}", "empresa", s.tid, **c)
    s.db.commit()
    texto = (f"Empleados: {c['nuevos']} nuevos y {c['actualizados']} actualizados ({c['departamentos']} departamentos nuevos)" if que == "empleados"
             else f"Equipos: {c['nuevos']} nuevos y {c['actualizados']} actualizados")
    return redirigir("/admin/correo#organizacion", request, ("ok", texto))


@router.post("/microsoft")
async def guardar_microsoft(request: Request, s: Sesion = Depends(admin)):
    f = await request.form()
    c = s.db.execute(select(ConfigSso).where(ConfigSso.tenant_id == s.tid)).scalar_one_or_none()
    secreto = str(f.get("secreto", "")).strip()
    if c is None:
        if not secreto:
            return redirigir("/admin/correo#microsoft", request, ("peligro", "Falta el secreto de la aplicación"))
        c = ConfigSso(tenant_id=s.tid, entra_tenant_id="", client_id="", secreto_cifrado="")
        s.db.add(c)
    c.entra_tenant_id = str(f.get("entra_tenant_id", "")).strip()[:64]
    c.client_id = str(f.get("client_id", "")).strip()[:64]
    if secreto:
        c.secreto_cifrado = cifrar(secreto, "entra")
    c.activo = f.get("activo") == "1"
    auditar(s, "microsoft_configurado", "sso", c.id, activo=c.activo)
    s.db.commit()
    return redirigir("/admin/correo#microsoft", request, ("ok", "Cuenta de Microsoft 365 guardada"))


# ---- Respuestas predefinidas -------------------------------------------------------------------------------------

@router.get("/respuestas", response_class=HTMLResponse)
def respuestas(request: Request, s: Sesion = Depends(admin)):
    lista = s.db.execute(select(RespuestaPredefinida).where(RespuestaPredefinida.tenant_id == s.tid).order_by(RespuestaPredefinida.titulo)).scalars().all()
    return plantillas.respuesta(request, "admin/respuestas.html", {"lista": lista})


@router.post("/respuestas")
async def guardar_respuesta(request: Request, s: Sesion = Depends(admin)):
    f = await request.form()
    rid = _uuid(f.get("id"))
    r = s.db.execute(select(RespuestaPredefinida).where(RespuestaPredefinida.tenant_id == s.tid, RespuestaPredefinida.id == rid)).scalar_one_or_none() if rid else None
    if r is not None and f.get("borrar") == "1":
        s.db.delete(r)
        s.db.commit()
        return redirigir("/admin/respuestas", request, ("ok", "Quitada"))
    titulo, cuerpo = str(f.get("titulo", "")).strip()[:120], str(f.get("cuerpo", "")).strip()[:10000]
    if not titulo or not cuerpo:
        return redirigir("/admin/respuestas", request, ("peligro", "Título y texto son obligatorios"))
    if r is None:
        r = RespuestaPredefinida(tenant_id=s.tid, titulo="", cuerpo="", creado_por_id=s.uid)
        s.db.add(r)
    r.titulo, r.cuerpo, r.compartida = titulo, cuerpo, True
    s.db.commit()
    return redirigir("/admin/respuestas", request, ("ok", "Guardada"))


# ---- Ajustes ---------------------------------------------------------------------------------------------------------

@router.get("/ajustes", response_class=HTMLResponse)
def ajustes_ver(request: Request, s: Sesion = Depends(admin)):
    from app.servicios import ia as ia_svc
    from app.servicios.documentacion import GRUPOS as GRUPOS_DOC
    from app.servicios import numeracion
    return plantillas.respuesta(request, "admin/ajustes.html", {"a": todos(s.tenant), "DIAS": DIAS, "IA_PROVEEDORES": ia_svc.PROVEEDORES,
                                                               "ROLES_IA": ia_svc.ROLES_IA,
                                                               "ia_usos": ia_svc.usos_mes(s.db, s.tid), "GRUPOS_DOC": GRUPOS_DOC,
                                                               "num": numeracion.config(s.tenant), "num_resumen": numeracion.resumen(s.db, s.tenant)})


@router.post("/numeracion")
async def numeracion_aplicar(request: Request, s: Sesion = Depends(admin)):
    """Formato y comienzo de los tickets: una sola vez; renumera los existentes (servicios/numeracion.py)."""
    from app.servicios import numeracion
    f = await request.form()
    if f.get("entiendo") != "1":
        return redirigir("/admin/ajustes#numeracion", request, ("peligro", "Marca la casilla para confirmar que solo se puede elegir una vez."))
    try:
        hecho = numeracion.aplicar(s.db, s.tenant, str(f.get("prefijo", "")), f.get("digitos", ""), f.get("inicio", ""), s.usuario.nombre)
    except numeracion.ErrorNumeracion as e:
        s.db.rollback()
        return redirigir("/admin/ajustes#numeracion", request, ("peligro", str(e)))
    auditar(s, "numeracion_tickets", "tenant", s.tid, **hecho)
    s.db.commit()
    ejemplo = numeracion.formatear(hecho["inicio"], hecho["prefijo"], hecho["digitos"])
    return redirigir("/admin/ajustes#numeracion", request,
                     ("ok", f"Numeración aplicada: {hecho['tickets']} tickets renumerados; el primero es ahora {ejemplo}." if hecho["tickets"]
                      else f"Numeración aplicada: el primer ticket será el {ejemplo}."))


@router.post("/ia/probar")
def ia_probar(request: Request, s: Sesion = Depends(admin)):
    from app.servicios import ia as ia_svc
    try:
        texto = ia_svc.probar(s.db, s.tenant, s.usuario)
        aviso = ("ok", f"IA: {texto} ({ia_svc.PROVEEDORES[ia_svc.configuracion(s.tenant)['proveedor']]}).")
    except ia_svc.ErrorIA as e:
        aviso = ("peligro", str(e))
    s.db.commit()
    return redirigir("/admin/ajustes#ia", request, aviso)


@router.post("/ajustes")
async def ajustes_guardar(request: Request, s: Sesion = Depends(admin)):
    f = await request.form()
    a = dict(s.tenant.ajustes or {})

    def num(campo, minimo, maximo):
        try:
            return max(minimo, min(maximo, int(str(f.get(campo, POR_DEFECTO.get(campo, minimo))))))
        except ValueError:
            return POR_DEFECTO.get(campo, minimo)

    for campo in ("prioridad_portal", "prioridad_correo", "prioridad_telefono"):
        valor = str(f.get(campo, ""))
        if valor in PRIORIDADES:
            a[campo] = valor
    a["cierre_auto_dias"] = num("cierre_auto_dias", 0, 60)
    a["minimo_facturable"] = num("minimo_facturable", 0, 240)
    a["redondeo_minutos"] = num("redondeo_minutos", 0, 120)
    a["aviso_cronometro_horas"] = num("aviso_cronometro_horas", 1, 12)
    a["cronometro_max_horas"] = num("cronometro_max_horas", 2, 24)
    a["bloqueo_anios"] = num("bloqueo_anios", 1, 10)
    a["retencion_tickets_anios"] = num("retencion_tickets_anios", 0, 20)
    a["fichaje_aviso_horas"] = num("fichaje_aviso_horas", 6, 16)
    a["confiar_dispositivo_dias"] = num("confiar_dispositivo_dias", 0, 90)
    from app.servicios.documentacion import GRUPOS as GRUPOS_DOC
    a["documentacion_activa"] = f.get("documentacion_activa") == "1"
    a["documentacion_grupos"] = [g for g in GRUPOS_DOC if g in f.getlist("documentacion_grupos")]
    a["documentacion_aviso_dias"] = num("documentacion_aviso_dias", 1, 60)
    for campo in ("tecnicos_ven_cola", "registro_portal", "encuesta_satisfaccion", "control_horario", "informes_mensuales_auto"):
        a[campo] = f.get(campo) == "1"
    if s.tenant.tipo == "it_interno":  # sedes (opcionales): solo en IT interno
        a["sedes_activas"] = f.get("sedes_activas") == "1"
    a["horario"] = {"dias": sorted({int(d) for d in f.getlist("dias") if str(d).isdigit() and 0 <= int(d) <= 6}),
                    "inicio": str(f.get("inicio", "08:00"))[:5], "fin": str(f.get("fin", "17:00"))[:5]}
    servidor = str(f.get("ntfy_servidor", "")).strip()
    if servidor and servidor.startswith("https://"):
        a["ntfy_servidor"] = servidor[:200]
    if str(f.get("ntfy_token", "")).strip():
        a["ntfy_token_cifrado"] = cifrar(str(f.get("ntfy_token")).strip(), "ntfy")
    if f.get("ntfy_quitar_token") == "1":
        a["ntfy_token_cifrado"] = ""
    a["ia_activa"] = f.get("ia_activa") == "1"
    a["ia_clasificar_auto"] = f.get("ia_clasificar_auto") == "1"
    a["ia_anonimizar"] = f.get("ia_anonimizar") == "1"
    from app.servicios import ia as ia_svc
    if str(f.get("ia_proveedor", "")) in ia_svc.PROVEEDORES:
        a["ia_proveedor"] = str(f.get("ia_proveedor"))
    a["ia_modelo"] = str(f.get("ia_modelo", "")).strip()[:80]
    endpoint = str(f.get("ia_endpoint", "")).strip()[:200]
    a["ia_endpoint"] = endpoint if endpoint.startswith(("https://", "http://")) or not endpoint else a.get("ia_endpoint", "")
    a["ia_limite_mensual"] = num("ia_limite_mensual", 0, 100000)
    a["ia_roles"] = [r for r in ia_svc.ROLES_IA if r in f.getlist("ia_roles")]
    a["inactividad_minutos"] = num("inactividad_minutos", 0, 480)
    a["inactividad_clientes_minutos"] = num("inactividad_clientes_minutos", 0, 480)
    # El aviso tiene que llegar antes del cierre: como mucho, la mitad del tiempo.
    a["inactividad_aviso_minutos"] = min(num("inactividad_aviso_minutos", 0, 10), a["inactividad_minutos"] // 2)
    a["inactividad_clientes_aviso_minutos"] = min(num("inactividad_clientes_aviso_minutos", 0, 10), a["inactividad_clientes_minutos"] // 2)
    if str(f.get("ia_clave", "")).strip():
        a["ia_clave_cifrada"] = cifrar(str(f.get("ia_clave")).strip(), "ia")
    s.tenant.ajustes = a
    color = str(f.get("color", "")).strip()
    if len(color) == 7 and color.startswith("#") and all(c in "0123456789abcdefABCDEF" for c in color[1:]):
        s.tenant.color = color
    zona = str(f.get("zona_horaria", ""))
    if zona in ("Europe/Madrid", "Atlantic/Canary"):
        s.tenant.zona_horaria = zona
    logo = f.get("logo")
    if getattr(logo, "filename", ""):
        datos = await logo.read()
        try:
            from PIL import Image
            with Image.open(io.BytesIO(datos)) as im:
                im.thumbnail((256, 256))
                salida = io.BytesIO()
                im.convert("RGBA").save(salida, format="PNG")
            from app.config import ajustes as conf
            rel = f"{s.tid}/marca/logo_{token_seguro(6)}.png"
            ruta = conf().almacen_ruta / rel
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_bytes(salida.getvalue())
            if s.tenant.logo_ruta:
                adj.borrar_archivo(s.tenant.logo_ruta)
            s.tenant.logo_ruta = rel
        except Exception:  # noqa: BLE001
            return redirigir("/admin/ajustes", request, ("peligro", "El logotipo debe ser una imagen PNG o JPG"))
    auditar(s, "ajustes_guardados", "empresa", s.tid)
    s.db.commit()
    return redirigir("/admin/ajustes", request, ("ok", "Ajustes guardados"))


def _redirect_usuarios(s: Sesion) -> str:
    """URI de vuelta de Microsoft en el dominio de usuarios (hay que registrarla también en Entra ID), si lo hay."""
    from app.servicios import dominios
    return f"{dominios.url_base(s.db, s.tenant, 'usuarios')}/login/microsoft/vuelta" if dominios.dominio_usuarios(s.db, s.tenant) else ""


# ---- Dominios ------------------------------------------------------------------------------------------------------

@router.get("/dominios", response_class=HTMLResponse)
def dominios(request: Request, s: Sesion = Depends(admin)):
    from app.config import ajustes as conf
    from app.servicios.dominios import TIPOS_DOMINIO, es_automatico, nombres_verificacion, raiz_ya_verificada
    lista = s.db.execute(select(Dominio).where(Dominio.tenant_id == s.tid).order_by(Dominio.tipo, Dominio.principal.desc(), Dominio.host)).scalars().all()
    return plantillas.respuesta(request, "admin/dominios.html", {
        "lista": lista, "plataforma": conf().plataforma_host, "TIPOS_DOMINIO": TIPOS_DOMINIO,
        "hay_usuarios": any(d.tipo == "usuarios" for d in lista), "a": s.tenant.ajustes or {},
        "solo_cname": {d.id for d in lista if not d.verificado and raiz_ya_verificada(s.db, s.tid, d.host)},
        "nombres_verificacion": nombres_verificacion, "es_automatico": es_automatico})


def conf_plataforma() -> str:
    from app.config import ajustes as conf
    return conf().plataforma_host


@router.post("/dominios")
async def anadir_dominio(request: Request, s: Sesion = Depends(admin)):
    f = await request.form()
    host = str(f.get("host", "")).strip().lower().rstrip(".").removeprefix("https://").removeprefix("http://").split("/")[0]
    import re
    if not re.fullmatch(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host):
        return redirigir("/admin/dominios", request, ("peligro", "Escribe un dominio válido, p. ej. soporte.tuempresa.es"))
    from app.servicios.dominios import es_automatico, es_el_servidor, verificado_por_otra
    if es_el_servidor(host) or es_automatico(host):
        return redirigir("/admin/dominios", request, ("peligro", f"Las direcciones de {conf_plataforma()} las da la plataforma (ya tienes la tuya). "
                                                      "Aquí se añaden dominios tuyos, p. ej. soporte.tuempresa.es"))
    if s.db.execute(select(Dominio.id).where(Dominio.tenant_id == s.tid, Dominio.host == host)).first():
        return redirigir("/admin/dominios", request, ("aviso", "Ese dominio ya está en tu lista"))
    # Si otra empresa solo lo ha solicitado (sin verificar), no bloquea: se lo queda quien lo verifique primero.
    if verificado_por_otra(s.db, host, s.tid):
        return redirigir("/admin/dominios", request, ("peligro", "Ese dominio ya está verificado por otra empresa"))
    tipo = str(f.get("tipo", "soporte"))
    if tipo not in ("soporte", "usuarios"):
        tipo = "soporte"
    if tipo == "usuarios" and s.db.execute(select(Dominio.id).where(Dominio.tenant_id == s.tid, Dominio.tipo == "usuarios")).first():
        return redirigir("/admin/dominios", request, ("aviso", "Ya tienes un dominio de usuarios: quítalo antes de poner otro"))
    s.db.add(Dominio(tenant_id=s.tid, host=host, verificado=False, token_verificacion=token_seguro(18), tipo=tipo))
    auditar(s, "dominio_anadido", "dominio", host, tipo=tipo)
    s.db.commit()
    return redirigir("/admin/dominios", request, ("ok", "Dominio añadido. Crea el registro DNS y pulsa «Comprobar»."))


@router.post("/dominios/{did}/comprobar")
def comprobar_dominio(did: str, request: Request, s: Sesion = Depends(admin)):
    d = s.db.execute(select(Dominio).where(Dominio.tenant_id == s.tid, Dominio.id == _uuid(did))).scalar_one_or_none()
    if d is None:
        raise HTTPException(404)
    from app.config import ajustes as conf
    from app.servicios.dominios import diagnostico, raiz_ya_verificada
    diag = diagnostico(d.host, d.token_verificacion, conf().plataforma_host)  # el TXT en cualquiera de sus dos nombres y el CNAME
    # Raíz ya verificada por esta empresa (p. ej. soporte.masoft.es → clientes.masoft.es): basta con que el CNAME llegue aquí.
    solo_cname = raiz_ya_verificada(s.db, s.tid, d.host)
    if diag["verificado"] or (solo_cname and diag["apunta"]):
        from sqlalchemy.exc import IntegrityError

        from app.servicios.dominios import quedarse, verificado_por_otra
        if verificado_por_otra(s.db, d.host, s.tid):
            return redirigir("/admin/dominios", request, ("peligro", "Otra empresa verificó este dominio antes: quítalo de tu lista"))
        try:
            retiradas = quedarse(s.db, d)
            auditar(s, "dominio_verificado", "dominio", d.host, solicitudes_retiradas=retiradas)
            s.db.commit()
        except IntegrityError:  # otra empresa lo verificó en este mismo instante
            s.db.rollback()
            return redirigir("/admin/dominios", request, ("peligro", "Otra empresa verificó este dominio antes: quítalo de tu lista"))
        if not diag["apunta"]:
            return redirigir("/admin/dominios", request, ("aviso", "Dominio verificado, pero aún no llega aquí: " + diag["mensaje"]
                                                          + ". Crea o corrige el CNAME para poder entrar por él."))
        return redirigir("/admin/dominios", request, ("ok", "Dominio verificado. El certificado HTTPS se crea al primer acceso."))
    auditar(s, "dominio_no_verificado", "dominio", d.host, dns=diag["mensaje"][:500])
    s.db.commit()
    if solo_cname:
        diag["mensaje"] = diag["mensaje"].split(" · ")[-1]  # solo hace falta el CNAME: no se habla del TXT
    return redirigir("/admin/dominios", request, ("aviso", "Aún no está verificado. Lo que se ve ahora en el DNS público: " + diag["mensaje"]
                                                  + ". Si acabas de crearlos, espera unos minutos (hasta unas horas) y vuelve a comprobar."))


@router.post("/dominios/{did}/principal")
def principal_dominio(did: str, request: Request, s: Sesion = Depends(admin)):
    d = s.db.execute(select(Dominio).where(Dominio.tenant_id == s.tid, Dominio.id == _uuid(did))).scalar_one_or_none()
    if d is None or not d.verificado or d.tipo != "soporte":
        return redirigir("/admin/dominios", request, ("aviso", "Solo un dominio de soporte verificado puede ser el principal"))
    for otro in s.db.execute(select(Dominio).where(Dominio.tenant_id == s.tid, Dominio.tipo == "soporte")).scalars():
        otro.principal = otro.id == d.id
    s.db.commit()
    return redirigir("/admin/dominios", request, ("ok", "Dominio principal cambiado (es el de los enlaces de los correos)"))


@router.post("/dominios/{did}/quitar")
def quitar_dominio(did: str, request: Request, s: Sesion = Depends(admin)):
    d = s.db.execute(select(Dominio).where(Dominio.tenant_id == s.tid, Dominio.id == _uuid(did))).scalar_one_or_none()
    if d is None:
        raise HTTPException(404)
    actual = request.headers.get("host", "").split(":")[0].lower()
    from app.servicios.dominios import es_automatico
    if es_automatico(d.host):
        return redirigir("/admin/dominios", request, ("aviso", "Tu dirección automática no se quita: es la entrada que funciona siempre"))
    if d.host == actual:
        return redirigir("/admin/dominios", request, ("aviso", "No puedes quitar el dominio desde el que estás entrando"))
    if d.tipo == "soporte" and not s.db.execute(select(Dominio.id).where(
            Dominio.tenant_id == s.tid, Dominio.tipo == "soporte", Dominio.id != d.id)).first():
        return redirigir("/admin/dominios", request, ("aviso", "Tiene que quedar al menos un dominio de soporte"))
    auditar(s, "dominio_quitado", "dominio", d.host)
    s.db.delete(d)
    s.db.commit()
    return redirigir("/admin/dominios", request, ("ok", "Dominio quitado"))


@router.post("/dominios/portada")
async def portada_usuarios(request: Request, s: Sesion = Depends(admin)):
    """Título y texto de la portada del dominio de usuarios (vacío = el texto de serie)."""
    f = await request.form()
    a = dict(s.tenant.ajustes or {})
    a["portada_titulo"] = " ".join(str(f.get("portada_titulo", "")).split())[:80]
    a["portada_texto"] = str(f.get("portada_texto", "")).strip()[:500]
    s.tenant.ajustes = a
    auditar(s, "portada_usuarios_cambiada", "empresa", s.tid)
    s.db.commit()
    return redirigir("/admin/dominios", request, ("ok", "Portada de usuarios guardada"))


# ---- Datos legales (LSSI art. 10.1) ---------------------------------------------------------------------------------

CAMPOS_LEGALES = [("razon_social", "Razón social o nombre", True), ("nif", "NIF", True), ("domicilio", "Domicilio", True),
                  ("email", "Correo de contacto", True), ("telefono", "Teléfono", False),
                  ("registro", "Datos registrales (Registro Mercantil u otro)", False), ("dpd", "Delegado de protección de datos (si lo hay)", False),
                  ("autoridad", "Autoridad de control", False)]


@router.get("/legal", response_class=HTMLResponse)
def legal(request: Request, s: Sesion = Depends(admin)):
    return plantillas.respuesta(request, "admin/legal.html", {"d": s.tenant.datos_legales or {}, "CAMPOS": CAMPOS_LEGALES})


@router.post("/legal")
async def guardar_legal(request: Request, s: Sesion = Depends(admin)):
    f = await request.form()
    s.tenant.datos_legales = {c: str(f.get(c, "")).strip()[:500] for c, _, _ in CAMPOS_LEGALES} | {"texto_extra": str(f.get("texto_extra", "")).strip()[:5000]}
    auditar(s, "datos_legales_guardados", "empresa", s.tid)
    s.db.commit()
    return redirigir("/admin/legal", request, ("ok", "Datos legales guardados"))


# ---- Auditoría ----------------------------------------------------------------------------------------------------

@router.get("/auditoria", response_class=HTMLResponse)
def auditoria(request: Request, q: str = "", desde: str = "", hasta: str = "", pagina: int = 1, formato: str = "", s: Sesion = Depends(admin)):
    cond = [Auditoria.tenant_id == s.tid]
    if q.strip():
        patron = f"%{q.strip()[:60]}%"
        cond.append(Auditoria.accion.ilike(patron) | Auditoria.usuario_nombre.ilike(patron) | Auditoria.objeto_id.ilike(patron))
    from app.servicios import tiempo
    try:
        if desde:
            cond.append(Auditoria.creado >= tiempo.limites_dia(s.tenant, date.fromisoformat(desde))[0])
        if hasta:
            cond.append(Auditoria.creado < tiempo.limites_dia(s.tenant, date.fromisoformat(hasta))[1])
    except ValueError:
        pass
    consulta = select(Auditoria).where(*cond).order_by(Auditoria.creado.desc())
    if formato == "csv":
        filas = s.db.execute(consulta.limit(50000)).scalars().all()
        salida = io.StringIO()
        w = csv.writer(salida, delimiter=";")
        w.writerow(["Fecha", "Hora", "Usuario", "Acción", "Objeto", "Id", "IP", "Detalle"])
        for a in filas:
            local = a.creado.astimezone(tiempo.zona(s.tenant))
            from app.rutas.estadisticas import celda
            w.writerow([celda(x) for x in (local.strftime("%d/%m/%Y"), local.strftime("%H:%M:%S"), a.usuario_nombre, a.accion, a.objeto,
                                           a.objeto_id, a.ip or "", str(a.detalle))])
        auditar(s, "auditoria_exportada", "auditoria", "", filas=len(filas))
        s.db.commit()
        return Response("﻿" + salida.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="auditoria.csv"'})
    pagina = max(1, pagina)
    total = s.db.execute(select(func.count()).select_from(Auditoria).where(*cond)).scalar()
    filas = s.db.execute(consulta.limit(100).offset((pagina - 1) * 100)).scalars().all()
    from urllib.parse import urlencode
    url = "/admin/auditoria?" + urlencode({"q": q, "desde": desde, "hasta": hasta}) + "&"
    # Periodos de un clic, en el orden pedido por el usuario (19/10/2026).
    hoy = tiempo.hoy_local(s.tenant)
    atajos = [("Ayer", hoy - timedelta(days=1), hoy - timedelta(days=1)), ("Hoy", hoy, hoy), ("Últimos 3 días", hoy - timedelta(days=2), hoy),
              ("Última semana", hoy - timedelta(days=6), hoy), ("Último mes", hoy - timedelta(days=29), hoy)]
    atajos = [(nombre, a.isoformat(), b.isoformat()) for nombre, a, b in atajos]
    return plantillas.respuesta(request, "admin/auditoria.html", {"filas": filas, "total": total, "pagina": pagina, "q": q, "desde": desde, "hasta": hasta,
                                                                 "url": url, "atajos": atajos})



# ---- Categorías de ticket --------------------------------------------------------------------------------------

@router.get("/categorias", response_class=HTMLResponse)
def categorias(request: Request, s: Sesion = Depends(admin)):
    from app.modelos import Ticket
    from app.servicios import categorias as cats
    lista = cats.lista(s.db, s.tenant, activas=False)
    s.db.commit()
    usos = dict(s.db.execute(select(Ticket.categoria_id, func.count()).where(Ticket.tenant_id == s.tid, Ticket.categoria_id.is_not(None))
                             .group_by(Ticket.categoria_id)).all())
    return plantillas.respuesta(request, "admin/categorias.html", {"lista": lista, "usos": usos})


@router.post("/categorias")
async def guardar_categoria(request: Request, s: Sesion = Depends(admin)):
    from app.modelos import Categoria
    from app.servicios import categorias as cats
    f = await request.form()
    accion = str(f.get("accion", ""))
    try:
        if accion == "nueva":
            c = cats.crear(s.db, s.tenant, str(f.get("nombre", "")))
            auditar(s, "categoria_creada", "categoria", c.id, nombre=c.nombre)
        else:
            c = s.db.get(Categoria, _uuid(f.get("id"))) if _uuid(f.get("id")) else None
            if c is None or c.tenant_id != s.tid:
                raise cats.ErrorCategoria("Esa categoría no existe")
            if accion == "renombrar":
                antes = c.nombre
                cats.renombrar(s.db, s.tenant, c, str(f.get("nombre", "")))
                auditar(s, "categoria_renombrada", "categoria", c.id, antes=antes, despues=c.nombre)
            elif accion in ("activar", "desactivar"):
                c.activa = accion == "activar"
                auditar(s, "categoria_" + accion, "categoria", c.id)
            elif accion in ("subir", "bajar"):
                lista = cats.lista(s.db, s.tenant, activas=False)
                i = next(n for n, x in enumerate(lista) if x.id == c.id)
                j = i - 1 if accion == "subir" else i + 1
                if 0 <= j < len(lista):
                    lista[i], lista[j] = lista[j], lista[i]
                for n, x in enumerate(lista):
                    x.orden = n
    except cats.ErrorCategoria as e:
        s.db.rollback()
        return redirigir("/admin/categorias", request, ("aviso", str(e)))
    s.db.commit()
    return redirigir("/admin/categorias", request, ("ok", "Guardado"))
