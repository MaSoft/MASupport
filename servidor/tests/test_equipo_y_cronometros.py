"""Siempre queda un administrador (y se puede restaurar desde la plataforma), personal de subcontrata desde Equipo,
resolver sin notificar y cronómetros: asunto al pasar el ratón y empezar o cambiar desde mis tickets asignados."""

import re

import pyotp
from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Cronometro, CorreoSaliente, EmpresaExterna, SuperAdmin, Tenant, Ticket, Usuario
from app.seguridad.cifrado import cifrar
from app.seguridad.claves import hash_contrasena, nueva_semilla_totp
from app.servicios import tickets as svc
from tests.test_cierre import _base
from tests.test_it import _entrar
from tests.test_pantallas import _ok


def _rol(tid, uid):
    with nueva_sesion(tid) as db:
        return db.get(Usuario, uid).rol


def test_nadie_se_quita_su_propio_rol_y_un_invitado_no_cuenta_como_administrador(web, fabrica):
    t = fabrica.empresa()
    admin = fabrica.usuario(t, "admin", email="admin@masoft.es")
    invitado = fabrica.usuario(t, "admin", email="nuevo@masoft.es")
    with nueva_sesion(t.id) as db:
        db.get(Usuario, invitado.id).password_hash = None  # invitado que aún no ha entrado nunca
        db.commit()
    c = _entrar(web, admin, fabrica)
    pagina = _ok(c, "/admin/usuarios").text
    assert "Tu propio rol solo lo puede cambiar otro administrador" in pagina
    r = c.post(f"/admin/usuarios/{admin.id}", data={"csrf": c.csrf, "accion": "rol", "rol": "tecnico"}, follow_redirects=True)
    assert "No puedes cambiar tu propio rol" in r.text and _rol(t.id, admin.id) == "admin"
    # El invitado sin contraseña no cuenta como administrador que quede
    from app.rutas.admin import _quedan_admins

    class _S:
        tid = t.id
    with nueva_sesion(t.id) as db:
        _S.db = db
        assert _quedan_admins(_S, db.get(Usuario, admin.id)) is False
    # Otro administrador con acceso sí puede cambiarle el rol
    otro = fabrica.usuario(t, "admin", email="otro@masoft.es")
    g = _entrar(web, otro, fabrica)
    g.post(f"/admin/usuarios/{admin.id}", data={"csrf": g.csrf, "accion": "rol", "rol": "tecnico"})
    assert _rol(t.id, admin.id) == "tecnico"


def test_restaurar_administrador_desde_la_plataforma(web, fabrica):
    fabrica.empresa(host="plataforma.test")
    semilla = nueva_semilla_totp()
    with nueva_sesion() as db:
        db.add(SuperAdmin(email="sa@masoft.es", nombre="Masoft", password_hash=hash_contrasena(fabrica.clave),
                          totp_secreto=cifrar(semilla, "totp"), totp_activo=True))
        t = db.execute(select(Tenant)).scalar_one()
        db.commit()
    quitado = fabrica.usuario(t, "tecnico", email="admin@masoft.es")
    c = web("plataforma.test")
    csrf = re.search(r'name="csrf" value="([^"]+)"', c.get("/plataforma/login").text).group(1)
    c.post("/plataforma/login", data={"email": "sa@masoft.es", "clave": fabrica.clave, "codigo": pyotp.TOTP(semilla).now(), "csrf": csrf})
    assert "Restaurar un administrador" in c.get("/plataforma").text
    r = c.post(f"/plataforma/empresas/{t.id}", data={"csrf": csrf, "accion": "restaurar_admin", "email": "nadie@masoft.es"}, follow_redirects=True)
    assert "no es de nadie del equipo" in r.text
    r = c.post(f"/plataforma/empresas/{t.id}", data={"csrf": csrf, "accion": "restaurar_admin", "email": "ADMIN@masoft.es"}, follow_redirects=True)
    assert "vuelve a ser administrador" in r.text and _rol(t.id, quitado.id) == "admin"
    # Sin contraseña todavía: sale su enlace de invitación
    sin_clave = fabrica.usuario(t, "coordinador", email="coord@masoft.es")
    with nueva_sesion(t.id) as db:
        db.get(Usuario, sin_clave.id).password_hash = None
        db.commit()
    r = c.post(f"/plataforma/empresas/{t.id}", data={"csrf": csrf, "accion": "restaurar_admin", "email": "coord@masoft.es"})
    assert r.status_code == 200 and "/invitacion/" in r.text and _rol(t.id, sin_clave.id) == "admin"


