"""Seguridad de la web: CSRF, cabeceras, bloqueo por intentos, doble factor obligatorio, cookies entre dominios,
enlaces de un uso, adjuntos y textos que no se ejecutan."""

import re

import pyotp
from sqlalchemy import select, text

from app.bd import nueva_sesion
from app.modelos import Contacto, Tenant, TokenAcceso, Usuario
from app.seguridad.cifrado import descifrar
from app.servicios.tickets import crear_ticket


def _csrf(c, url="/login"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).text).group(1)


def _entrar(c, email, clave, u=None):
    csrf = _csrf(c)
    r = c.post("/login", data={"email": email, "clave": clave, "csrf": csrf})
    if r.status_code == 303 and r.headers["location"] == "/login/doble-factor":
        r = c.post("/login/doble-factor", data={"codigo": pyotp.TOTP(descifrar(u.totp_secreto, "totp")).now(), "csrf": csrf})
    return r, csrf


def test_post_sin_csrf_se_rechaza(web, fabrica):
    t = fabrica.empresa()
    u = fabrica.usuario(t, "tecnico", email="t@x.es")
    c = web()
    r = c.post("/login", data={"email": "t@x.es", "clave": fabrica.clave})
    assert r.status_code == 403
    _entrar(c, "t@x.es", fabrica.clave, u)
    assert c.post("/perfil/datos", data={"nombre": "Otro"}).status_code == 403
    assert c.post("/perfil/datos", data={"nombre": "Otro", "csrf": "x" * 40}).status_code == 403


