"""Credenciales de los buzones de correo.

Un buzón de Microsoft 365 puede usar la cuenta de Microsoft 365 de la empresa (la misma aplicación de Entra ID que
«Entrar con Microsoft», Administración › Correo y Microsoft 365) o una propia. Así no hay que escribir dos veces el
inquilino, la aplicación y el secreto.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modelos import Buzon, ConfigSso
from app.seguridad.cifrado import descifrar, descifrar_json


def cuenta_empresa(db: Session, tenant_id) -> dict:
    c = db.execute(select(ConfigSso).where(ConfigSso.tenant_id == tenant_id)).scalar_one_or_none()
    if c is None or not c.entra_tenant_id or not c.client_id:
        return {}
    return {"entra_tenant_id": c.entra_tenant_id, "client_id": c.client_id, "client_secret": descifrar(c.secreto_cifrado, "entra") or ""}


def config_buzon(db: Session, b: Buzon) -> dict:
    cfg = descifrar_json(b.config_cifrada, "buzon")
    if b.tipo == "m365" and cfg.get("usar_cuenta_empresa"):
        cfg |= cuenta_empresa(db, b.tenant_id)
    return cfg
