"""0.21.1 (caso real del 19/10/2026): en /plataforma «Verificar a mano» daba por bueno un dominio que apuntaba a otro
servidor; ahora el DNS tiene que demostrarlo (TXT o que apunte aquí). Y se puede corregir el correo de un administrador."""

import re

import pyotp
from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Dominio, SuperAdmin, Tenant, Usuario
from app.seguridad.cifrado import cifrar
from app.seguridad.claves import hash_contrasena, nueva_semilla_totp


def _plataforma(web, fabrica):
    semilla = nueva_semilla_totp()
    with nueva_sesion() as db:
        db.add(SuperAdmin(email="sa3@masoft.es", nombre="Masoft", password_hash=hash_contrasena(fabrica.clave),
                          totp_secreto=cifrar(semilla, "totp"), totp_activo=True))
        db.commit()
    c = web("plataforma.test")
    csrf = re.search(r'name="csrf" value="([^"]+)"', c.get("/plataforma/login").text).group(1)
    c.post("/plataforma/login", data={"email": "sa3@masoft.es", "clave": fabrica.clave, "codigo": pyotp.TOTP(semilla).now(), "csrf": csrf})
    c.csrf = csrf
    return c


def test_verificar_dominio_exige_dns_y_cambiar_correo_admin(web, fabrica, monkeypatch):
    from app.servicios import dominios
    c = _plataforma(web, fabrica)
    c.post("/plataforma/empresas", data={"csrf": c.csrf, "nombre": "Sistemas SL", "acceso": "sistemas", "tipo": "it_interno",
                                         "admin_nombre": "Admin", "admin_email": "admin@soporteejemplo.ess"})
    with nueva_sesion() as db:
        t = db.execute(select(Tenant).where(Tenant.nombre == "Sistemas SL")).scalar_one()
        # Un dominio propio pendiente (lo añadiría su administrador en Dominios).
        d = Dominio(tenant_id=t.id, host="soporteejemplo.es", verificado=False, token_verificacion="tk-sistemas-0211")
        db.add(d)
        db.commit()
        db.refresh(d)
    panel = c.get("/plataforma").text
    assert "Comprobar el DNS" in panel and f"masupport-verificacion={d.token_verificacion}" in panel and "Verificar a mano" not in panel

    # Apunta a otro servidor (el alojamiento web): no se verifica.
    monkeypatch.setattr(dominios, "diagnostico", lambda h, tk, p: {"verificado": False, "apunta": False, "cname": [], "txt": [],
                                                                     "mensaje": "soporteejemplo.es apunta a 198.51.100.20"})
    r = c.post(f"/plataforma/empresas/{t.id}", data={"csrf": c.csrf, "accion": "verificar", "dominio": str(d.id)}, follow_redirects=True)
    assert "no se ha verificado" in r.text and "198.51.100.20" in r.text
    with nueva_sesion() as db:
        assert not db.get(Dominio, d.id).verificado
    # Con el CNAME (o la IP) hacia aquí, sí.
    monkeypatch.setattr(dominios, "diagnostico", lambda h, tk, p: {"verificado": False, "apunta": True, "cname": [], "txt": [], "mensaje": "ok"})
    c.post(f"/plataforma/empresas/{t.id}", data={"csrf": c.csrf, "accion": "verificar", "dominio": str(d.id)})
    with nueva_sesion() as db:
        assert db.get(Dominio, d.id).verificado
    # Y se puede retirar.
    c.post(f"/plataforma/empresas/{t.id}", data={"csrf": c.csrf, "accion": "retirar_verificacion", "dominio": str(d.id)})
    with nueva_sesion() as db:
        assert not db.get(Dominio, d.id).verificado

    # Correo del administrador mal escrito: se corrige y, sin activar, sale el enlace de invitación nuevo.
    with nueva_sesion(t.id) as db:
        admin = db.execute(select(Usuario).where(Usuario.tenant_id == t.id)).scalar_one()
    assert "admin@soporteejemplo.ess (sin activar)" in c.get("/plataforma").text
    r = c.post(f"/plataforma/empresas/{t.id}", data={"csrf": c.csrf, "accion": "correo_admin", "usuario": str(admin.id), "email": "Admin@SoporteEjemplo.es"})
    assert r.status_code == 200 and "/invitacion/" in r.text
    with nueva_sesion(t.id) as db:
        assert db.get(Usuario, admin.id).email == "admin@soporteejemplo.es"
    r = c.post(f"/plataforma/empresas/{t.id}", data={"csrf": c.csrf, "accion": "correo_admin", "usuario": str(admin.id), "email": "no-es-correo"},
               follow_redirects=True)
    assert "Escribe un correo válido" in r.text


