"""Barrido de pantallas: cada rol entra (con doble factor si lo tiene) y abre todas sus páginas sin errores; y lo que
no le corresponde le da 403/404."""

import re
import sys

import pyotp
import pytest
from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Asistencia, Dominio, Empresa, Contacto, Ticket, Usuario
from app.seguridad.cifrado import descifrar

HOST = "demo.test"
CLAVE = "Demo-MASupport-2026"


@pytest.fixture
def demo(monkeypatch):
    from scripts import demo as d
    monkeypatch.setattr(sys, "argv", ["demo", HOST])
    d.main()
    with nueva_sesion() as db:
        tid = db.execute(select(Dominio.tenant_id).where(Dominio.host == HOST)).scalar_one()
    return tid


def entrar(web, email):
    c = web(HOST)
    r = c.get("/login")
    csrf = re.search(r'name="csrf" value="([^"]+)"', r.text).group(1)
    r = c.post("/login", data={"email": email, "clave": CLAVE, "csrf": csrf})
    assert r.status_code == 303, r.text[:500]
    if r.headers["location"] == "/login/doble-factor":
        with nueva_sesion() as db:
            u = db.execute(select(Usuario).join(Dominio, Dominio.tenant_id == Usuario.tenant_id).where(Dominio.host == HOST, Usuario.email == email)).scalar_one_or_none()
        if u is None:
            # sin tenant fijado no se ve la tabla: buscar con la empresa
            with nueva_sesion() as db:
                tid = db.execute(select(Dominio.tenant_id).where(Dominio.host == HOST)).scalar_one()
            with nueva_sesion(tid) as db:
                u = db.execute(select(Usuario).where(Usuario.email == email)).scalar_one()
        codigo = pyotp.TOTP(descifrar(u.totp_secreto, "totp")).now()
        r = c.post("/login/doble-factor", data={"codigo": codigo, "csrf": csrf})
        assert r.status_code == 303
    c.csrf = csrf
    return c


def _ok(c, url):
    r = c.get(url)
    assert r.status_code == 200, f"{url} -> {r.status_code}: {r.text[:800]}"
    assert "Traceback" not in r.text
    return r


def test_pantallas_admin(web, demo):
    c = entrar(web, "admin@demo.es")
    with nueva_sesion(demo) as db:
        t = db.execute(select(Ticket).order_by(Ticket.numero)).scalars().first()
        e = db.execute(select(Empresa)).scalars().first()
        co = db.execute(select(Contacto)).scalars().first()
        a = db.execute(select(Asistencia).where(Asistencia.estado == "terminada")).scalars().first()
        from app.modelos import EmpresaExterna
        x = db.execute(select(EmpresaExterna)).scalars().first()
    for url in ["/inicio", "/tickets", "/tickets?vista=todos", "/tickets?vista=vencidos&orden=urgentes", "/tickets?q=impresora", "/tickets/nuevo",
                f"/tickets/{t.numero}", "/revisar", "/coordinacion", "/asistencias", "/asistencias?estado=terminada", f"/asistencias/{a.numero}",
                f"/asistencias/nueva?ticket={t.numero}", "/agenda", "/agenda/equipo", "/tiempo", "/tiempo/equipo", "/empresas", "/empresas/nueva",
                f"/empresas/{e.id}", "/contactos", f"/contactos/{co.id}", "/externas", f"/externas/{x.id}", "/estadisticas",
                "/admin", "/admin/usuarios", "/admin/grupos", "/admin/sla", "/admin/sla?editar=nueva", "/admin/correo",
                "/admin/respuestas", "/admin/ajustes", "/admin/dominios", "/admin/legal", "/admin/auditoria", "/perfil", "/perfil/doble-factor",
                "/avisos/lista", "/legal/aviso", "/legal/privacidad", "/legal/cookies", f"/tickets/contactos?empresa={e.id}",
                "/conocimiento", "/conocimiento?estado=todos", "/conocimiento?q=impresora", "/conocimiento/nuevo"]:
        _ok(c, url)
    r = c.get(f"/asistencias/{a.numero}/parte.pdf")
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
    r = c.get("/estadisticas/exportar?que=tiempo")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    r = c.get("/estadisticas/exportar?que=asistencias")
    assert r.status_code == 200 and r.content[:2] == b"PK"


