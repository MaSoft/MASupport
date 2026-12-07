"""Registro de auditoría (RGPD art. 32.1.d y 5.2: poder demostrar quién hizo qué). Solo se añade, nunca se cambia."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.modelos import Auditoria, AuditoriaPlataforma

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from app.contexto import Sesion


def auditar(s: "Sesion", accion: str, objeto: str = "", objeto_id: object = "", **detalle) -> None:
    s.db.add(Auditoria(tenant_id=s.tid, usuario_id=s.uid, usuario_nombre=s.usuario.nombre, accion=accion,
                       objeto=objeto, objeto_id=str(objeto_id or ""), detalle=detalle, ip=s.ip))


def auditar_sin_sesion(db: "Session", tenant_id, accion: str, ip: str | None = None, usuario=None, **detalle) -> None:
    db.add(Auditoria(tenant_id=tenant_id, usuario_id=getattr(usuario, "id", None),
                     usuario_nombre=getattr(usuario, "nombre", ""), accion=accion, detalle=detalle, ip=ip))


def auditar_plataforma(db: "Session", superadmin_id, accion: str, ip: str | None = None, **detalle) -> None:
    db.add(AuditoriaPlataforma(superadmin_id=superadmin_id, accion=accion, detalle=detalle, ip=ip))
