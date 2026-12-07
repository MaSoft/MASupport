"""Importación de equipos desde Intune de cada empresa cliente (Microsoft Graph v1.0).

Comprobado en Microsoft Learn el 18/10/2026 («List managedDevices» y «managedDevice resource type», Graph v1.0):
- Petición: GET https://graph.microsoft.com/v1.0/deviceManagement/managedDevices
- Permiso de aplicación de menor privilegio: DeviceManagementManagedDevices.Read.All (consentimiento del administrador
  del cliente). Requiere licencia de Intune en el inquilino.
- Campos usados: id, deviceName, manufacturer, model, serialNumber, operatingSystem, osVersion, userPrincipalName,
  emailAddress, complianceState, isEncrypted, managedDeviceOwnerType, lastSyncDateTime.
Las respuestas en varias páginas se siguen con @odata.nextLink (paginación estándar de Graph).

Reglas: solo lectura en Intune; no se duplica (primero por el id de Intune, después por número de serie dentro de la
empresa); no se pisan los datos escritos a mano salvo marca, modelo, nombre y número de serie si estaban vacíos; el
equipo se vincula al contacto cuyo correo coincide con el usuario de Intune; el secreto va cifrado (contexto «intune»).
Intune v1.0 no dice si un Windows o macOS es portátil o sobremesa: los nuevos entran como «Portátil» y se revisan.
"""

from __future__ import annotations

from datetime import datetime, timezone

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modelos import Contacto, Empresa, Equipo, Tenant, Usuario
from app.seguridad.cifrado import cifrar_json, descifrar_json
from app.servicios import graph

URL = f"{graph.GRAPH}/deviceManagement/managedDevices"
MAX_PAGINAS = 50
CONTEXTO = "intune"


class ErrorIntune(RuntimeError):
    pass


def configuracion(empresa: Empresa) -> dict:
    return descifrar_json(empresa.intune_cifrado, CONTEXTO) if empresa.intune_cifrado else {}


def guardar_configuracion(empresa: Empresa, inquilino: str, aplicacion: str, secreto: str) -> None:
    actual = configuracion(empresa)
    datos = {"entra_tenant_id": inquilino.strip()[:64], "client_id": aplicacion.strip()[:64],
             "client_secret": secreto.strip()[:300] or actual.get("client_secret", "")}
    if not datos["entra_tenant_id"] or not datos["client_id"]:
        raise ErrorIntune("Escribe el inquilino y el id de la aplicación")
    if not datos["client_secret"]:
        raise ErrorIntune("Escribe el secreto de la aplicación")
    empresa.intune_cifrado = cifrar_json(datos, CONTEXTO)


def _pedir(url: str, cabeceras: dict) -> dict:
    r = httpx.get(url, headers=cabeceras, timeout=30)
    if r.status_code in (401, 403):
        raise ErrorIntune("Microsoft no deja leer los dispositivos: falta el permiso de aplicación «DeviceManagementManagedDevices.Read.All» "
                          "con el consentimiento del administrador, o el inquilino no tiene licencia de Intune")
    if r.status_code != 200:
        raise ErrorIntune(f"Intune ha respondido con el código {r.status_code}")
    return r.json()


def dispositivos(cfg: dict) -> list[dict]:
    try:
        cabeceras = {"Authorization": f"Bearer {graph.token(cfg)}", "Accept": "application/json"}
    except RuntimeError as e:
        raise ErrorIntune(str(e)) from None
    lista, url = [], URL
    for _ in range(MAX_PAGINAS):
        datos = _pedir(url, cabeceras)
        lista += datos.get("value", [])
        url = datos.get("@odata.nextLink")
        if not url:
            break
        if not url.startswith(graph.GRAPH + "/"):
            raise ErrorIntune("Respuesta de Intune no válida")
    return lista


def _tipo(d: dict) -> str:
    so = (d.get("operatingSystem") or "").lower()
    modelo = (d.get("model") or "").lower()
    if "ipad" in modelo:
        return "tablet"
    if so in ("ios", "android", "ipados") or "iphone" in modelo:
        return "movil"
    return "portatil"


def _texto(v, largo: int) -> str:
    return str(v or "").strip()[:largo]


def importar(db: Session, tenant: Tenant, empresa: Empresa, actor: Usuario, lista: list[dict] | None = None) -> dict:
    """Crea o actualiza los equipos de la empresa con los dispositivos de su Intune. Devuelve los contadores."""
    from app.servicios import it
    if lista is None:
        cfg = configuracion(empresa)
        if not cfg:
            raise ErrorIntune("Configura antes la conexión con Intune de esta empresa")
        lista = dispositivos(cfg)
    contactos = {c.email.lower(): c for c in db.execute(select(Contacto).where(
        Contacto.tenant_id == tenant.id, Contacto.empresa_id == empresa.id, Contacto.bloqueado_en.is_(None), Contacto.email != "")).scalars()}
    cuenta = {"nuevos": 0, "actualizados": 0, "total": len(lista)}
    for d in lista:
        iid = _texto(d.get("id"), 64)
        serie = _texto(d.get("serialNumber"), 80)
        if not iid:
            continue
        e = db.execute(select(Equipo).where(Equipo.tenant_id == tenant.id, Equipo.empresa_id == empresa.id, Equipo.intune_id == iid)).scalars().first()
        if e is None and serie:
            e = db.execute(select(Equipo).where(Equipo.tenant_id == tenant.id, Equipo.empresa_id == empresa.id,
                                                func.lower(Equipo.numero_serie) == serie.lower())).scalars().first()
        usuario = _texto(d.get("userPrincipalName") or d.get("emailAddress"), 254).lower()
        contacto = contactos.get(usuario) or contactos.get(_texto(d.get("emailAddress"), 254).lower())
        datos_intune = {"so": _texto(d.get("operatingSystem"), 40), "version": _texto(d.get("osVersion"), 60),
                        "cumplimiento": _texto(d.get("complianceState"), 20), "cifrado": bool(d.get("isEncrypted")),
                        "propietario": _texto(d.get("managedDeviceOwnerType"), 12), "usuario": usuario,
                        "ultima_sincronizacion": _texto(d.get("lastSyncDateTime"), 40)}
        if e is None:
            e = it.crear_equipo(db, empresa, {"tipo": _tipo(d), "marca": _texto(d.get("manufacturer"), 60), "modelo": _texto(d.get("model"), 120),
                                              "numero_serie": serie, "nombre": _texto(d.get("deviceName"), 80)}, contacto, actor)
            it.evento(db, e, "intune", "Importado de Intune", actor)
            cuenta["nuevos"] += 1
        else:
            for campo, valor in (("marca", _texto(d.get("manufacturer"), 60)), ("modelo", _texto(d.get("model"), 120)),
                                 ("nombre", _texto(d.get("deviceName"), 80)), ("numero_serie", serie)):
                if valor and not getattr(e, campo):
                    setattr(e, campo, valor)
            if contacto is not None and e.contacto_id is None:
                e.contacto_id = contacto.id
            cuenta["actualizados"] += 1
        e.intune_id, e.intune = iid, datos_intune
    empresa.intune_sincronizado = datetime.now(timezone.utc)
    empresa.intune_resultado = f"{cuenta['total']} dispositivos: {cuenta['nuevos']} nuevos, {cuenta['actualizados']} actualizados"
    return cuenta
