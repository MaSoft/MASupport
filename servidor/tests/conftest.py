"""Pruebas contra PostgreSQL REAL (contenedor masupport-pg-test, puerto 55433): la seguridad por filas no existe en
SQLite. La aplicación se conecta con el rol sin privilegios (masupport_app), igual que en producción."""

import os
import tempfile

os.environ.update({
    "APP_ENV": "development",
    "APP_SECRET_KEY": "clave-de-pruebas-no-usar-en-produccion-aaaaaaaa",
    "JWT_SECRET_KEY": "clave-jwt-de-pruebas-no-usar-en-produccion-bbbb",
    "DATABASE_URL": os.environ.get("TEST_DATABASE_URL", "postgresql+psycopg://masupport_app:app_dev@127.0.0.1:55433/masupport_test"),
    "DATABASE_URL_MIGRACIONES": os.environ.get("TEST_DATABASE_URL_MIG", "postgresql+psycopg://masupport_owner:owner_dev@127.0.0.1:55433/masupport_test"),
    "PLATAFORMA_HOST": "plataforma.test",
    "ESQUEMA_PUBLICO": "http",
    "ALMACEN_RUTA": tempfile.mkdtemp(prefix="masupport_almacen_"),
})

import uuid  # noqa: E402

import pytest  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from app.config import ajustes  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _esquema():
    from alembic import command
    from alembic.config import Config

    motor = create_engine(ajustes().database_url_migraciones)
    with motor.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public; GRANT USAGE ON SCHEMA public TO masupport_app"))
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "migrations"))
    command.upgrade(cfg, "head")
    yield


SUPER = os.environ.get("TEST_DATABASE_URL_SUPER", "postgresql+psycopg://owner:owner@127.0.0.1:55433/masupport_test")


@pytest.fixture(autouse=True)
def _sin_proveedor_de_ia(monkeypatch):
    """Ninguna prueba llama de verdad a un proveedor de IA: las que lo necesitan lo simulan (fixture ia_simulada)."""
    from app.servicios import ia

    def bloqueado(*_a, **_k):
        raise ia.ErrorIA("Sin proveedor de IA en las pruebas")

    monkeypatch.setattr(ia, "_enviar", bloqueado)


@pytest.fixture(autouse=True)
def _limpiar():
    from app.limites import limitador
    limitador.reset()
    yield
    # Una petición que falla dentro del TestClient puede dejar su conexión a medias: se cierran todas antes de vaciar.
    import app.bd as bd
    if bd._motor is not None:
        bd._motor.dispose()
    with create_engine(SUPER, isolation_level="AUTOCOMMIT").connect() as c:
        c.execute(text("select pg_terminate_backend(pid) from pg_stat_activity where datname = current_database() and pid <> pg_backend_pid()"))
    motor = create_engine(ajustes().database_url_migraciones)
    with motor.begin() as c:
        tablas = c.execute(text("select tablename from pg_tables where schemaname='public' and tablename <> 'alembic_version'")).scalars().all()
        c.execute(text("TRUNCATE " + ", ".join(tablas) + " CASCADE"))


@pytest.fixture
def fabrica():
    """Crea empresas de soporte con su dominio y personas para las pruebas."""
    from app.bd import nueva_sesion
    from app.modelos import Dominio, Tenant, Usuario
    from app.seguridad.claves import hash_contrasena, nueva_semilla_totp
    from app.seguridad.cifrado import cifrar

    class Fabrica:
        clave = "ClaveDePrueba-2026!"

        def empresa(self, nombre="Soporte Uno", host="uno.test", **kw):
            db = nueva_sesion()
            t = Tenant(nombre=nombre, slug=nombre.lower().replace(" ", "-") + uuid.uuid4().hex[:4], **kw)
            db.add(t)
            db.flush()
            db.add(Dominio(tenant_id=t.id, host=host, verificado=True, token_verificacion="x", principal=True))
            db.commit()
            db.close()
            return t

        def usuario(self, tenant, rol="tecnico", email=None, nombre=None, con_2fa=None, **kw):
            db = nueva_sesion(tenant.id)
            u = Usuario(tenant_id=tenant.id, email=email or f"{rol}{uuid.uuid4().hex[:5]}@ejemplo.es",
                        nombre=nombre or rol.capitalize(), rol=rol, password_hash=hash_contrasena(self.clave), **kw)
            if con_2fa if con_2fa is not None else rol in ("admin", "coordinador"):
                u.totp_secreto = cifrar(nueva_semilla_totp(), "totp")
                u.totp_activo = True
            db.add(u)
            db.commit()
            db.close()
            return u

    return Fabrica()


@pytest.fixture
def web():
    from fastapi.testclient import TestClient

    from app.main import app

    def cliente(host="uno.test"):
        return TestClient(app, base_url=f"http://{host}", follow_redirects=False)

    return cliente
