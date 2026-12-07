"""0.14.0: kilómetros y kilometraje, fusionar tickets, asignación por jerarquía, Correo y Microsoft 365 unificados,
solicitar autorización (el IT interino del cliente pasó a rol propio en 0.17.0)."""

from datetime import datetime, timezone

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import (
    Asistencia, Buzon, ConfigSso, Contacto, Empresa, Mensaje, Notificacion, Tenant, Ticket, TicketCopia, Usuario,
)
from app.seguridad.cifrado import cifrar, descifrar_json
from app.servicios import asistencias as asvc
from app.servicios import tickets as svc
from tests.test_cierre import _base
from tests.test_it import _entrar
from tests.test_pantallas import _ok


def _ticket(tid, asunto, contacto_email="ana@cli.es", empresa=None):
    with nueva_sesion(tid) as db:
        ten = db.get(Tenant, tid)
        c = db.execute(select(Contacto).where(Contacto.email == contacto_email)).scalar_one_or_none()
        tk = svc.crear_ticket(db, ten, asunto=asunto, cuerpo="x", origen="manual", contacto=c, empresa=empresa, avisar_cliente=False)
        db.commit()
        return tk.numero


def test_kilometros_y_kilometraje(web, fabrica):
    t, tec, coord, n = _base(fabrica)
    admin = fabrica.usuario(t, "admin")
    adm = fabrica.usuario(t, "administracion")
    assert asvc.leer_km("34,6") == 35 and asvc.leer_km("-3") == 0 and asvc.leer_km("x") == 0 and asvc.leer_km("99999") == asvc.MAX_KM
    with nueva_sesion(t.id) as db:
        tk = db.execute(select(Ticket)).scalar_one()
        a = Asistencia(tenant_id=t.id, numero=1, ticket_id=tk.id, ejecutor_id=tec.id, modalidad="presencial", estado="terminada",
                       trabajo_realizado="Cambio de router", minutos=60, firmado_en=datetime.now(timezone.utc), firmante_nombre="Ana")
        db.add(a)
        db.flush()
        sin_km = asvc.contenido_parte(a, tk)
        assert "km" not in sin_km  # los partes sin kilómetros conservan su huella
        a.km = 42
        assert asvc.contenido_parte(a, tk)["km"] == 42
        # Un segundo técnico con kilómetros (con dos, la pantalla daba error 500 hasta la 0.19.6).
        otro = Usuario(tenant_id=t.id, nombre="Técnico Dos", email="dos@sop.es", rol="tecnico", password_hash="x")
        db.add(otro)
        db.flush()
        db.add(Asistencia(tenant_id=t.id, numero=2, ticket_id=tk.id, ejecutor_id=otro.id, modalidad="presencial", estado="terminada", km=7,
                          trabajo_realizado="Revisión", minutos=30, firmado_en=datetime.now(timezone.utc), firmante_nombre="Ana"))
        db.commit()
    # 0.19.6: dentro de Asistencias (pestaña «Kilómetros»), sin sección propia ni casilla en Ajustes.
    a_ = _entrar(web, adm, fabrica)
    pagina = _ok(a_, "/asistencias/kilometros").text
    assert 'href="/asistencias/kilometros"' in pagina and ">Kilometraje<" not in pagina
    assert "Técnica Uno" in pagina and "42 km" in pagina and "Técnico Dos" in pagina and "7 km" in pagina
    assert pagina.index("Técnica Uno") < pagina.rindex("Técnico Dos")  # ordenados por kilómetros
    assert 'href="/asistencias/1"' not in pagina  # administración no abre asistencias
    csv = a_.get("/asistencias/kilometros?formato=csv").text
    assert "Técnica Uno" in csv and ";42;" in csv
    assert a_.get("/kilometraje").headers["location"].endswith("/asistencias/kilometros")
    g = _entrar(web, admin, fabrica)
    assert 'href="/asistencias/kilometros"' in _ok(g, "/asistencias").text and "km_facturables" not in _ok(g, "/admin/ajustes").text
    assert _entrar(web, tec, fabrica).get("/asistencias/kilometros").status_code in (403, 303)
    assert "42 km (ida y vuelta)" in _ok(g, "/asistencias/1").text


