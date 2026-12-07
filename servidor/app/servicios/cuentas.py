"""Cuentas de acceso de los empleados (IT interno, 0.24.0; decisión del usuario del 20/10/2026: «control de datos como
usuarios / correos / contraseñas»). Sin contraseñas: esas van cifradas en la bóveda (servicios/boveda.py).

Importación de Microsoft 365 desde Entra ID (solo lectura, la misma aplicación de «Importar empleados»). Comprobado en
Microsoft Learn el 20/10/2026:
- GET /users con $select=assignedLicenses: permiso de aplicación User.Read.All (el que ya se pide).
- GET /subscribedSkus (nombre de cada licencia, skuPartNumber): LicenseAssignment.Read.All como mínimo. OPCIONAL.
- signInActivity (último inicio de sesión): «require a Microsoft Entra ID P1 or P2 license and the AuditLog.Read.All
  permission»; con $select=signInActivity, páginas de hasta 500. OPCIONAL.
- GET /reports/authenticationMethods/userRegistrationDetails (isMfaRegistered): AuditLog.Read.All; «doesn't work for
  disabled users». OPCIONAL.
Lo opcional que Microsoft no deja leer (403) se omite y se dice en el resultado; nunca bloquea la importación.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modelos import ESTADOS_CUENTA, TIPOS_CUENTA, Contacto, Cuenta, Empresa, Sede, Tenant

MAX_PAGINAS = 50


class ErrorCuenta(ValueError):
    pass


def _t(v, largo: int) -> str:
    return str(v or "").strip()[:largo]


def rellenar(db: Session, tenant: Tenant, c: Cuenta, datos: dict) -> None:
    """Datos del formulario → cuenta, validados. Lanza ErrorCuenta con un texto para el usuario."""
    tipo = str(datos.get("tipo", "otro"))
    c.tipo = tipo if tipo in TIPOS_CUENTA else "otro"
    c.servicio = _t(datos.get("servicio"), 120) or TIPOS_CUENTA[c.tipo]
    c.usuario = _t(datos.get("usuario"), 254)
    c.correo = _t(datos.get("correo"), 254).lower()
    if c.correo and ("@" not in c.correo or " " in c.correo):
        raise ErrorCuenta("El correo no es válido")
    if not c.usuario and not c.correo:
        raise ErrorCuenta("Escribe el usuario o el correo de la cuenta")
    c.licencias = _t(datos.get("licencias"), 500)
    mfa = str(datos.get("mfa", ""))
    c.mfa = mfa if mfa in ("si", "no") else ""
    estado = str(datos.get("estado", "activa"))
    c.estado = estado if estado in ESTADOS_CUENTA else "activa"
    c.notas = _t(datos.get("notas"), 4000)
    # A quién pertenece: un empleado (su departamento y sede salen de él) o, si es compartida, un departamento o una sede.
    contacto = _de_la_empresa(db, tenant, Contacto, datos.get("contacto_id"))
    empresa = _de_la_empresa(db, tenant, Empresa, datos.get("empresa_id"))
    sede = _de_la_empresa(db, tenant, Sede, datos.get("sede_id"))
    if contacto is not None:
        c.contacto_id, c.empresa_id = contacto.id, contacto.empresa_id
        dep = db.get(Empresa, contacto.empresa_id) if contacto.empresa_id else None
        c.sede_id = dep.sede_id if dep else (sede.id if sede else None)
    else:
        c.contacto_id = None
        c.empresa_id = empresa.id if empresa else None
        c.sede_id = (empresa.sede_id if empresa and empresa.sede_id else (sede.id if sede else None))
    c.actualizado = datetime.now(timezone.utc)


def _de_la_empresa(db: Session, tenant: Tenant, modelo, valor):
    try:
        i = uuid.UUID(str(valor)) if valor else None
    except ValueError:
        return None
    if i is None:
        return None
    x = db.get(modelo, i)
    return x if x is not None and x.tenant_id == tenant.id else None


# ---- Importación desde Entra ID --------------------------------------------------------------------------------------

def _paginas(cab: dict, url: str, opcional: bool) -> list[dict] | None:
    """Lista paginada de Graph. Si es opcional y Microsoft no lo permite (401/403, falta de licencia P1/P2), None."""
    import httpx
    from app.servicios import graph
    lista = []
    for _ in range(MAX_PAGINAS):
        r = httpx.get(url, headers=cab, timeout=30)
        if r.status_code in (401, 403) and opcional:
            return None
        if r.status_code in (401, 403):
            raise ErrorCuenta("Microsoft no deja leer los usuarios: falta el permiso de aplicación «User.Read.All» con el "
                              "consentimiento del administrador")
        if r.status_code != 200:
            if opcional:
                return None
            raise ErrorCuenta(f"Entra ID ha respondido con el código {r.status_code}")
        datos = r.json()
        lista += datos.get("value", [])
        url = datos.get("@odata.nextLink")
        if not url:
            break
        if not url.startswith(graph.GRAPH + "/"):
            raise ErrorCuenta("Respuesta de Entra ID no válida")
    return lista


def leer_entra(cfg: dict) -> dict:
    """Usuarios con licencias y, si se puede, nombres de licencias, últimos accesos y doble factor."""
    from app.servicios import graph
    try:
        cab = {"Authorization": f"Bearer {graph.token(cfg)}", "Accept": "application/json"}
    except RuntimeError as e:
        raise ErrorCuenta(str(e)) from None
    usuarios = _paginas(cab, f"{graph.GRAPH}/users?$top=999&$select=id,displayName,mail,userPrincipalName,accountEnabled,assignedLicenses", False)
    skus = _paginas(cab, f"{graph.GRAPH}/subscribedSkus?$select=skuId,skuPartNumber", True)
    accesos = _paginas(cab, f"{graph.GRAPH}/users?$top=500&$select=id,signInActivity", True)
    mfa = _paginas(cab, f"{graph.GRAPH}/reports/authenticationMethods/userRegistrationDetails", True)
    return {"usuarios": usuarios or [], "skus": skus, "accesos": accesos, "mfa": mfa}


def _fecha(texto) -> datetime | None:
    try:
        return datetime.fromisoformat(str(texto).replace("Z", "+00:00")) if texto else None
    except ValueError:
        return None


def importar_entra(db: Session, tenant: Tenant, datos: dict | None = None) -> dict:
    """Crea o actualiza la cuenta «Microsoft 365» de cada usuario de Entra ID y la une a su empleado (por la referencia de
    Entra o por el correo). No borra nada: una cuenta que ya no está en Entra se queda como estaba (la decide IT)."""
    if datos is None:
        from app.servicios.organizacion import ErrorOrganizacion, _cfg
        try:
            datos = leer_entra(_cfg(db, tenant))
        except ErrorOrganizacion as e:
            raise ErrorCuenta(str(e)) from None
    nombres_sku = {str(x.get("skuId")): _t(x.get("skuPartNumber"), 60) for x in (datos.get("skus") or [])}
    ultimo = {str(x.get("id")): _fecha(((x.get("signInActivity") or {}).get("lastSuccessfulSignInDateTime")
                                        or (x.get("signInActivity") or {}).get("lastSignInDateTime"))) for x in (datos.get("accesos") or [])}
    con_mfa = {str(x.get("id")): bool(x.get("isMfaRegistered")) for x in (datos.get("mfa") or [])}
    contactos_ref = {c.ref_externa: c for c in db.execute(select(Contacto).where(Contacto.tenant_id == tenant.id, Contacto.ref_externa.like("entra:%"))).scalars()}
    contactos_correo = {c.email.lower(): c for c in db.execute(select(Contacto).where(
        Contacto.tenant_id == tenant.id, Contacto.bloqueado_en.is_(None), Contacto.email != "")).scalars()}
    r = {"total": 0, "nuevas": 0, "actualizadas": 0, "omitidas": 0, "sin_empleado": 0, "avisos": []}
    for u in datos.get("usuarios") or []:
        eid = _t(u.get("id"), 64)
        upn = _t(u.get("userPrincipalName"), 254).lower()
        correo = _t(u.get("mail"), 254).lower()
        if not eid or "#ext#" in upn:  # invitados de otra organización
            r["omitidas"] += 1
            continue
        r["total"] += 1
        ref = f"entra:{eid}"
        c = db.execute(select(Cuenta).where(Cuenta.tenant_id == tenant.id, Cuenta.ref_externa == ref)).scalars().first()
        if c is None:
            c = Cuenta(tenant_id=tenant.id, tipo="microsoft365", servicio="Microsoft 365", origen="entra", ref_externa=ref, notas="")
            db.add(c)
            r["nuevas"] += 1
        else:
            r["actualizadas"] += 1
        c.usuario, c.correo = upn, correo or (upn if "@" in upn else "")
        c.estado = "bloqueada" if u.get("accountEnabled") is False else ("activa" if c.estado != "baja" else "baja")
        skus = [str(x.get("skuId")) for x in (u.get("assignedLicenses") or []) if x.get("skuId")]
        if skus:
            c.licencias = ", ".join(nombres_sku.get(x) or "Licencia " + x[:8] for x in skus)[:500]
        elif datos.get("usuarios") is not None:
            c.licencias = ""
        if eid in con_mfa:
            c.mfa = "si" if con_mfa[eid] else "no"
        if ultimo.get(eid):
            c.ultimo_acceso = ultimo[eid]
        empleado = contactos_ref.get(ref) or contactos_correo.get(correo) or contactos_correo.get(upn)
        if empleado is not None:
            c.contacto_id, c.empresa_id = empleado.id, empleado.empresa_id
            dep = db.get(Empresa, empleado.empresa_id) if empleado.empresa_id else None
            c.sede_id = dep.sede_id if dep else c.sede_id
        else:
            r["sin_empleado"] += 1
        c.actualizado = datetime.now(timezone.utc)
    if datos.get("skus") is None:
        r["avisos"].append("nombres de licencias: falta el permiso «LicenseAssignment.Read.All» (se ve el código de cada una)")
    if datos.get("accesos") is None:
        r["avisos"].append("último acceso: hace falta Entra ID P1 o P2 y el permiso «AuditLog.Read.All»")
    if datos.get("mfa") is None:
        r["avisos"].append("doble factor: falta el permiso «AuditLog.Read.All»")
    db.flush()
    from app.servicios.organizacion import _guardar_resultado
    _guardar_resultado(tenant, "cuentas", f"{r['total']} cuentas de Microsoft 365: {r['nuevas']} nuevas, {r['actualizadas']} actualizadas, "
                                          f"{r['sin_empleado']} sin empleado" + (f" (sin {'; '.join(a.split(':')[0] for a in r['avisos'])})" if r["avisos"] else ""))
    return r


def resumen(db: Session, tenant_id) -> dict:
    """Recuentos para la cabecera de Cuentas: activas, sin doble factor, bloqueadas y sin empleado."""
    base = [Cuenta.tenant_id == tenant_id]

    def q(*c):
        return db.execute(select(func.count()).select_from(Cuenta).where(*base, *c)).scalar()
    from datetime import timedelta
    return {"activas": q(Cuenta.estado == "activa"), "sin_mfa": q(Cuenta.estado == "activa", Cuenta.mfa == "no"),
            "inactivas": q(Cuenta.estado == "activa", Cuenta.ultimo_acceso < datetime.now(timezone.utc) - timedelta(days=90)),
            "bloqueadas": q(Cuenta.estado == "bloqueada"), "sin_empleado": q(Cuenta.contacto_id.is_(None), Cuenta.empresa_id.is_(None),
                                                                              Cuenta.sede_id.is_(None))}

