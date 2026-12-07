"""0.19.3 (revisión de seguridad): las páginas de error 403/404 devuelven su conexión de la BD (antes ~15 seguidas agotaban
el grupo de conexiones y el servidor dejaba de responder) y el HTML de un correo se recorta antes de sanearlo."""

import app.bd as bd
from app.servicios.correo_entrante import sanear_html
from tests.test_it import _entrar


def test_errores_no_dejan_conexiones_prestadas(web, fabrica):
    t = fabrica.empresa()
    tecnico = fabrica.usuario(t, "tecnico")
    c = _entrar(web, tecnico, fabrica)
    assert c.get("/admin/ajustes").status_code == 403
    antes = bd.motor().pool.checkedout()
    for ruta in ["/admin/ajustes", "/tickets/999999", "/portal/tickets/1", "/it-cliente/tickets/1"] * 6:
        assert c.get(ruta).status_code in (403, 404)
    assert bd.motor().pool.checkedout() == antes


def test_html_recortado_no_deja_etiquetas_a_medias():
    limpio = sanear_html("x" * 199_990 + '<a href="https://ejemplo.es/muy/largo">enlace</a>')
    assert not limpio.rstrip().endswith('href="https://ejemplo.es/muy')
    assert "<script" not in sanear_html('<p>hola</p><script>alert(1)</script><a href="javascript:alert(1)">x</a>')
    assert "javascript:" not in sanear_html('<a href="javascript:alert(1)">x</a>')


def test_dominio_es_de_quien_lo_verifica(web, fabrica, monkeypatch):
    """Una empresa que solicita un dominio ajeno sin verificarlo ya no bloquea a la dueña: se lo queda quien lo verifica
    primero y la solicitud de la otra se retira; después nadie más puede añadirlo."""
    from types import SimpleNamespace

    import dns.resolver
    from sqlalchemy import select

    from app.bd import nueva_sesion
    from app.modelos import Dominio

    ocupa, duena = fabrica.empresa(nombre="Ocupa", host="ocupa.test"), fabrica.empresa(nombre="Dueña", host="duena.test")
    a = _entrar(web, fabrica.usuario(ocupa, "admin"), fabrica, host="ocupa.test")
    b = _entrar(web, fabrica.usuario(duena, "admin"), fabrica, host="duena.test")
    a.post("/admin/dominios", data={"csrf": a.csrf, "host": "soporte.duena.es", "tipo": "soporte"})
    b.post("/admin/dominios", data={"csrf": b.csrf, "host": "soporte.duena.es", "tipo": "soporte"})
    with nueva_sesion() as db:
        filas = db.execute(select(Dominio).where(Dominio.host == "soporte.duena.es")).scalars().all()
        assert {d.tenant_id for d in filas} == {ocupa.id, duena.id}  # antes la segunda no podía ni añadirlo
        de_b = next(d for d in filas if d.tenant_id == duena.id)
    monkeypatch.setattr(dns.resolver, "resolve", lambda n, ti, lifetime=10: [SimpleNamespace(strings=[f"masupport-verificacion={de_b.token_verificacion}".encode()])])
    b.post(f"/admin/dominios/{de_b.id}/comprobar", data={"csrf": b.csrf})
    with nueva_sesion() as db:
        filas = db.execute(select(Dominio).where(Dominio.host == "soporte.duena.es")).scalars().all()
        assert [(d.tenant_id, d.verificado) for d in filas] == [(duena.id, True)]
    r = a.post("/admin/dominios", data={"csrf": a.csrf, "host": "soporte.duena.es", "tipo": "soporte"}, follow_redirects=True)
    assert "verificado por otra empresa" in r.text
    assert web("soporte.duena.es").get("/login").status_code == 200  # el dominio lleva a la dueña


def test_admin_quita_doble_factor_configurado_y_la_app_deja_de_pedirlo(web, fabrica):
    """0.19.5: desmarcar «Obligatorio» no quita un doble factor ya configurado (la app seguía pidiendo el código); el
    administrador lo quita con «Quitar» en Administración › Doble factor, en cualquier cuenta de su empresa."""
    from app.bd import nueva_sesion
    from app.modelos import Usuario

    t = fabrica.empresa()
    admin = fabrica.usuario(t, "admin", con_2fa=False)
    tec = fabrica.usuario(t, "tecnico", con_2fa=True)  # lo configuró él, sin ser obligatorio
    movil = web()
    r = movil.post("/api/v1/sesion", json={"email": tec.email, "clave": fabrica.clave})
    assert r.status_code == 401 and r.json().get("necesita_codigo")
    a = _entrar(web, admin, fabrica)
    pagina = a.get("/admin/doble-factor").text
    assert f'form="quitar-{tec.id}"' in pagina and f'action="/admin/doble-factor/{tec.id}/quitar"' in pagina
    assert a.post(f"/admin/doble-factor/{tec.id}/quitar", data={"csrf": a.csrf}).status_code == 303
    with nueva_sesion(t.id) as db:
        assert db.get(Usuario, tec.id).totp_activo is False
    r = movil.post("/api/v1/sesion", json={"email": tec.email, "clave": fabrica.clave})
    assert r.status_code == 200 and r.json()["token"]
    # Otra empresa no puede tocar la cuenta.
    otro = _entrar(web, fabrica.usuario(fabrica.empresa(nombre="Dos", host="dos.test"), "admin", con_2fa=False), fabrica, host="dos.test")
    assert otro.post(f"/admin/doble-factor/{admin.id}/quitar", data={"csrf": otro.csrf}).status_code == 404