def test_borrar_empresa_vacia_desde_plataforma_y_con_datos_por_consola(web, fabrica, monkeypatch, capsys):
    from app.bd import fijar_tenant
    from app.modelos import AuditoriaPlataforma, Fichaje, Ticket
    from app.servicios import tickets as svc
    c = _plataforma(web, fabrica)
    vacia = fabrica.empresa(nombre="Vacía SL", host="vacia.test")
    fabrica.usuario(vacia, "admin", email="admin@vacia.test")
    llena = fabrica.empresa(nombre="Llena SL", host="llena.test")
    tec = fabrica.usuario(llena, "tecnico", email="tec@llena.test")
    with nueva_sesion(llena.id) as db:
        fijar_tenant(db, llena.id)
        svc.crear_ticket(db, db.get(Tenant, llena.id), asunto="Algo", cuerpo="x", origen="telefono", avisar_cliente=False)
        from app.servicios import fichajes as fsvc
        fsvc._insertar(db, db.get(Tenant, llena.id), db.get(Usuario, tec.id), "entrada", __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc), "web")
        db.commit()

    panel = c.get("/plataforma").text
    assert "Borrar la empresa</button>" in panel and "BORRAR_EMPRESA.bat" in panel
    # Sin escribir el nombre, nada; la que tiene datos no se borra desde aquí.
    c.post(f"/plataforma/empresas/{vacia.id}", data={"csrf": c.csrf, "accion": "borrar", "confirmar": "otra"})
    r = c.post(f"/plataforma/empresas/{llena.id}", data={"csrf": c.csrf, "accion": "borrar", "confirmar": "Llena SL"}, follow_redirects=True)
    assert "solo se puede borrar desde el PC" in r.text
    with nueva_sesion() as db:
        assert db.get(Tenant, vacia.id) and db.get(Tenant, llena.id)
    r = c.post(f"/plataforma/empresas/{vacia.id}", data={"csrf": c.csrf, "accion": "borrar", "confirmar": "Vacía SL"}, follow_redirects=True)
    assert "borrada" in r.text
    with nueva_sesion() as db:
        assert db.get(Tenant, vacia.id) is None and not db.execute(select(Dominio).where(Dominio.host == "vacia.test")).first()
        assert db.execute(select(AuditoriaPlataforma).where(AuditoriaPlataforma.accion == "empresa_borrada")).first()
    assert web("vacia.test").get("/login").status_code == 404

    # Con datos, por consola: guarda la jornada aparte y lo borra todo.
    from scripts import borrar_empresa
    with nueva_sesion() as db:
        numero = [t.id for t in db.execute(select(Tenant).order_by(Tenant.nombre)).scalars()].index(llena.id) + 1
    respuestas = iter([str(numero), "Llena SL"])
    monkeypatch.setattr("builtins.input", lambda _t="": next(respuestas))
    borrar_empresa.main()
    salida = capsys.readouterr().out
    assert "borrada" in salida and "Registro de jornada guardado" in salida
    with nueva_sesion() as db:
        assert db.get(Tenant, llena.id) is None
    with nueva_sesion(llena.id) as db:
        fijar_tenant(db, llena.id)
        assert not db.execute(select(Ticket)).first() and not db.execute(select(Fichaje)).first()


def test_limites_del_plan_en_todos_los_sitios(web, fabrica):
    """0.21.2: los límites del plan se cumplen también al crear empresas desde un ticket, al cambiar el rol o reactivar a
    alguien y con la documentación (antes solo en el alta normal)."""
    from app.bd import fijar_tenant
    from app.modelos import Empresa
    from app.servicios import adjuntos as adj
    from app.servicios import plan
    t = fabrica.empresa(nombre="Limitada SL", host="limitada.test", plan={"max_tecnicos": 2, "max_empresas": 1, "max_adjuntos_mb": 1})
    admin = fabrica.usuario(t, "admin", email="admin@limitada.test", con_2fa=False)
    rosa = fabrica.usuario(t, "administracion", email="rosa@limitada.test")
    baja = fabrica.usuario(t, "tecnico", email="baja@limitada.test", activo=False)
    c = web("limitada.test")
    csrf = re.search(r'name="csrf" value="([^"]+)"', c.get("/login").text).group(1)
    assert c.post("/login", data={"email": "admin@limitada.test", "clave": fabrica.clave, "csrf": csrf}).status_code == 303
    # Una empresa cabe; la segunda, ni desde Clientes ni desde un ticket nuevo.
    c.post("/empresas/nueva", data={"csrf": csrf, "nombre": "Primera"})
    r = c.post("/tickets/nuevo", data={"csrf": csrf, "asunto": "x", "descripcion": "y", "empresa_nueva": "Segunda"}, follow_redirects=True)
    assert "elige una que ya exista" in r.text
    with nueva_sesion(t.id) as db:
        assert [e.nombre for e in db.execute(select(Empresa)).scalars()] == ["Primera"]
    # Equipo: 1 admin; Rosa (administración) pasa a técnico → 2; reactivar a «baja» ya no cabe.
    assert c.post(f"/admin/usuarios/{rosa.id}", data={"csrf": csrf, "accion": "rol", "rol": "tecnico"}).status_code == 303
    r = c.post(f"/admin/usuarios/{baja.id}", data={"csrf": csrf, "accion": "activo"}, follow_redirects=True)
    assert "personas del equipo del plan" in r.text
    with nueva_sesion(t.id) as db:
        assert not db.get(Usuario, baja.id).activo and db.get(Usuario, rosa.id).rol == "tecnico"
    # Espacio: la documentación también cuenta.
    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        ten = db.get(Tenant, t.id)
        try:
            adj.comprobar_espacio(db, ten, 2 * 1024 * 1024)
            raise AssertionError("debía pasarse del espacio")
        except adj.AdjuntoNoValido:
            pass
        assert plan.limite(ten, "max_empresas") == 1