def test_fusionar_tickets(web, fabrica, monkeypatch):
    t, tec, coord, n = _base(fabrica)
    with nueva_sesion(t.id) as db:
        e = db.execute(select(Empresa)).scalar_one()
        db.add(Contacto(tenant_id=t.id, nombre="Luis", email="luis@cli.es", empresa_id=e.id))
        otra = Empresa(tenant_id=t.id, nombre="Otra SL")
        db.add(otra)
        db.commit()
        otra_id = otra.id
    n2 = _ticket(t.id, "VPN tampoco va desde casa", "luis@cli.es")
    with nueva_sesion(t.id) as db:
        n3 = _ticket(t.id, "Otro cliente", None, empresa=db.get(Empresa, otra_id))
    c = _entrar(web, tec, fabrica)
    assert c.get(f"/tickets/{n}/fusionar").status_code == 403  # el técnico no fusiona
    g = _entrar(web, coord, fabrica)
    assert "Fusionar" in _ok(g, f"/tickets/{n}").text
    pagina = _ok(g, f"/tickets/{n}/fusionar?otros={n2}, 9999").text
    assert "¿Cuál es el principal?" in pagina and "#9999 no existe" in pagina
    assert "es de otro cliente" in _ok(g, f"/tickets/{n}/fusionar?otros={n3}").text
    r = g.post(f"/tickets/{n}/fusionar", data={"csrf": g.csrf, "otros": f"{n3}", "principal": str(n)}, follow_redirects=True)
    assert "otro cliente" in r.text
    # La IA (simulada) prepara la nota
    from app.servicios import ia
    monkeypatch.setattr(ia, "falta", lambda tenant, usuario=None: "")
    monkeypatch.setattr(ia, "nota_fusion", lambda db, tenant, p, otros, u: "Ambos son la misma caída de la VPN.")
    r = g.post(f"/tickets/{n}/fusionar/ia", data={"csrf": g.csrf, "otros": str(n2), "principal": str(n)})
    assert "Ambos son la misma caída" in r.text
    r = g.post(f"/tickets/{n}/fusionar", data={"csrf": g.csrf, "otros": str(n2), "principal": str(n), "nota": "Misma caída de VPN", "ia": "1"},
               follow_redirects=True)
    assert f"Fusionados en este ticket: #{n2}" in r.text and f"TICKET FUSIONADO CON EL NÚMERO: <a href=\"/tickets/{n2}\">#{n2}</a>" in r.text
    with nueva_sesion(t.id) as db:
        p, f = (db.execute(select(Ticket).where(Ticket.numero == x)).scalar_one() for x in (n, n2))
        assert f.fusionado_en_id == p.id and f.estado == "cerrado"
        assert any(m.tipo == "interno" and "Misma caída de VPN" in m.cuerpo for m in db.execute(select(Mensaje).where(Mensaje.ticket_id == p.id)).scalars())
        assert db.execute(select(TicketCopia).where(TicketCopia.ticket_id == p.id, TicketCopia.email == "luis@cli.es")).first() is not None
    assert f"Este ticket está fusionado en el <a href=\"/tickets/{n}\">" in _ok(g, f"/tickets/{n2}").text
    r = g.post(f"/tickets/{n2}/fusionar", data={"csrf": g.csrf, "otros": str(n), "principal": str(n2)}, follow_redirects=True)
    assert "ya está fusionado" in r.text


