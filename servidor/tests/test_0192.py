"""0.19.2: el TXT de verificación del dominio vale en «_masupport.<dominio>» o, si el panel de DNS no admite el guion bajo
o registros por debajo de un CNAME (algunos paneles de DNS con tecnicos.masoft.es), en «masupport-<dominio>»."""

from types import SimpleNamespace

import dns.resolver
from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Dominio
from app.servicios.dominios import nombres_verificacion
from tests.test_it import _entrar
from tests.test_pantallas import _ok


def test_nombres_de_verificacion():
    assert nombres_verificacion("tecnicos.masoft.es") == ["_masupport.tecnicos.masoft.es", "masupport-tecnicos.masoft.es"]
    assert nombres_verificacion("empresa.es") == ["_masupport.empresa.es", "masupport.empresa.es"]


def test_verifica_con_el_nombre_alternativo(web, fabrica, monkeypatch):
    t = fabrica.empresa()
    admin = fabrica.usuario(t, "admin")
    a = _entrar(web, admin, fabrica)
    a.post("/admin/dominios", data={"csrf": a.csrf, "host": "tecnicos.masoft.es", "tipo": "soporte"})
    with nueva_sesion(t.id) as db:
        d = db.execute(select(Dominio).where(Dominio.host == "tecnicos.masoft.es")).scalar_one()
        did, token = d.id, d.token_verificacion
    pantalla = _ok(a, "/admin/dominios").text
    assert "_masupport.tecnicos.masoft.es" in pantalla and "masupport-tecnicos.masoft.es" in pantalla
    consultados = []

    def resolver(nombre, tipo, lifetime=10):
        consultados.append(nombre)
        if nombre == "masupport-tecnicos.masoft.es":
            return [SimpleNamespace(strings=[f"masupport-verificacion={token}".encode()])]
        raise dns.resolver.NXDOMAIN()
    monkeypatch.setattr(dns.resolver, "resolve", resolver)
    a.post(f"/admin/dominios/{did}/comprobar", data={"csrf": a.csrf})
    assert consultados[:2] == ["_masupport.tecnicos.masoft.es", "masupport-tecnicos.masoft.es"]  # luego, el CNAME
    with nueva_sesion(t.id) as db:
        assert db.get(Dominio, did).verificado is True


def test_valor_equivocado_no_verifica(web, fabrica, monkeypatch):
    t = fabrica.empresa()
    a = _entrar(web, fabrica.usuario(t, "admin"), fabrica)
    a.post("/admin/dominios", data={"csrf": a.csrf, "host": "otro.masoft.es", "tipo": "soporte"})
    with nueva_sesion(t.id) as db:
        did = db.execute(select(Dominio.id).where(Dominio.host == "otro.masoft.es")).scalar_one()
    monkeypatch.setattr(dns.resolver, "resolve", lambda n, ti, lifetime=10: [SimpleNamespace(strings=[b"masupport-verificacion=otro"])])
    a.post(f"/admin/dominios/{did}/comprobar", data={"csrf": a.csrf})
    with nueva_sesion(t.id) as db:
        assert db.get(Dominio, did).verificado is False
