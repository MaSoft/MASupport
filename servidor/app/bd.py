"""Conexión a PostgreSQL con aislamiento entre empresas de soporte.

Cada sesión lleva en ``session.info["tenant_id"]`` la empresa con la que trabaja. Al empezar cada transacción se fija
``app.tenant_id`` (solo para esa transacción) y las políticas de seguridad por filas (RLS) de PostgreSQL dejan ver
únicamente sus filas. Sin empresa fijada no se ve ninguna fila de las tablas de empresa: falla cerrado.
Esto es la segunda capa: el código filtra además por ``tenant_id`` en cada consulta.
"""

from __future__ import annotations

import uuid
from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import ajustes


class Base(DeclarativeBase):
    pass


_motor = None
_fabrica: sessionmaker | None = None


def motor():
    global _motor, _fabrica
    if _motor is None:
        _motor = create_engine(ajustes().database_url, pool_pre_ping=True, future=True)
        # autoflush: una consulta ve lo añadido en la misma transacción (si no, p. ej. el primer mensaje de un ticket
        # recién creado no aparecía y sus adjuntos quedaban sin enlazar).
        _fabrica = sessionmaker(bind=_motor, autoflush=True, expire_on_commit=False, future=True)
    return _motor


def nueva_sesion(tenant_id: uuid.UUID | None = None) -> Session:
    motor()
    s = _fabrica()  # type: ignore[misc]
    if tenant_id is not None:
        s.info["tenant_id"] = tenant_id
    return s


def fijar_tenant(s: Session, tenant_id: uuid.UUID | None) -> None:
    """Cambia la empresa de la sesión. Si ya hay transacción abierta, la fija también en ella."""
    s.info["tenant_id"] = tenant_id
    if s.in_transaction():
        s.execute(text("select set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id) if tenant_id else ""})


@event.listens_for(Session, "after_begin")
def _al_empezar(session: Session, transaction, connection) -> None:  # noqa: ANN001
    t = session.info.get("tenant_id")
    connection.execute(text("select set_config('app.tenant_id', :t, true)"), {"t": str(t) if t else ""})


def get_db() -> Generator[Session, None, None]:
    s = nueva_sesion()
    try:
        yield s
    finally:
        s.close()


@contextmanager
def sesion_de(tenant_id: uuid.UUID | None):
    s = nueva_sesion(tenant_id)
    try:
        yield s
    finally:
        s.close()