def test_invitar_personal_de_subcontrata_desde_equipo(web, fabrica):
    t = fabrica.empresa()
    admin = fabrica.usuario(t, "admin")
    with nueva_sesion(t.id) as db:
        emp = EmpresaExterna(tenant_id=t.id, nombre="TecnoCanarias")
        auto = EmpresaExterna(tenant_id=t.id, nombre="Pedro Autónomo", tipo="autonomo")
        db.add_all([emp, auto])
        db.commit()
        emp_id, auto_id = emp.id, auto.id
    c = _entrar(web, admin, fabrica)
    pagina = _ok(c, "/admin/usuarios").text
    assert 'optgroup label="Subcontrata"' in pagina and "TecnoCanarias" in pagina
    r = c.post("/admin/usuarios/nuevo", data={"csrf": c.csrf, "nombre": "Sergio", "email": "sergio@tc.es", "rol": "externo_tecnico"}, follow_redirects=True)
    assert "Elige la subcontrata" in r.text
    c.post("/admin/usuarios/nuevo", data={"csrf": c.csrf, "nombre": "Sergio", "email": "sergio@tc.es", "rol": "externo_tecnico", "externa": str(emp_id)})
    c.post("/admin/usuarios/nuevo", data={"csrf": c.csrf, "nombre": "Pedro", "email": "pedro@auto.es", "rol": "externo_tecnico", "externa": str(auto_id)})
    with nueva_sesion(t.id) as db:
        s = db.execute(select(Usuario).where(Usuario.email == "sergio@tc.es")).scalar_one()
        p = db.execute(select(Usuario).where(Usuario.email == "pedro@auto.es")).scalar_one()
        assert (s.rol, s.externa_id) == ("externo_tecnico", emp_id)
        assert (p.rol, p.externa_id) == ("externo_responsable", auto_id)  # un autónomo es su propio responsable
    pagina = _ok(c, "/admin/usuarios").text
    assert "Personal de subcontratas" in pagina and "sergio@tc.es" in pagina


def test_resolver_sin_notificar(web, fabrica):
    t, tec, _coord, n = _base(fabrica)
    c = _entrar(web, tec, fabrica)
    assert "Resolver sin notificar" in _ok(c, f"/tickets/{n}/resolver").text
    r = c.post(f"/tickets/{n}/resolver", data={"csrf": c.csrf, "modo": "sin_aviso"}, follow_redirects=True)
    assert "Resuelto sin avisar al cliente" in r.text
    with nueva_sesion(t.id) as db:
        tk = db.execute(select(Ticket)).scalar_one()
        assert tk.estado == "resuelto" and tk.cierre["modo"] == "sin_aviso" and tk.cierre["avisados"] == 0
        assert db.execute(select(CorreoSaliente)).scalars().all() == []
    assert "Sin notificar al cliente" in _ok(c, f"/tickets/{n}").text


def test_cronometros_asunto_y_cambiar_desde_mis_asignados(web, fabrica):
    t, tec, _coord, n = _base(fabrica)
    with nueva_sesion(t.id) as db:
        ten, yo = db.get(Tenant, t.id), db.get(Usuario, tec.id)
        n2 = svc.crear_ticket(db, ten, asunto="Impresora atascada", cuerpo="x", origen="manual", asignado=yo, avisar_cliente=False).numero
        db.commit()
    c = _entrar(web, tec, fabrica)
    pagina = _ok(c, "/tiempo/cronometros").text
    assert "Mis tickets asignados" in pagina and "VPN caída" in pagina and "Impresora atascada" in pagina
    c.post(f"/tiempo/cronometros/empezar/{n}", data={"csrf": c.csrf})
    pagina = _ok(c, "/tiempo/cronometros").text
    assert f'title="#{n} VPN caída · En marcha"' in pagina  # el asunto al pasar el ratón por el de arriba
    assert "Cambiar a este" in pagina and "Empezar también" in pagina
    c.post(f"/tiempo/cronometros/empezar/{n2}?cambiar=1", data={"csrf": c.csrf})
    with nueva_sesion(t.id) as db:
        estados = {db.get(Ticket, x.ticket_id).numero: x.estado for x in db.execute(select(Cronometro)).scalars()}
    assert estados == {n: "pausado", n2: "en_marcha"}


