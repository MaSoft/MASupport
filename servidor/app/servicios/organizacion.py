"""IT interno: empleados desde Entra ID y equipos desde Intune con la cuenta de Microsoft 365 de la empresa (la de
«Entrar con Microsoft», buzones.cuenta_empresa), solo lectura. Decisión del usuario del 18/10/2026: «si tienen Entra ID».

Comprobado en Microsoft Learn el 18/10/2026 («List users», Graph v1.0): GET /users; permiso de aplicación de menor
privilegio User.Read.All; páginas de hasta 999 con @odata.nextLink; department, officeLocation, jobTitle,
accountEnabled… no vienen por defecto: se piden con $select. Intune: ver servicios/intune.py
(DeviceManagementManagedDevices.Read.All).

Reglas:
- Empleados: se busca por la referencia de Entra («entra:<id>») y si no por correo. Se crea el departamento si no existe
  (por su nombre en Entra) y, con sedes activadas, la sede según «officeLocation» si coincide con una sede dada de alta.
  Las cuentas desactivadas en Entra no se crean; las que ya existen no se borran (las decide el administrador). No se
  pisa lo escrito a mano salvo el departamento, que manda Entra si lo trae. Lo importado no envía correos.
- Equipos (toda la empresa): sin duplicar (id de Intune y número de serie en toda la empresa); el equipo va al
  departamento del empleado de su mismo correo y, si no hay empleado, a «Sin departamento».
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modelos import Contacto, Empresa, Equipo, Sede, Tenant, Usuario
from app.servicios import graph, intune
from app.servicios.buzones import cuenta_empresa

URL_USUARIOS = (f"{graph.GRAPH}/users?$top=999&$select=id,displayName,mail,userPrincipalName,department,jobTitle,"
                "officeLocation,mobilePhone,businessPhones,accountEnabled")
MAX_PAGINAS = 50
SIN_DEPARTAMENTO = "Sin departamento"


class ErrorOrganizacion(RuntimeError):
    pass


def _cfg(db: Session, tenant: Tenant) -> dict:
    cfg = cuenta_empresa(db, tenant.id)
    if not cfg or not cfg.get("client_secret"):
        raise ErrorOrganizacion("Configura antes la cuenta de Microsoft 365 de la empresa (arriba en esta pantalla)")
    return cfg


def usuarios_entra(cfg: dict) -> list[dict]:
    import httpx
    try:
        cab = {"Authorization": f"Bearer {graph.token(cfg)}", "Accept": "application/json"}
    except RuntimeError as e:
        raise ErrorOrganizacion(str(e)) from None
    lista, url = [], URL_USUARIOS
    for _ in range(MAX_PAGINAS):
        r = httpx.get(url, headers=cab, timeout=30)
        if r.status_code in (401, 403):
            raise ErrorOrganizacion("Microsoft no deja leer los usuarios: falta el permiso de aplicación «User.Read.All» con el "
                                    "consentimiento del administrador")
        if r.status_code != 200:
            raise ErrorOrganizacion(f"Entra ID ha respondido con el código {r.status_code}")
        datos = r.json()
        lista += datos.get("value", [])
        url = datos.get("@odata.nextLink")
        if not url:
            break
        if not url.startswith(graph.GRAPH + "/"):
            raise ErrorOrganizacion("Respuesta de Entra ID no válida")
    return lista


def _t(v, largo: int) -> str:
    return str(v or "").strip()[:largo]


def _departamento(db: Session, tenant: Tenant, nombre: str, cache: dict) -> Empresa | None:
    """El departamento de ese nombre (se crea si falta). None si no cabe en el límite del plan: la persona o el equipo
    quedan sin departamento."""
    clave = nombre.lower()
    if clave not in cache:
        e = db.execute(select(Empresa).where(Empresa.tenant_id == tenant.id, func.lower(Empresa.nombre) == clave)).scalars().first()
        if e is None:
            from app.servicios import plan
            try:
                plan.comprobar_empresas(db, tenant)
            except plan.LimitePlan:
                return None
            e = Empresa(tenant_id=tenant.id, nombre=nombre, activo=True)
            db.add(e)
            db.flush()
        cache[clave] = e
    return cache[clave]


def _guardar_resultado(tenant: Tenant, clave: str, texto: str) -> None:
    a = dict(tenant.ajustes or {})
    org = dict(a.get("m365_org") or {})
    org[clave] = {"en": datetime.now(timezone.utc).isoformat(), "resultado": texto}
    a["m365_org"] = org
    tenant.ajustes = a


def importar_empleados(db: Session, tenant: Tenant, actor: Usuario | None, lista: list[dict] | None = None) -> dict:
    from app import vocabulario
    if lista is None:
        lista = usuarios_entra(_cfg(db, tenant))
    sedes = {s.nombre.lower(): s for s in db.execute(select(Sede).where(Sede.tenant_id == tenant.id, Sede.activa.is_(True))).scalars()} \
        if vocabulario.sedes_activas(tenant) else {}
    cache: dict = {}
    cuenta = {"total": len(lista), "nuevos": 0, "actualizados": 0, "omitidos": 0, "departamentos": 0}
    antes = db.execute(select(func.count()).select_from(Empresa).where(Empresa.tenant_id == tenant.id)).scalar()
    for u in lista:
        correo = _t(u.get("mail") or u.get("userPrincipalName"), 254).lower()
        eid = _t(u.get("id"), 64)
        if not eid or "@" not in correo or "#ext#" in correo:  # sin correo o invitados de otra organización
            cuenta["omitidos"] += 1
            continue
        ref = f"entra:{eid}"
        c = db.execute(select(Contacto).where(Contacto.tenant_id == tenant.id, Contacto.ref_externa == ref)).scalars().first() \
            or db.execute(select(Contacto).where(Contacto.tenant_id == tenant.id, func.lower(Contacto.email) == correo)).scalars().first()
        if c is not None and c.bloqueado_en is not None:  # suprimido (RGPD): no se vuelve a crear
            cuenta["omitidos"] += 1
            continue
        if c is None and u.get("accountEnabled") is False:
            cuenta["omitidos"] += 1
            continue
        nombre_dep = _t(u.get("department"), 160)
        dep = _departamento(db, tenant, nombre_dep, cache) if nombre_dep else None
        if dep is not None and sedes and not dep.sede_id:
            sede = sedes.get(_t(u.get("officeLocation"), 160).lower())
            if sede is not None:
                dep.sede_id = sede.id
        telefono = _t(u.get("mobilePhone") or (u.get("businessPhones") or [""])[0], 40)
        if c is None:
            c = Contacto(tenant_id=tenant.id, nombre=_t(u.get("displayName"), 120) or correo, email=correo, telefono=telefono,
                         cargo=_t(u.get("jobTitle"), 80), empresa_id=dep.id if dep else None, nivel="usuario", ref_externa=ref)
            db.add(c)
            cuenta["nuevos"] += 1
        else:
            c.ref_externa = c.ref_externa or ref
            for campo, valor in (("nombre", _t(u.get("displayName"), 120)), ("telefono", telefono), ("cargo", _t(u.get("jobTitle"), 80))):
                if valor and not getattr(c, campo):
                    setattr(c, campo, valor)
            if dep is not None:
                c.empresa_id = dep.id  # el departamento lo manda Entra ID
            cuenta["actualizados"] += 1
    db.flush()
    cuenta["departamentos"] = db.execute(select(func.count()).select_from(Empresa).where(Empresa.tenant_id == tenant.id)).scalar() - antes
    _guardar_resultado(tenant, "empleados", f"{cuenta['total']} cuentas: {cuenta['nuevos']} empleados nuevos, {cuenta['actualizados']} "
                                            f"actualizados, {cuenta['departamentos']} departamentos nuevos, {cuenta['omitidos']} omitidas")
    return cuenta


def importar_equipos(db: Session, tenant: Tenant, actor: Usuario, lista: list[dict] | None = None) -> dict:
    from app.servicios import it
    if lista is None:
        try:
            lista = intune.dispositivos(_cfg(db, tenant))
        except intune.ErrorIntune as e:
            raise ErrorOrganizacion(str(e)) from None
    contactos = {c.email.lower(): c for c in db.execute(select(Contacto).where(
        Contacto.tenant_id == tenant.id, Contacto.bloqueado_en.is_(None), Contacto.email != "")).scalars()}
    cache: dict = {}
    cuenta = {"nuevos": 0, "actualizados": 0, "total": len(lista)}
    for d in lista:
        iid, serie = _t(d.get("id"), 64), _t(d.get("serialNumber"), 80)
        if not iid:
            continue
        e = db.execute(select(Equipo).where(Equipo.tenant_id == tenant.id, Equipo.intune_id == iid)).scalars().first()
        if e is None and serie:
            e = db.execute(select(Equipo).where(Equipo.tenant_id == tenant.id, func.lower(Equipo.numero_serie) == serie.lower())).scalars().first()
        usuario = _t(d.get("userPrincipalName") or d.get("emailAddress"), 254).lower()
        contacto = contactos.get(usuario) or contactos.get(_t(d.get("emailAddress"), 254).lower())
        datos_intune = {"so": _t(d.get("operatingSystem"), 40), "version": _t(d.get("osVersion"), 60),
                        "cumplimiento": _t(d.get("complianceState"), 20), "cifrado": bool(d.get("isEncrypted")),
                        "propietario": _t(d.get("managedDeviceOwnerType"), 12), "usuario": usuario,
                        "ultima_sincronizacion": _t(d.get("lastSyncDateTime"), 40)}
        if e is None:
            dep = db.get(Empresa, contacto.empresa_id) if contacto is not None and contacto.empresa_id else None
            dep = dep or _departamento(db, tenant, SIN_DEPARTAMENTO, cache)
            if dep is None:  # sin sitio en el plan para el departamento: el equipo no se importa
                cuenta["sin_departamento"] = cuenta.get("sin_departamento", 0) + 1
                continue
            e = it.crear_equipo(db, dep, {"tipo": intune._tipo(d), "marca": _t(d.get("manufacturer"), 60), "modelo": _t(d.get("model"), 120),
                                          "numero_serie": serie, "nombre": _t(d.get("deviceName"), 80)}, contacto, actor)
            it.evento(db, e, "intune", "Importado de Intune", actor)
            cuenta["nuevos"] += 1
        else:
            for campo, valor in (("marca", _t(d.get("manufacturer"), 60)), ("modelo", _t(d.get("model"), 120)),
                                 ("nombre", _t(d.get("deviceName"), 80)), ("numero_serie", serie)):
                if valor and not getattr(e, campo):
                    setattr(e, campo, valor)
            if contacto is not None and e.contacto_id is None:
                e.contacto_id = contacto.id
            cuenta["actualizados"] += 1
        e.intune_id, e.intune = iid, datos_intune
    _guardar_resultado(tenant, "equipos", f"{cuenta['total']} dispositivos: {cuenta['nuevos']} nuevos, {cuenta['actualizados']} actualizados")
    return cuenta