def test_cabeceras_de_seguridad(web, fabrica):
    fabrica.empresa()
    r = web().get("/login")
    h = r.headers
    assert "script-src 'self'" in h["content-security-policy"] and "unsafe-inline" not in h["content-security-policy"].split("style-src")[0]
    assert h["x-frame-options"] == "DENY" and h["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in h["content-security-policy"]


def test_dominio_desconocido(web, fabrica):
    fabrica.empresa()
    assert web("otro.test").get("/login").status_code == 404


def test_bloqueo_tras_cinco_fallos(web, fabrica):
    t = fabrica.empresa()
    fabrica.usuario(t, "tecnico", email="t@x.es")
    c = web()
    csrf = _csrf(c)
    for _ in range(5):
        assert c.post("/login", data={"email": "t@x.es", "clave": "mal-mal-mal-mal", "csrf": csrf}).status_code == 401
    r = c.post("/login", data={"email": "t@x.es", "clave": fabrica.clave, "csrf": csrf})
    assert r.status_code == 429


def test_respuesta_igual_si_no_existe(web, fabrica):
    fabrica.empresa()
    c = web()
    csrf = _csrf(c)
    r = c.post("/login", data={"email": "nadie@x.es", "clave": "loquesea-loquesea", "csrf": csrf})
    assert r.status_code == 401 and "Correo o contraseña incorrectos" in r.text


def test_admin_sin_doble_factor_solo_puede_activarlo(web, fabrica):
    """Con el doble factor marcado como obligatorio en su cuenta (de partida no lo es para nadie desde la 0.17.0)."""
    t = fabrica.empresa()
    u = fabrica.usuario(t, "admin", email="a@x.es", con_2fa=False, exige_2fa=True)
    c = web()
    r, _ = _entrar(c, "a@x.es", fabrica.clave, u)
    assert r.status_code == 303
    r = c.get("/inicio")
    assert r.status_code == 303 and r.headers["location"].startswith("/perfil/doble-factor")
    assert c.get("/perfil/doble-factor").status_code == 200


def test_cookie_de_otra_empresa_no_vale(web, fabrica):
    a = fabrica.empresa("A", "a.test")
    fabrica.empresa("B", "b.test")
    u = fabrica.usuario(a, "tecnico", email="t@a.es")
    ca = web("a.test")
    _entrar(ca, "t@a.es", fabrica.clave, u)
    cookie = ca.cookies.get("mas_sesion")
    cb = web("b.test")
    cb.cookies.set("mas_sesion", cookie)
    assert cb.get("/inicio").status_code == 303


def test_cerrar_todas_las_sesiones(web, fabrica):
    t = fabrica.empresa()
    u = fabrica.usuario(t, "tecnico", email="t@x.es")
    c1, c2 = web(), web()
    _, csrf = _entrar(c1, "t@x.es", fabrica.clave, u)
    _entrar(c2, "t@x.es", fabrica.clave, u)
    import time
    time.sleep(1.1)
    assert c1.post("/perfil/cerrar-sesiones", data={"csrf": csrf}).status_code == 303
    assert c2.get("/inicio").status_code == 303


def test_invitacion_de_un_solo_uso(web, fabrica):
    t = fabrica.empresa()
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        u = Usuario(tenant_id=t.id, email="nuevo@x.es", nombre="Nuevo Técnico", rol="tecnico")
        db.add(u)
        db.flush()
        from app.rutas.acceso import crear_token_acceso
        token = crear_token_acceso(db, ten, u, "invitacion", 72)
        db.commit()
    c = web()
    csrf = _csrf(c, f"/invitacion/{token}")
    r = c.post(f"/invitacion/{token}", data={"clave": "corta", "clave2": "corta", "acepto": "1", "csrf": csrf})
    assert r.status_code == 400
    r = c.post(f"/invitacion/{token}", data={"clave": "Una frase larga y segura 2026", "clave2": "Una frase larga y segura 2026", "acepto": "1", "csrf": csrf})
    assert r.status_code == 303
    assert web().get(f"/invitacion/{token}").status_code == 410
    with nueva_sesion(t.id) as db:
        assert db.execute(select(TokenAcceso)).scalar_one().usado


def test_recuperar_no_revela_si_existe(web, fabrica):
    fabrica.empresa()
    c = web()
    csrf = _csrf(c, "/recuperar")
    r1 = c.post("/recuperar", data={"email": "nadie@x.es", "csrf": csrf})
    assert r1.status_code == 200 and "Si el correo está dado de alta" in r1.text


def test_texto_malicioso_no_se_ejecuta(web, fabrica):
    t = fabrica.empresa()
    u = fabrica.usuario(t, "admin", email="a@x.es")
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        tk = crear_ticket(db, ten, asunto='<script>alert(1)</script>', cuerpo='<img src=x onerror=alert(1)>', origen="manual", avisar_cliente=False)
        db.commit()
        numero = tk.numero
    c = web()
    _entrar(c, "a@x.es", fabrica.clave, u)
    r = c.get(f"/tickets/{numero}")
    assert "<script>alert(1)</script>" not in r.text and "&lt;script&gt;" in r.text
    assert "<img src=x onerror" not in r.text


def test_adjunto_interno_no_lo_ve_el_cliente(web, fabrica):
    from app.servicios import adjuntos
    from app.servicios.tickets import responder
    t = fabrica.empresa()
    staff = fabrica.usuario(t, "admin", email="a@x.es")
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        co = Contacto(tenant_id=t.id, nombre="Cliente", email="cli@x.es")
        db.add(co)
        db.flush()
        cu = Usuario(tenant_id=t.id, email="cli@x.es", nombre="Cliente", rol="cliente", contacto_id=co.id, password_hash=staff.password_hash)
        db.add(cu)
        tk = crear_ticket(db, ten, asunto="A", cuerpo="b", origen="portal", contacto=co, avisar_cliente=False)
        db.flush()
        m = responder(db, ten, tk, "nota", usuario=db.get(Usuario, staff.id), interno=True, avisar=False)
        db.flush()
        a = adjuntos.guardar(db, ten, "secreto.txt", b"dato interno", ticket_id=tk.id, mensaje_id=m.id, interno=True)
        db.commit()
        aid = a.id
    c = web()
    _entrar(c, "cli@x.es", fabrica.clave)
    assert c.get(f"/adjuntos/{aid}").status_code == 404
    c2 = web()
    _entrar(c2, "a@x.es", fabrica.clave, staff)
    r = c2.get(f"/adjuntos/{aid}")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]


def test_adjunto_peligroso_rechazado(fabrica):
    from app.servicios import adjuntos
    t = fabrica.empresa()
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        for nombre, datos in [("virus.exe", b"MZ"), ("pagina.html", b"<script>"), ("dibujo.svg", b"<svg onload=x>"), ("foto.png", b"no es png")]:
            try:
                adjuntos.guardar(db, ten, nombre, datos)
                raise AssertionError(nombre)
            except adjuntos.AdjuntoNoValido:
                pass