def test_pantallas_tecnico_y_limites(web, demo):
    c = entrar(web, "ana@demo.es")
    with nueva_sesion(demo) as db:
        ana = db.execute(select(Usuario).where(Usuario.email == "ana@demo.es")).scalar_one()
        mio = db.execute(select(Ticket).where(Ticket.asignado_id == ana.id)).scalars().first()
        # Ajeno de verdad: de otra persona y sin ninguna asistencia de Ana (por una asistencia sí lo vería).
        suyas = select(Asistencia.ticket_id).where(Asistencia.ejecutor_id == ana.id)
        ajeno = db.execute(select(Ticket).where(Ticket.asignado_id.is_not(None), Ticket.asignado_id != ana.id, Ticket.id.not_in(suyas))
                           .order_by(Ticket.numero)).scalars().first()
    for url in ["/inicio", "/tickets", f"/tickets/{mio.numero}", "/agenda", "/tiempo", "/asistencias", "/perfil", "/conocimiento",
                "/conocimiento/nuevo"]:
        _ok(c, url)
    assert c.get(f"/tickets/{ajeno.numero}").status_code == 404
    for url in ["/admin", "/empresas", "/contactos", "/estadisticas/equipo", "/coordinacion", "/revisar", "/externas", "/tiempo/equipo"]:
        assert c.get(url).status_code == 403, url
    # 0.27.0: en Estadísticas, el técnico ve solo las suyas.
    assert c.get("/estadisticas").headers["location"].startswith(f"/estadisticas/tecnico/{ana.id}")


def test_pantallas_externo(web, demo):
    c = entrar(web, "marta@tecnocanarias.demo")
    for url in ["/inicio", "/asistencias", "/agenda", "/perfil"]:
        _ok(c, url)
    for url in ["/tickets", "/empresas", "/admin", "/tiempo", "/conocimiento"]:
        assert c.get(url).status_code == 403, url
    with nueva_sesion(demo) as db:
        propia = db.execute(select(Asistencia).where(Asistencia.externa_id.is_not(None))).scalars().first()
        de_otro = db.execute(select(Asistencia).where(Asistencia.externa_id.is_(None))).scalars().first()
    r = _ok(c, f"/asistencias/{propia.numero}")
    assert "Importe estimado" not in r.text
    assert c.get(f"/asistencias/{de_otro.numero}").status_code == 404


def test_pantallas_cliente(web, demo):
    with nueva_sesion(demo) as db:
        email = db.execute(select(Usuario.email).where(Usuario.rol == "cliente")).scalar_one()
        u = db.execute(select(Usuario).where(Usuario.rol == "cliente")).scalar_one()
        co = db.get(Contacto, u.contacto_id)
        suyo = db.execute(select(Ticket).where(Ticket.empresa_id == co.empresa_id)).scalars().first()
        otro = db.execute(select(Ticket).where(Ticket.empresa_id != co.empresa_id)).scalars().first()
    c = entrar(web, email)
    for url in ["/portal", "/portal?ver=cerradas", "/portal/nuevo", f"/portal/tickets/{suyo.numero}", "/perfil", "/legal/privacidad"]:
        _ok(c, url)
    assert c.get(f"/portal/tickets/{otro.numero}").status_code == 404
    for url in ["/tickets", "/inicio", "/admin", "/asistencias"]:
        assert c.get(url).status_code in (303, 403, 404), url
    r = c.get(f"/portal/tickets/{suyo.numero}")
    assert "Nota interna" not in r.text and "Revisar el controlador" not in r.text