def test_asignacion_por_jerarquia(web, fabrica):
    t, tec, coord, n = _base(fabrica)
    admin = fabrica.usuario(t, "admin", nombre="Admin Uno")
    sup = fabrica.usuario(t, "supervisor", nombre="Super Uno")
    from app.modelos import Grupo, GrupoMiembro
    with nueva_sesion(t.id) as db:
        gr = Grupo(tenant_id=t.id, nombre="Sistemas", reparto="manual")
        db.add(gr)
        db.flush()
        db.add(GrupoMiembro(tenant_id=t.id, grupo_id=gr.id, usuario_id=sup.id, supervisa=True))
        tk = db.execute(select(Ticket)).scalar_one()
        tk.grupo_id, tk.asignado_id = gr.id, None
        db.commit()

    def asignado():
        with nueva_sesion(t.id) as db:
            return db.execute(select(Ticket)).scalar_one().asignado_id

    s = _entrar(web, sup, fabrica)
    lista = _ok(s, "/tickets?vista=sin_asignar").text
    import re
    selector = re.search(r'action="/tickets/%d/asignar".*?</form>' % n, lista, re.S).group(0)
    assert str(tec.id) in selector and str(admin.id) not in selector and str(coord.id) not in selector
    ficha = _ok(s, f"/tickets/{n}").text
    selector = re.search(r'action="/tickets/%d/asignar".*?</form>' % n, ficha, re.S).group(0)
    assert ficha.index(selector) < ficha.index("Empezar cronómetro")  # sin asignar: Asignar a la izquierda
    assert str(tec.id) in selector and str(admin.id) not in selector and str(coord.id) not in selector
    s.post(f"/tickets/{n}/asignar", data={"csrf": s.csrf, "usuario": str(coord.id)})
    assert asignado() is None  # el supervisor no asigna a un coordinador
    s.post(f"/tickets/{n}/asignar", data={"csrf": s.csrf, "usuario": str(tec.id)})
    assert asignado() == tec.id
    g = _entrar(web, coord, fabrica)
    g.post(f"/tickets/{n}/asignar", data={"csrf": g.csrf, "usuario": str(admin.id)})
    assert asignado() == tec.id  # el coordinador no asigna al administrador
    g.post(f"/tickets/{n}/asignar", data={"csrf": g.csrf, "usuario": str(sup.id)})
    assert asignado() == sup.id
    with nueva_sesion(t.id) as db:
        assert db.execute(select(Notificacion).where(Notificacion.usuario_id == tec.id, Notificacion.titulo.like("Te han quitado%"))).first() is not None
    a = _entrar(web, admin, fabrica)
    a.post(f"/tickets/{n}/asignar", data={"csrf": a.csrf, "usuario": str(coord.id)})
    assert asignado() == coord.id
    c = _entrar(web, tec, fabrica)
    assert c.post(f"/tickets/{n}/asignar", data={"csrf": c.csrf, "usuario": str(tec.id)}).status_code == 404  # no lo ve


def test_correo_y_microsoft_unificados(web, fabrica):
    t = fabrica.empresa()
    admin = fabrica.usuario(t, "admin")
    g = _entrar(web, admin, fabrica)
    pagina = _ok(g, "/admin/correo").text
    assert "Cuenta de Microsoft 365 de la empresa" in pagina and "Correo y Microsoft 365" in pagina
    assert g.get("/admin/microsoft").headers["location"].startswith("/admin/correo")
    r = g.post("/admin/correo", data={"csrf": g.csrf, "direccion": "soporte@uno.es", "tipo": "m365", "cuenta": "empresa", "activo": "1"},
               follow_redirects=True)
    assert "Configura antes la cuenta de Microsoft 365" in r.text
    g.post("/admin/microsoft", data={"csrf": g.csrf, "entra_tenant_id": "inq-1", "client_id": "app-1", "secreto": "s3cr3t"})
    g.post("/admin/correo", data={"csrf": g.csrf, "direccion": "soporte@uno.es", "tipo": "m365", "cuenta": "empresa", "activo": "1", "para_envio": "1"})
    from app.servicios.buzones import config_buzon
    with nueva_sesion(t.id) as db:
        b = db.execute(select(Buzon)).scalar_one()
        assert descifrar_json(b.config_cifrada, "buzon") == {"usar_cuenta_empresa": True}
        cfg = config_buzon(db, b)
        assert (cfg["entra_tenant_id"], cfg["client_id"], cfg["client_secret"]) == ("inq-1", "app-1", "s3cr3t")
    assert "(cuenta de la empresa)" in _ok(g, "/admin/correo").text


def test_solicitar_autorizacion(web, fabrica):
    """El IT interino ya no es un nivel de contacto (0.17.0): ver tests/test_017.py."""
    t, tec, coord, n = _base(fabrica)
    with nueva_sesion(t.id) as db:
        e = db.execute(select(Empresa)).scalar_one()
        db.add(Contacto(tenant_id=t.id, nombre="Marta Directora", email="marta@cli.es", empresa_id=e.id, nivel="directivo"))
        db.commit()
    c = _entrar(web, tec, fabrica)
    ficha = _ok(c, f"/tickets/{n}").text
    assert "Solicitar autorización…" in ficha and 'value="marta@cli.es" data-nombre="Marta Directora"' in ficha
    _ = Usuario, ConfigSso, cifrar
