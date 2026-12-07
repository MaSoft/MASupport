"""0.19.2: reiniciar el entorno de pruebas (scripts/reiniciar_demo.py). Borra los datos de UNA empresa, conserva su
configuración, la numeración y los administradores que no son buzones de prueba, no toca otras empresas y se puede repetir."""

import sys

import pytest
from sqlalchemy import func, select

from app.bd import fijar_tenant, nueva_sesion
from app.modelos import AvisoConflicto, Buzon, ContadorTicket, Fichaje, Ticket, Usuario
from app.seguridad.cifrado import cifrar_json
from scripts import reiniciar_demo as rd


def _lanzar(monkeypatch, host, respuesta):
    monkeypatch.setattr(sys, "argv", ["reiniciar_demo", host])
    monkeypatch.setattr("builtins.input", lambda _texto="": respuesta)
    rd.main()


def _contar(tid, modelo, *cond):
    with nueva_sesion(tid) as db:
        fijar_tenant(db, tid)
        return db.execute(select(func.count()).select_from(modelo).where(modelo.tenant_id == tid, *cond)).scalar()


def test_reiniciar_borra_conserva_y_se_repite(fabrica, monkeypatch, capsys):
    t = fabrica.empresa(nombre="Masoft Pruebas", host="soporte.demo.test")
    admin = fabrica.usuario(t, "admin", email="admin@masoft.es")
    fabrica.usuario(t, "tecnico", email="prueba4@masoft.es", nombre="Técnico de la demo antigua")
    otra = fabrica.empresa(nombre="Otra", host="otra.test")
    ajeno = fabrica.usuario(otra, "tecnico", email="prueba4@masoft.es")
    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        db.add(Buzon(tenant_id=t.id, nombre="Soporte", direccion="prueba0@masoft.es", tipo="imap", activo=False, para_envio=True,
                     config_cifrada=cifrar_json({"usuario": "prueba0@masoft.es", "clave": "x"}, "buzon")))
        db.add(ContadorTicket(tenant_id=t.id, ultimo=1500))
        db.commit()

    with pytest.raises(SystemExit):
        _lanzar(monkeypatch, "soporte.demo.test", "Otro nombre")
    assert _contar(t.id, Usuario) == 2  # sin confirmar no se borra nada

    for _ in range(2):  # se puede repetir
        _lanzar(monkeypatch, "soporte.demo.test", "Masoft Pruebas")
    salida = capsys.readouterr().out
    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        emails = {u.email: u.rol for u in db.execute(select(Usuario).where(Usuario.tenant_id == t.id)).scalars()}
        numeros = [n for (n,) in db.execute(select(Ticket.numero).where(Ticket.tenant_id == t.id))]
        assert db.get(Usuario, admin.id) is not None
    assert emails["admin@masoft.es"] == "admin" and emails["prueba1@masoft.es"] == "admin"
    assert emails["prueba12@masoft.es"] == emails["prueba13@masoft.es"] == "it_interino"
    assert "prueba0@masoft.es" not in emails and len([e for e in emails if e.startswith("prueba")]) == 16
    assert min(numeros) > 1500  # la numeración sigue: un correo antiguo «[#N]» no cae en un ticket nuevo
    assert _contar(t.id, Buzon) == 1 and _contar(t.id, AvisoConflicto) == 1 and _contar(t.id, Fichaje) > 0
    for clave in ("prueba1@masoft.es", "prueba16@masoft.es"):
        assert clave in salida
    # La otra empresa, intacta.
    with nueva_sesion(otra.id) as db:
        fijar_tenant(db, otra.id)
        assert db.get(Usuario, ajeno.id) is not None