def test_version_de_prueba_avisa_y_se_desactiva(web, fabrica):
    from datetime import date, timedelta

    from app.bd import fijar_tenant
    from app.modelos import AuditoriaPlataforma, Notificacion
    from app.servicios import plan, tiempo
    c = _plataforma(web, fabrica)
    r = c.post("/plataforma/empresas", data={"csrf": c.csrf, "nombre": "Prueba SL", "acceso": "prueba", "admin_nombre": "Admin",
                                             "admin_email": "admin@prueba.es", "prueba_dias": "10", "prueba_avisos": "7, 3, 1",
                                             "prueba_texto": "Para contratar, escribe a info@masoft.es"}, follow_redirects=True)
    assert "Versión de prueba hasta el" in r.text and "quedan 10 días" in c.get("/plataforma").text
    with nueva_sesion() as db:
        t = db.execute(select(Tenant).where(Tenant.nombre == "Prueba SL")).scalar_one()
    p = plan.prueba(t)
    assert p["avisos"] == [7, 3, 1] and p["fin"] == tiempo.hoy_local(t) + timedelta(days=10)
    # Guardar el plan no quita la prueba.
    c.post(f"/plataforma/empresas/{t.id}", data={"csrf": c.csrf, "accion": "plan", "plan_nombre": "Prueba", "max_tecnicos": "3"})
    # Faltan 5 días: avisa una vez (el de 7) y no repite.
    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        ten = db.get(Tenant, t.id)
        assert plan.prueba(ten) and ten.plan["max_tecnicos"] == 3
        plan.poner_prueba(ten, tiempo.hoy_local(ten) + timedelta(days=5), [7, 3, 1], "Para contratar, escribe a info@masoft.es")
        db.commit()
        assert not plan.revisar_prueba(db, ten) and not plan.revisar_prueba(db, ten)
        avisos = db.execute(select(Notificacion)).scalars().all()
        assert len(avisos) == 1 and "info@masoft.es" in avisos[0].texto and "quedan 5 días" in avisos[0].texto
        # Llega el día: se desactiva sola (no se borra nada).
        plan.poner_prueba(ten, tiempo.hoy_local(ten), [1], "")
        db.commit()
        assert plan.revisar_prueba(db, ten)
    with nueva_sesion() as db:
        assert not db.get(Tenant, t.id).activo
        assert db.execute(select(AuditoriaPlataforma).where(AuditoriaPlataforma.accion == "prueba_terminada")).first()
    assert "Prueba terminada el" in c.get("/plataforma").text
    # Contrata: «Activar» la reactiva y quita la fecha.
    r = c.post(f"/plataforma/empresas/{t.id}", data={"csrf": c.csrf, "accion": "activo"}, follow_redirects=True)
    assert "ya no tiene fecha de fin" in r.text
    with nueva_sesion() as db:
        t2 = db.get(Tenant, t.id)
        assert t2.activo and plan.prueba(t2) is None
    # Poner y quitar la prueba a mano.
    c.post(f"/plataforma/empresas/{t.id}", data={"csrf": c.csrf, "accion": "prueba", "fin": (date.today() + timedelta(days=30)).isoformat(), "avisos": "5"})
    with nueva_sesion() as db:
        assert plan.prueba(db.get(Tenant, t.id))["avisos"] == [5]
    c.post(f"/plataforma/empresas/{t.id}", data={"csrf": c.csrf, "accion": "prueba", "quitar": "1"})
    with nueva_sesion() as db:
        assert plan.prueba(db.get(Tenant, t.id)) is None
