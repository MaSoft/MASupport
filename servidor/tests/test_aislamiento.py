"""Aislamiento entre empresas de soporte con la seguridad por filas de PostgreSQL (segunda capa)."""

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import ProgrammingError, DBAPIError

from app.bd import nueva_sesion
from app.modelos import Contacto, Ticket, Usuario
from app.servicios.tickets import crear_ticket


def test_cada_empresa_solo_ve_lo_suyo(fabrica):
    a = fabrica.empresa("Soporte A", "a.test")
    b = fabrica.empresa("Soporte B", "b.test")
    fabrica.usuario(a, "tecnico", email="pepe@a.es")
    fabrica.usuario(b, "tecnico", email="ana@b.es")
    with nueva_sesion(a.id) as db:
        assert [u.email for u in db.execute(select(Usuario)).scalars()] == ["pepe@a.es"]
    with nueva_sesion(b.id) as db:
        assert [u.email for u in db.execute(select(Usuario)).scalars()] == ["ana@b.es"]


def test_sin_empresa_fijada_no_se_ve_nada(fabrica):
    a = fabrica.empresa()
    fabrica.usuario(a)
    with nueva_sesion() as db:
        assert db.execute(select(Usuario)).scalars().all() == []


def test_no_se_puede_escribir_en_otra_empresa(fabrica):
    a = fabrica.empresa("Soporte A", "a.test")
    b = fabrica.empresa("Soporte B", "b.test")
    db = nueva_sesion(a.id)
    db.add(Contacto(tenant_id=b.id, nombre="Intruso"))
    with pytest.raises(DBAPIError):
        db.commit()
    db.rollback()
    db.close()


def test_el_rol_de_la_aplicacion_no_cambia_estructura(fabrica):
    with nueva_sesion() as db:
        with pytest.raises(ProgrammingError):
            db.execute(text("ALTER TABLE tickets DISABLE ROW LEVEL SECURITY"))


def test_numeracion_por_empresa(fabrica):
    a = fabrica.empresa("Soporte A", "a.test")
    b = fabrica.empresa("Soporte B", "b.test")
    for t in (a, b):
        with nueva_sesion(t.id) as db:
            from app.modelos import Tenant
            ten = db.get(Tenant, t.id)
            n1 = crear_ticket(db, ten, asunto="Uno", cuerpo="x", origen="manual").numero
            n2 = crear_ticket(db, ten, asunto="Dos", cuerpo="x", origen="manual").numero
            db.commit()
            assert (n1, n2) == (1, 2)
    with nueva_sesion(a.id) as db:
        assert db.execute(select(Ticket)).scalars().all().__len__() == 2