def test_errores_no_dejan_conexiones_abiertas(web, fabrica):
    fabrica.empresa()
    c = web()
    for _ in range(5):
        c.get("/tickets/999999")
    with nueva_sesion() as db:
        colgadas = db.execute(text("select count(*) from pg_stat_activity where datname = current_database() and state = 'idle in transaction'")).scalar()
    assert colgadas == 0


def test_confiar_en_este_dispositivo(web, fabrica):
    """Tras el código con «confiar», el mismo navegador entra sin código; otro no; se revoca al cerrar todas las
    sesiones y al cambiar el doble factor; con 0 días no se ofrece."""
    import pyotp
    from app.seguridad.cifrado import cifrar, descifrar
    from app.seguridad.claves import nueva_semilla_totp
    t = fabrica.empresa()
    u = fabrica.usuario(t, "coordinador")

    def login(c, codigo=None, confiar=False):
        for k in [k for k in c.cookies if "sesion" in k]:
            c.cookies.delete(k)
        csrf = re.search(r'name="csrf" value="([^"]+)"', c.get("/login").text).group(1)
        r = c.post("/login", data={"email": u.email, "clave": fabrica.clave, "csrf": csrf})
        if r.headers["location"] == "/login/doble-factor" and codigo:
            assert "Confiar en este dispositivo 30 días" in c.get("/login/doble-factor").text
            r = c.post("/login/doble-factor", data={"codigo": codigo(), "csrf": csrf, "confiar": "1" if confiar else ""})
        c.csrf = csrf
        return r.headers["location"]

    def codigo():
        with nueva_sesion(t.id) as db:
            return pyotp.TOTP(descifrar(db.get(Usuario, u.id).totp_secreto, "totp")).now()

    a = web()
    assert login(a, codigo, confiar=True) == "/inicio"
    assert login(a) == "/inicio"  # sin código
    assert login(web()) == "/login/doble-factor"  # otro navegador
    with nueva_sesion(t.id) as db:
        from app.modelos import Auditoria
        assert db.execute(select(Auditoria).where(Auditoria.accion == "doble_factor_dispositivo_de_confianza")).scalars().first()
    # Cerrar todas las sesiones: deja de ser de confianza
    login(a, codigo)
    assert a.post("/perfil/cerrar-sesiones", data={"csrf": a.csrf}).status_code == 303
    import time
    time.sleep(1.1)
    assert login(a) == "/login/doble-factor"
    login(a, codigo, confiar=True)
    # Cambiar la contraseña desde el perfil: deja de valer
    assert a.post("/perfil/clave", data={"csrf": a.csrf, "actual": fabrica.clave, "clave": "OtraClave-Segura-2026!",
                                         "clave2": "OtraClave-Segura-2026!"}).status_code == 303
    fabrica.clave_antigua, fabrica.clave = fabrica.clave, "OtraClave-Segura-2026!"
    assert login(a) == "/login/doble-factor"
    login(a, codigo, confiar=True)
    assert login(a) == "/inicio"
    # Cambiar el doble factor: tampoco vale
    with nueva_sesion(t.id) as db:
        db.get(Usuario, u.id).totp_secreto = cifrar(nueva_semilla_totp(), "totp")
        db.commit()
    assert login(a) == "/login/doble-factor"
    # Con 0 días no se ofrece ni se respeta
    with nueva_sesion(t.id) as db:
        from app.modelos import Tenant
        ten = db.get(Tenant, t.id)
        ten.ajustes = {**(ten.ajustes or {}), "confiar_dispositivo_dias": 0}
        db.commit()
    b = web()
    csrf = re.search(r'name="csrf" value="([^"]+)"', b.get("/login").text).group(1)
    b.post("/login", data={"email": u.email, "clave": fabrica.clave, "csrf": csrf})
    assert "Confiar en este dispositivo" not in b.get("/login/doble-factor").text


def test_tema_oscuro_y_cookies_declaradas(web, fabrica):
    t = fabrica.empresa()
    c = web()
    assert 'data-tema="claro"' in c.get("/login").text
    c.cookies.set("mas_tema", "oscuro")
    assert 'data-tema="oscuro"' in c.get("/login").text
    c.cookies.set("mas_tema", "<script>")
    assert 'data-tema="claro"' in c.get("/login").text  # solo «oscuro» cambia algo; cualquier otro valor, claro
    r = c.get("/legal/cookies")
    for nombre in ("mas_tema", "mas_confianza", "fichaje_omitido"):
        assert nombre in r.text
    assert t
