"""Límites del plan de cada empresa (Plataforma › Plan) y versión de prueba con fecha de fin (0.21.2, 19/10/2026).

Límites (vacío = sin límite), comprobados en TODOS los sitios donde se crea lo limitado (antes solo en el alta normal):
- ``max_tecnicos``: personas del equipo activas (ROLES_STAFF): invitar, cambiar el rol a uno del equipo y reactivar.
- ``max_empresas``: empresas cliente (departamentos en IT interno): alta, «empresa nueva» al crear un ticket o aceptar un
  correo por revisar, importaciones y departamentos de Microsoft 365.
- ``max_adjuntos_mb``: espacio de archivos (adjuntos y documentación): servicios/adjuntos.comprobar_espacio.

Versión de prueba (``plan["prueba"]``: fin, avisos en días antes, texto y avisos ya enviados): el proceso «trabajos» avisa a
los administradores de la empresa los días elegidos y, llegada la fecha, la DESACTIVA (no se borra nada: si contrata, se
reactiva desde /plataforma y está todo como lo dejó).
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timezone

from sqlalchemy import func, select

from app.modelos import Empresa, Tenant, Usuario
from app.permisos import ROLES_STAFF

log = logging.getLogger("masupport.plan")
AVISOS_POR_DEFECTO = [7, 1]


class LimitePlan(ValueError):
    """Mensaje para la persona: se ha llegado a un límite del plan."""


def limite(tenant: Tenant, clave: str) -> int | None:
    v = (tenant.plan or {}).get(clave)
    try:
        return int(v) if v else None
    except (TypeError, ValueError):
        return None


def comprobar_equipo(db, tenant: Tenant, nuevos: int = 1) -> None:
    maximo = limite(tenant, "max_tecnicos")
    if maximo is None:
        return
    n = db.execute(select(func.count()).select_from(Usuario).where(Usuario.tenant_id == tenant.id, Usuario.rol.in_(ROLES_STAFF),
                                                                   Usuario.activo.is_(True))).scalar() or 0
    if n + nuevos > maximo:
        raise LimitePlan(f"Se ha llegado al número de personas del equipo del plan ({maximo})")


def comprobar_empresas(db, tenant: Tenant, nuevas: int = 1) -> None:
    maximo = limite(tenant, "max_empresas")
    if maximo is None:
        return
    n = db.execute(select(func.count()).select_from(Empresa).where(Empresa.tenant_id == tenant.id)).scalar() or 0
    if n + nuevas > maximo:
        from app import vocabulario
        raise LimitePlan(f"{vocabulario.de(tenant).limite_plan} ({maximo})")


# ---- Versión de prueba -------------------------------------------------------------------------------------------

def prueba(tenant: Tenant) -> dict | None:
    """{"fin": date, "avisos": [días], "texto": str, "enviados": [días]} o None si no está en prueba."""
    p = (tenant.plan or {}).get("prueba") or {}
    try:
        fin = date.fromisoformat(p["fin"])
    except (KeyError, TypeError, ValueError):
        return None
    return {"fin": fin, "avisos": sorted({int(x) for x in p.get("avisos", []) if str(x).isdigit()}, reverse=True),
            "texto": str(p.get("texto") or ""), "enviados": [int(x) for x in p.get("enviados", []) if str(x).isdigit()]}


def leer_avisos(texto: str) -> list[int]:
    """«7, 3, 1» → [7, 3, 1] (días antes del fin; de 1 a 365; como mucho 5)."""
    dias = sorted({int(x) for x in str(texto or "").replace(";", ",").replace(" ", ",").split(",") if x.strip().isdigit()
                   and 1 <= int(x) <= 365}, reverse=True)
    return dias[:5]


def poner_prueba(tenant: Tenant, fin: date | None, avisos: list[int], texto: str) -> None:
    plan = dict(tenant.plan or {})
    if fin is None:
        plan.pop("prueba", None)
    else:
        plan["prueba"] = {"fin": fin.isoformat(), "avisos": avisos, "texto": texto.strip()[:500], "enviados": []}
    tenant.plan = plan


def quedan_dias(tenant: Tenant, hoy: date) -> int | None:
    p = prueba(tenant)
    return None if p is None else (p["fin"] - hoy).days


def texto_aviso(tenant: Tenant, quedan: int, fin: date) -> str:
    p = prueba(tenant) or {}
    base = (f"La versión de prueba de MASupport de {tenant.nombre} termina el {fin:%d/%m/%Y} "
            f"({'mañana' if quedan == 1 else f'quedan {quedan} días'}). Ese día la cuenta se desactiva: no se borra nada y, "
            "al contratar, sigue todo como lo dejasteis.")
    return (p.get("texto") + "\n\n" + base) if p.get("texto") else base


def revisar_prueba(db, tenant: Tenant) -> bool:
    """Desde el proceso «trabajos» (cada ciclo): avisos de los días elegidos y desactivación al llegar la fecha. Devuelve True
    si la ha desactivado."""
    from app.servicios import avisos, correo_saliente, tiempo
    from app.servicios.auditoria import auditar_sin_sesion
    p = prueba(tenant)
    if p is None or not tenant.activo:
        return False
    hoy = tiempo.hoy_local(tenant)
    quedan = (p["fin"] - hoy).days
    admins = db.execute(select(Usuario).where(Usuario.tenant_id == tenant.id, Usuario.rol == "admin", Usuario.activo.is_(True))).scalars().all()
    if quedan <= 0:
        # Último aviso por correo directo (desactivada ya no se procesarían sus avisos) y desactivación.
        for u in admins:
            correo_saliente.encolar(db, tenant.id, u.email, f"Fin de la versión de prueba · {tenant.nombre}",
                                    f"La versión de prueba de MASupport de {tenant.nombre} ha terminado hoy y la cuenta se ha desactivado.\n"
                                    "No se ha borrado nada: al contratar, se reactiva y sigue todo como lo dejasteis.\n\n— MASupport")
        db.flush()
        try:
            correo_saliente.procesar_cola(db, tenant)
        except Exception:  # noqa: BLE001 - sin correo se desactiva igual
            log.exception("No se pudo enviar el aviso de fin de prueba de %s", tenant.slug)
        tenant.activo = False
        auditar_sin_sesion(db, tenant.id, "prueba_terminada", None, None, fin=p["fin"].isoformat())
        from app.modelos import AuditoriaPlataforma
        db.add(AuditoriaPlataforma(superadmin_id=None, accion="prueba_terminada", detalle={"empresa": tenant.nombre, "fin": p["fin"].isoformat()}))
        db.commit()
        log.info("Versión de prueba terminada: %s desactivada", tenant.slug)
        return True
    pendientes = [d for d in p["avisos"] if quedan <= d and d not in p["enviados"]]
    if pendientes:
        # Uno solo aunque se hayan juntado varios (p. ej. la prueba se acortó): el más cercano.
        avisos.notificar_varios(db, tenant, admins, f"La versión de prueba termina el {p['fin']:%d/%m/%Y}",
                                texto_aviso(tenant, quedan, p["fin"]), "/admin", urgente=quedan <= 1)
        plan = dict(tenant.plan or {})
        plan["prueba"] = {**plan["prueba"], "enviados": sorted(set(p["enviados"]) | set(pendientes), reverse=True),
                          "ultimo_aviso": datetime.now(timezone.utc).isoformat()}
        tenant.plan = plan
        db.commit()
    return False
