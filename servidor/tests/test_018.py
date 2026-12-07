"""0.18.0: dominio de usuarios (opcional) con portada propia, además del de soporte.

- Por el de usuarios solo entran clientes y el IT interino; el personal se redirige al de soporte (que se le indica).
- Con dominio de usuarios, el cliente que entra por el de soporte se redirige al suyo. El IT interino entra por los dos.
- Los correos a los clientes llevan el dominio de usuarios; los del equipo, el de soporte.
- Cronómetros va justo debajo de Tickets en el menú.
"""

import re

import pyotp
from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Contacto, CorreoSaliente, Dominio, Empresa, Tenant, Usuario
from app.seguridad.cifrado import descifrar
from app.servicios import tickets as svc
from tests.test_it import _entrar
from tests.test_pantallas import _ok

USUARIOS = "clientes.test"


def _con_dominio_usuarios(fabrica, verificado=True):
    t = fabrica.empresa()
    with nueva_sesion() as db:
        db.add(Dominio(tenant_id=t.id, host=USUARIOS, verificado=verificado, token_verificacion="y", tipo="usuarios"))
        db.commit()
    with nueva_sesion(t.id) as db:
        e = Empresa(tenant_id=t.id, nombre="Cliente Alfa")
        db.add(e)
        db.flush()
        c = Contacto(tenant_id=t.id, nombre="Ana", email="ana@alfa.es", empresa_id=e.id)
        db.add(c)
        db.commit()
        eid, cid = e.id, c.id
    return t, eid, cid


def _login(web, host, u, fabrica):
    c = web(host)
    csrf = re.search(r'name="csrf" value="([^"]+)"', c.get("/login").text).group(1)
    r = c.post("/login", data={"email": u.email, "clave": fabrica.clave, "csrf": csrf})
    if r.status_code == 303 and r.headers["location"] == "/login/doble-factor":
        r = c.post("/login/doble-factor", data={"codigo": pyotp.TOTP(descifrar(u.totp_secreto, "totp")).now(), "csrf": csrf})
    c.csrf = csrf
    return c, r


def test_portada_de_usuarios_sin_nada_del_equipo(web, fabrica):
    t, _, _ = _con_dominio_usuarios(fabrica)
    portada = _ok(web(USUARIOS), "/login").text
    assert "Atención al usuario" in portada and "Abrir una incidencia" in portada
    assert "Aplicación móvil" not in portada and "Asistencia in situ" not in portada and "Pedidos de material" not in portada
    soporte = _ok(web(), "/login").text
    assert "Aplicación móvil" in soporte and "Atención al usuario" not in soporte
    # Título y texto propios desde Administración › Dominios
    admin = fabrica.usuario(t, "admin")
    a = _entrar(web, admin, fabrica)
    pagina = _ok(a, "/admin/dominios").text
    assert "Portada del dominio de usuarios" in pagina and 'value="usuarios"' not in pagina  # ya hay uno: no se ofrece otro
    a.post("/admin/dominios/portada", data={"csrf": a.csrf, "portada_titulo": "Ayuda de Masoft", "portada_texto": "Cuéntanos qué pasa"})
    portada = _ok(web(USUARIOS), "/login").text
    assert "Ayuda de Masoft" in portada and "Cuéntanos qué pasa" in portada


def test_personal_se_redirige_al_de_soporte(web, fabrica):
    t, _, _ = _con_dominio_usuarios(fabrica)
    for rol in ("tecnico", "admin", "coordinador", "administracion"):
        u = fabrica.usuario(t, rol)
        c, r = _login(web, USUARIOS, u, fabrica)
        assert r.status_code == 303 and r.headers["location"] == "http://uno.test/login?desde=usuarios", rol
        assert c.get("/inicio").status_code == 303 and c.get("/inicio").headers["location"].startswith("/login"), rol  # sin sesión allí
    aviso = _ok(web(), "/login?desde=usuarios").text
    assert "Has usado una dirección errónea de acceso. Por favor, debes utilizar esta: uno.test" in aviso
    # Por el de soporte entra normal
    u = fabrica.usuario(t, "tecnico")
    c, r = _login(web, "uno.test", u, fabrica)
    assert r.status_code == 303 and r.headers["location"] == "/inicio"