def test_copiar_enlace_de_invitacion_sin_correo(web, demo):
    from app.modelos import Usuario as U
    with nueva_sesion(demo) as db:
        cli = U(tenant_id=demo, email="nuevo.cliente@demo.es", nombre="Cliente Nuevo", rol="cliente")
        tec = U(tenant_id=demo, email="nuevo.tecnico@demo.es", nombre="Técnico Nuevo", rol="tecnico")
        con_clave = db.execute(select(U).where(U.email == "ana@demo.es")).scalar_one()
        db.add_all([cli, tec])
        db.commit()
        ids = (str(cli.id), str(tec.id), str(con_clave.id))
    coord = entrar(web, "coordinacion@demo.es")
    r = coord.post(f"/admin/enlace/{ids[0]}", data={"csrf": coord.csrf})
    assert r.status_code == 200 and re.search(r'value="http://demo\.test/invitacion/[^"]+"', r.text)
    # Al personal propio solo lo invita el administrador.
    assert coord.post(f"/admin/enlace/{ids[1]}", data={"csrf": coord.csrf}).status_code == 403
    adm = entrar(web, "admin@demo.es")
    r = adm.post(f"/admin/enlace/{ids[1]}", data={"csrf": adm.csrf})
    ruta = re.search(r'value="http://demo\.test(/invitacion/[^"]+)"', r.text).group(1)
    assert "Activa tu acceso" in web(HOST).get(ruta).text
    assert "Copiar enlace" in adm.get("/admin/usuarios").text
    # Quien ya tiene contraseña no recibe enlace; vuelve solo a una ruta propia aunque la cabecera diga otro sitio.
    r = adm.post(f"/admin/enlace/{ids[2]}", data={"csrf": adm.csrf}, headers={"referer": "https://malo.example/x"})
    assert r.status_code == 303 and r.headers["location"] == "/x"


def test_reiniciar_doble_factor_de_un_cliente(web, demo):
    from app.modelos import Contacto, Usuario as U
    with nueva_sesion(demo) as db:
        u = db.execute(select(U).where(U.rol == "cliente", U.contacto_id.is_not(None))).scalars().first()
        u.totp_activo, u.totp_secreto = True, "x"
        db.commit()
        cid, uid = str(u.contacto_id), u.id
    adm = entrar(web, "admin@demo.es")
    assert "Reiniciar doble factor" in adm.get(f"/contactos/{cid}").text
    assert adm.post(f"/contactos/{cid}/reiniciar-2fa", data={"csrf": adm.csrf}).status_code == 303
    with nueva_sesion(demo) as db:
        assert db.get(U, uid).totp_activo is False


