"""Migraciones con el rol PROPIETARIO (DATABASE_URL_MIGRACIONES); la aplicación usa un rol sin BYPASSRLS."""

from alembic import context
from sqlalchemy import create_engine

from app import modelos  # noqa: F401  (registra las tablas)
from app.bd import Base
from app.config import ajustes

objetivo = Base.metadata


def run_migrations_online() -> None:
    a = ajustes()
    motor = create_engine(a.database_url_migraciones or a.database_url, future=True)
    with motor.connect() as conexion:
        context.configure(connection=conexion, target_metadata=objetivo, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    raise SystemExit("Solo migraciones en línea")
run_migrations_online()