def test_cliente_va_al_de_usuarios_e_it_interino_por_los_dos(web, fabrica):
    t, eid, cid = _con_dominio_usuarios(fabrica)
    cli = fabrica.usuario(t, "cliente", email="ana@alfa.es", contacto_id=cid)
    c, r = _login(web, USUARIOS, cli, fabrica)
    assert r.status_code == 303 and r.headers["location"] == "/portal"
    assert c.get("/portal").status_code == 200
    c2, r = _login(web, "uno.test", cli, fabrica)
    assert r.status_code == 303 and r.headers["location"] == f"http://{USUARIOS}/login?desde=soporte"
    assert f"debes utilizar esta: {USUARIOS}" in _ok(web(USUARIOS), "/login?desde=soporte").text
    # 0.19.7: con la sesión ya abierta en el de usuarios, el aviso sale en el portal (antes se perdía)
    c, _ = _login(web, USUARIOS, cli, fabrica)
    r = c.get("/login?desde=soporte")
    assert r.status_code == 303 and r.headers["location"] == "/portal"
    assert f"debes utilizar esta: {USUARIOS}" in _ok(c, "/portal").text
    assert "dirección errónea" not in _ok(c, "/portal").text  # solo una vez
    # 0.19.7: el navegador solo sigue esa redirección si la CSP de la página de acceso admite el otro dominio
    # (form-action); sin ello Chrome la cortaba en silencio. Los de otras empresas no entran nunca.
    for host, otro in (("uno.test", USUARIOS), (USUARIOS, "uno.test")):
        for ruta in ("/login", "/login/doble-factor"):
            csp = web(host).get(ruta).headers["content-security-policy"]
            accion = csp.split("form-action")[1].split(";")[0]
            assert f"://{otro}" in accion, (host, ruta)
    fabrica.empresa("Ajena", host="ajena.test")
    assert "ajena.test" not in web("uno.test").get("/login").headers["content-security-policy"]
    assert "uno.test" not in web("uno.test").get("/tickets").headers["content-security-policy"].split("form-action")[1].split(";")[0]
    it =fabrica.usuario(t, "it_interino", empresa_id=eid)
    for host in (USUARIOS, "uno.test"):
        c, r = _login(web, host, it, fabrica)
        assert r.status_code == 303 and r.headers["location"] == "/inicio", host
        assert c.get("/it-cliente").status_code == 200, host


def test_sin_dominio_de_usuarios_verificado_todo_sigue_igual(web, fabrica):
    t, _, cid = _con_dominio_usuarios(fabrica, verificado=False)
    cli = fabrica.usuario(t, "cliente", email="ana@alfa.es", contacto_id=cid)
    c, r = _login(web, "uno.test", cli, fabrica)
    assert r.status_code == 303 and r.headers["location"] == "/portal"


def test_correos_al_dominio_de_quien_los_recibe(web, fabrica):
    t, eid, cid = _con_dominio_usuarios(fabrica)
    tec = fabrica.usuario(t, "tecnico", nombre="Técnica")
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        tk = svc.crear_ticket(db, ten, asunto="Impresora", cuerpo="No imprime", origen="portal", contacto=db.get(Contacto, cid),
                              avisar_cliente=True)
        svc.responder(db, ten, tk, "Ya lo miramos", usuario=db.get(Usuario, tec.id))
        db.commit()
        cuerpos = [c.cuerpo for c in db.execute(select(CorreoSaliente).where(CorreoSaliente.para == "ana@alfa.es")).scalars()]
    assert cuerpos and all(f"http://{USUARIOS}/portal/tickets/" in x for x in cuerpos) and not any("uno.test" in x for x in cuerpos)
    # Invitaciones: el cliente al de usuarios, el equipo al de soporte
    admin = fabrica.usuario(t, "admin")
    a = _entrar(web, admin, fabrica)
    a.post(f"/contactos/{cid}/portal", data={"csrf": a.csrf})
    a.post("/admin/usuarios/nuevo", data={"csrf": a.csrf, "nombre": "Nuevo", "email": "nuevo@soporte.es", "rol": "tecnico"})
    with nueva_sesion(t.id) as db:
        de = lambda para: " ".join(c.cuerpo for c in db.execute(select(CorreoSaliente).where(CorreoSaliente.para == para)).scalars())  # noqa: E731
        assert f"http://{USUARIOS}/invitacion/" in de("ana@alfa.es")
        assert "http://uno.test/invitacion/" in de("nuevo@soporte.es") and USUARIOS not in de("nuevo@soporte.es")


def test_dominios_principal_y_quitar(web, fabrica):
    t, _, _ = _con_dominio_usuarios(fabrica)
    admin = fabrica.usuario(t, "admin")
    a = _entrar(web, admin, fabrica)
    with nueva_sesion() as db:
        du = db.execute(select(Dominio).where(Dominio.host == USUARIOS)).scalar_one()
        ds = db.execute(select(Dominio).where(Dominio.host == "uno.test")).scalar_one()
        du_id, ds_id = du.id, ds.id
    a.post(f"/admin/dominios/{du_id}/principal", data={"csrf": a.csrf})  # el de usuarios no puede ser el principal
    a.post("/admin/dominios", data={"csrf": a.csrf, "host": "otro-clientes.es", "tipo": "usuarios"})  # solo uno
    with nueva_sesion() as db:
        assert db.get(Dominio, du_id).principal is False and db.get(Dominio, ds_id).principal is True
        assert db.execute(select(Dominio).where(Dominio.host == "otro-clientes.es")).scalar_one_or_none() is None


def test_cronometros_debajo_de_tickets(web, fabrica):
    t = fabrica.empresa()
    for rol in ("tecnico", "supervisor", "coordinador", "admin"):
        c = _entrar(web, fabrica.usuario(t, rol), fabrica)
        menu = _ok(c, "/tickets").text.split('<nav>', 1)[1].split("</nav>", 1)[0]
        enlaces = re.findall(r'<a href="([^"]+)"', menu)
        assert enlaces[enlaces.index("/tickets") + 1] == "/tiempo/cronometros", rol