def test_restaurar_administrador_por_consola(fabrica, monkeypatch, capsys):
    from scripts import restaurar_admin
    t = fabrica.empresa()
    u = fabrica.usuario(t, "tecnico", email="admin@masoft.es")
    respuestas = iter(["ADMIN@masoft.es", "1"])
    monkeypatch.setattr("builtins.input", lambda _texto="": next(respuestas))
    restaurar_admin.main()
    assert "vuelve a ser administrador" in capsys.readouterr().out and _rol(t.id, u.id) == "admin"


def test_colores_reabierto_respuesta_y_notas_de_coordinacion(web, fabrica):
    from app.modelos import Contacto
    t, tec, coord, n = _base(fabrica)

    def responde_cliente():
        with nueva_sesion(t.id) as db:
            tk = db.execute(select(Ticket)).scalar_one()
            c = db.execute(select(Contacto)).scalars().first()
            svc.responder(db, db.get(Tenant, t.id), tk, "Sigue sin ir", contacto=c, avisar=False)
            db.commit()
            return tk.atencion, tk.estado

    assert responde_cliente() == ("respuesta", "abierto")
    c = _entrar(web, tec, fabrica)
    assert "asunto partir t-respuesta" in _ok(c, "/tickets").text
    c.post(f"/tickets/{n}/resolver", data={"csrf": c.csrf, "modo": "sin_aviso"})
    assert responde_cliente() == ("reabierto", "abierto")
    assert "asunto partir t-reabierto" in _ok(c, "/tickets").text and "Reabierto por el cliente" in _ok(c, "/tickets").text
    with nueva_sesion(t.id) as db:
        tk = db.execute(select(Ticket)).scalar_one()
        svc.responder(db, db.get(Tenant, t.id), tk, "Revisado, pruebe ahora", usuario=db.get(Usuario, tec.id), avisar=False)
        svc.responder(db, db.get(Tenant, t.id), tk, "Prioriza este, es del gerente", usuario=db.get(Usuario, coord.id), interno=True, avisar=False)
        db.commit()
        assert tk.atencion == ""
    ficha = _ok(c, f"/tickets/{n}").text
    assert "nota-gestion" in ficha and "Nota de coordinación" in ficha


def test_api_movil_envia_atencion_y_notas_de_coordinacion(web, fabrica):
    from app.modelos import Contacto
    from tests.test_it import _api
    t, tec, coord, n = _base(fabrica)
    with nueva_sesion(t.id) as db:
        ten, tk = db.get(Tenant, t.id), db.execute(select(Ticket)).scalar_one()
        svc.responder(db, ten, tk, "Sigue sin ir", contacto=db.execute(select(Contacto)).scalars().first(), avisar=False)
        svc.responder(db, ten, tk, "Llama hoy al cliente", usuario=db.get(Usuario, coord.id), interno=True, avisar=False)
        svc.responder(db, ten, tk, "Nota mía", usuario=db.get(Usuario, tec.id), interno=True, avisar=False)
        db.commit()
    c, cab = _api(web, tec, fabrica)
    assert c.get("/api/v1/tickets", headers=cab).json()["tickets"][0]["atencion"] == "respuesta"
    datos = c.get(f"/api/v1/tickets/{n}", headers=cab).json()
    marcas = {m["texto"]: m["de_coordinacion"] for m in datos["mensajes"] if m["tipo"] == "interno"}
    assert datos["atencion"] == "respuesta" and marcas == {"Llama hoy al cliente": True, "Nota mía": False}
    r = c.post(f"/api/v1/tickets/{n}/estado", headers=cab | {"Idempotency-Key": "k-sin-aviso"},
               json={"estado": "resuelto", "cierre_modo": "sin_aviso"})
    assert r.status_code == 200
    with nueva_sesion(t.id) as db:
        tk = db.execute(select(Ticket)).scalar_one()
        assert tk.cierre["modo"] == "sin_aviso" and tk.cierre["desde"] == "movil" and tk.atencion == ""