def test_demo_de_pruebas_en_empresa_existente(web, fabrica, monkeypatch, capsys):
    """Carga la demostración en una empresa ya creada, sin tocar a su administrador ni enviar los correos de la carga."""
    from app.modelos import Buzon, CorreoSaliente, Ticket
    from scripts import demo_pruebas
    t = fabrica.empresa("Masoft Pruebas", "pruebas.test")
    adm = fabrica.usuario(t, "admin", email="dueno@masoft.es")
    monkeypatch.setattr(sys, "argv", ["demo_pruebas", "pruebas.test"])
    demo_pruebas.main()
    salida = capsys.readouterr().out
    with nueva_sesion(t.id) as db:
        assert db.execute(select(Usuario).where(Usuario.rol == "admin")).scalars().all()[0].id == adm.id
        assert len(db.execute(select(Ticket)).scalars().all()) == 15  # 12 + 3 de impresoras repetidas (base de conocimiento)
        assert db.execute(select(Buzon)).scalar_one().direccion == "prueba0@masoft.es"
        assert all(c.enviado_en for c in db.execute(select(CorreoSaliente)).scalars())
        emails = {u.email for u in db.execute(select(Usuario)).scalars()}
    assert {f"prueba{i}@masoft.es" for i in range(1, 11)} <= emails
    clave = re.search(r"prueba3@masoft\.es\s+(\S+)", salida).group(1)  # técnico Ana
    c = web("pruebas.test")
    csrf = re.search(r'name="csrf" value="([^"]+)"', c.get("/login").text).group(1)
    assert c.post("/login", data={"email": "prueba3@masoft.es", "clave": clave, "csrf": csrf}).status_code == 303
    assert c.get("/tickets").status_code == 200
    # Coordinador: no se le pide un código que nunca configuró y, sin doble factor obligatorio (0.17.0), entra directamente
    clave = re.search(r"prueba1@masoft\.es\s+(\S+)", salida).group(1)
    c = web("pruebas.test")
    csrf = re.search(r'name="csrf" value="([^"]+)"', c.get("/login").text).group(1)
    r = c.post("/login", data={"email": "prueba1@masoft.es", "clave": clave, "csrf": csrf})
    assert r.status_code == 303 and r.headers["location"] != "/login/doble-factor"
    assert c.get("/tickets").status_code == 200
    with pytest.raises(SystemExit):
        demo_pruebas.main()


def test_coordinacion_ve_y_pausa_cronometros_del_equipo(web, demo):
    from app.modelos import Auditoria, Cronometro, Notificacion
    ana = entrar(web, "ana@demo.es")
    with nueva_sesion(demo) as db:
        ana_id = db.execute(select(Usuario.id).where(Usuario.email == "ana@demo.es")).scalar_one()
        numeros = db.execute(select(Ticket.numero).where(Ticket.asignado_id == ana_id).order_by(Ticket.numero)).scalars().all()[:3]
    for n in numeros[:2]:
        assert ana.post(f"/tickets/{n}/cronometro", data={"csrf": ana.csrf}).status_code == 303
    # El tercero no arranca: avisa de que ya hay dos en marcha.
    r = ana.post(f"/tickets/{numeros[2]}/cronometro", data={"csrf": ana.csrf}, follow_redirects=True)
    assert "2 cronómetros en marcha" in r.text
    r = _ok(ana, "/tiempo/cronometros")
    assert r.text.count("En marcha") >= 2 and "Persona" not in r.text
    with nueva_sesion(demo) as db:
        cid = db.execute(select(Cronometro.id).where(Cronometro.usuario_id == ana_id)).scalars().first()
    coord = entrar(web, "coordinacion@demo.es")
    r = _ok(coord, "/tiempo/cronometros")
    assert "Ana" in r.text and "Persona" in r.text
    assert coord.post(f"/tiempo/cronometros/{cid}/pausar", data={"csrf": coord.csrf}).status_code == 303
    # Coordinación no lo pone en marcha por ella; otro técnico no lo toca.
    assert coord.post(f"/tiempo/cronometros/{cid}/reanudar", data={"csrf": coord.csrf}).status_code == 403
    javier = entrar(web, "javier@demo.es")
    assert javier.post(f"/tiempo/cronometros/{cid}/detener", data={"csrf": javier.csrf}).status_code == 403
    with nueva_sesion(demo) as db:
        assert db.get(Cronometro, cid).estado == "pausado"
        assert db.execute(select(Auditoria).where(Auditoria.accion == "cronometro_pausar_por_coordinacion")).scalars().first()
        assert db.execute(select(Notificacion).where(Notificacion.usuario_id == ana_id, Notificacion.titulo.like("%pausado tu cronómetro"))).scalars().first()
    assert ana.post(f"/tiempo/cronometros/{cid}/reanudar", data={"csrf": ana.csrf}).status_code == 303
    assert ana.post(f"/tiempo/cronometros/{cid}/detener", data={"csrf": ana.csrf}).status_code == 303
    with nueva_sesion(demo) as db:
        assert db.get(Cronometro, cid) is None
