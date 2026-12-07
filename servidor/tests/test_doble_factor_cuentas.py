"""Administración decide qué cuentas tienen el doble factor obligatorio. Desde la 0.17.0 (decisión del usuario): de
partida NINGUNA, y se marca o se quita en cualquier cuenta, también en la del administrador."""

from app.bd import nueva_sesion
from app.modelos import Usuario
from tests.test_it import _entrar
from tests.test_pantallas import _ok


def test_doble_factor_obligatorio_por_cuenta(web, fabrica):
    t = fabrica.empresa()
    admin = fabrica.usuario(t, "admin", nombre="Admin Uno")
    admin2 = fabrica.usuario(t, "admin", nombre="Admin Dos", con_2fa=False)
    coord = fabrica.usuario(t, "coordinador", nombre="Coord Uno", con_2fa=False)
    tec = fabrica.usuario(t, "tecnico", nombre="Tec Uno")
    a = _entrar(web, admin, fabrica)
    pagina = _ok(a, "/admin/doble-factor").text
    # De partida no se exige a nadie y ninguna casilla está bloqueada (tampoco la del administrador).
    assert "checked" not in pagina.split("<tbody>", 1)[1] and "disabled" not in pagina and "Siempre" not in pagina
    assert f'value="{admin2.id}"' in pagina

    # Sin marca, el coordinador y el administrador sin 2FA entran sin tener que activarlo.
    c = _entrar(web, coord, fabrica)
    assert c.get("/tickets", follow_redirects=False).status_code == 200
    a2 = _entrar(web, admin2, fabrica)
    assert a2.get("/admin", follow_redirects=False).status_code == 200

    # Se lo exigimos al técnico y al segundo administrador: tienen que activarlo.
    r = a.post("/admin/doble-factor", data={"csrf": a.csrf, "obligatorio": [str(tec.id), str(admin2.id)]})
    assert r.status_code == 303
    with nueva_sesion(t.id) as db:
        assert db.get(Usuario, tec.id).exige_2fa is True and db.get(Usuario, admin2.id).exige_2fa is True
        assert db.get(Usuario, coord.id).exige_2fa is None
    tc = _entrar(web, tec, fabrica)
    r = tc.get("/tickets", follow_redirects=False)
    assert r.status_code == 303 and "/perfil/doble-factor" in r.headers["location"]
    r = a2.get("/admin", follow_redirects=False)
    assert r.status_code == 303 and "/perfil/doble-factor" in r.headers["location"]
    assert web().post("/api/v1/sesion", json={"email": tec.email, "clave": fabrica.clave}).status_code == 403

    # Y se les puede volver a quitar (vuelve a «según el rol», que hoy es no).
    a.post("/admin/doble-factor", data={"csrf": a.csrf})
    with nueva_sesion(t.id) as db:
        assert db.get(Usuario, tec.id).exige_2fa is None and db.get(Usuario, admin2.id).exige_2fa is None
    assert a2.get("/admin", follow_redirects=False).status_code == 200
    assert "Doble factor" in _ok(a, "/admin/usuarios").text

    # Solo el administrador.
    assert c.get("/admin/doble-factor", follow_redirects=False).status_code in (303, 403, 404)
