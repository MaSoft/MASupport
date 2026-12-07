"""Contactos: niveles (usuario solo tickets; autorizado y directivo piden material y aprueban presupuestos; directivo se
destaca) y personas en copia (contactos de la empresa o correos externos): avisos, respuestas por correo y permisos."""

import re

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Contacto, CorreoSaliente, Empresa, Mensaje, Pedido, Tenant, Ticket, TicketCopia, Usuario
from app.servicios import correo_entrante, it
from app.servicios import tickets as svc
from tests.test_flujos import _buzon
from tests.test_it import _api, _entrar
from tests.test_pantallas import _ok


def _escenario(fabrica):
    """Cliente con tres contactos con acceso al portal (uno por nivel), otro cliente y un ticket de la usuaria."""
    t = fabrica.empresa()
    tec = fabrica.usuario(t, "tecnico", nombre="Técnica")
    adm = fabrica.usuario(t, "administracion", nombre="Administración")
    ids = {}
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        e = Empresa(tenant_id=t.id, nombre="Cliente Uno", dominios_correo="cli.es")
        otra = Empresa(tenant_id=t.id, nombre="Otro cliente")
        db.add_all([e, otra])
        db.flush()
        for nivel, nombre in (("usuario", "Ana"), ("autorizado", "Berta"), ("directivo", "Carlos")):
            c = Contacto(tenant_id=t.id, empresa_id=e.id, nombre=nombre, email=f"{nombre.lower()}@cli.es", nivel=nivel)
            db.add(c)
            db.flush()
            u = Usuario(tenant_id=t.id, email=c.email, nombre=nombre, rol="cliente", contacto_id=c.id,
                        password_hash=db.get(Usuario, tec.id).password_hash)
            db.add(u)
            db.flush()
            ids[nivel] = (c.id, u)
        ajeno = Contacto(tenant_id=t.id, empresa_id=otra.id, nombre="Ajeno", email="ajeno@otro.es")
        db.add(ajeno)
        db.flush()
        tk = svc.crear_ticket(db, ten, asunto="No imprime", cuerpo="La impresora no va", origen="portal",
                              contacto=db.get(Contacto, ids["usuario"][0]), asignado=db.get(Usuario, tec.id), avisar_cliente=False)
        db.commit()
        return {"t": t, "tec": tec, "adm": adm, "ids": ids, "empresa_id": e.id, "ticket": tk.numero}


def test_niveles_en_el_portal(web, fabrica):
    d = _escenario(fabrica)
    ana = _entrar(web, d["ids"]["usuario"][1], fabrica)
    r = _ok(ana, "/portal")
    assert 'href="/portal/pedidos"' not in r.text and 'href="/portal/equipos"' not in r.text
    for url in ("/portal/pedidos", "/portal/equipos"):
        assert ana.get(url).status_code == 403
    assert ana.post("/portal/pedidos/nuevo", data={"csrf": ana.csrf, "lineas": "1 x Ratón"}).status_code == 403
    berta = _entrar(web, d["ids"]["autorizado"][1], fabrica)
    assert 'href="/portal/pedidos"' in _ok(berta, "/portal").text
    r = berta.post("/portal/pedidos/nuevo", data={"csrf": berta.csrf, "lineas": "2 x Ratón inalámbrico\nMonitor de 24 pulgadas",
                                                  "descripcion": "Puesto nuevo", "ticket": str(d["ticket"])})
    assert r.status_code == 303
    with nueva_sesion(d["t"].id) as db:
        p = db.execute(select(Pedido)).scalar_one()
        # El ticket es de Ana y Berta no lo ve: no se puede colgar un pedido de un ticket ajeno.
        assert p.estado == "solicitado" and p.ticket_id is None
        assert [(l.cantidad, l.descripcion) for l in it.lineas_de(db, p)] == [(2, "Ratón inalámbrico"), (1, "Monitor de 24 pulgadas")]
        it.presupuestar(db, db.get(Tenant, d["t"].id), p, "P-77", db.get(Usuario, d["adm"].id))
        # Los pedidos de otros contactos solo se ven con «ve los de su empresa» (misma regla que los tickets).
        db.get(Contacto, d["ids"]["directivo"][0]).ve_tickets_empresa = True
        db.commit()
        numero = p.numero
    # Ana (usuario) no puede aprobarlo aunque conozca el número; Carlos (directivo) sí.
    assert ana.post(f"/portal/pedidos/{numero}/aceptar", data={"csrf": ana.csrf}).status_code == 403
    carlos = _entrar(web, d["ids"]["directivo"][1], fabrica)
    assert "Aprobar presupuesto" in _ok(carlos, "/portal/pedidos").text
    assert carlos.post(f"/portal/pedidos/{numero}/aceptar", data={"csrf": carlos.csrf}).status_code == 303
    with nueva_sesion(d["t"].id) as db:
        assert db.execute(select(Pedido)).scalar_one().estado == "aceptado"


def test_directivo_destacado(web, fabrica):
    d = _escenario(fabrica)
    carlos = _entrar(web, d["ids"]["directivo"][1], fabrica)
    # Carlos ve los tickets en los que está en copia; escribe en el de Ana.
    with nueva_sesion(d["t"].id) as db:
        tk = db.execute(select(Ticket)).scalar_one()
        svc.poner_en_copia(db, db.get(Tenant, d["t"].id), tk, "carlos@cli.es", puesto_por="Ana", avisar=False)
        db.commit()
    assert carlos.post(f"/portal/tickets/{d['ticket']}/responder", data={"csrf": carlos.csrf, "cuerpo": "Es urgente, por favor"}).status_code == 303
    tec = _entrar(web, d["tec"], fabrica)
    r = _ok(tec, f"/tickets/{d['ticket']}")
    assert "mensaje cliente directivo" in r.text and r.text.count("chip directivo") == 1
    c, cab = _api(web, d["tec"], fabrica)
    msgs = c.get(f"/api/v1/tickets/{d['ticket']}", headers=cab).json()["mensajes"]
    assert [m["directivo"] for m in msgs if m["de_cliente"]] == [False, True]


def test_copias_internas_y_externas(web, fabrica):
    d = _escenario(fabrica)
    tec = _entrar(web, d["tec"], fabrica)
    ficha = f"/tickets/{d['ticket']}"
    # Sugerencias: compañeros de la empresa, no la propia Ana ni contactos de otro cliente.
    r = _ok(tec, ficha)
    assert 'value="berta@cli.es"' in r.text and 'value="ana@cli.es"' not in r.text and "ajeno@otro.es" not in r.text
    for email in ("Berta@cli.es", "jefe@proveedor.com", "ajeno@otro.es"):
        assert tec.post(f"{ficha}/copias", data={"csrf": tec.csrf, "email": email}).status_code == 303
    for malo in ("no-es-correo", "ana@cli.es", "berta@cli.es"):
        r = tec.post(f"{ficha}/copias", data={"csrf": tec.csrf, "email": malo}, follow_redirects=True)
        assert r.status_code == 200 and "En copia" in r.text
    with nueva_sesion(d["t"].id) as db:
        copias = {c.email: c for c in db.execute(select(TicketCopia)).scalars()}
        assert set(copias) == {"berta@cli.es", "jefe@proveedor.com", "ajeno@otro.es"}
        assert copias["berta@cli.es"].contacto_id == d["ids"]["autorizado"][0]
        # Un contacto de OTRO cliente no queda enlazado: es externo y no lo ve en su portal.
        assert copias["jefe@proveedor.com"].contacto_id is None and copias["ajeno@otro.es"].contacto_id is None
        assert {c.para for c in db.execute(select(CorreoSaliente)).scalars()} == set(copias)
        db.execute(CorreoSaliente.__table__.delete())
        db.commit()
    # Berta (en copia) ve el ticket en su portal; Carlos (no está en copia ni ve los de su empresa) no.
    berta = _entrar(web, d["ids"]["autorizado"][1], fabrica)
    assert "No imprime" in _ok(berta, f"/portal/tickets/{d['ticket']}").text
    carlos = _entrar(web, d["ids"]["directivo"][1], fabrica)
    assert carlos.get(f"/portal/tickets/{d['ticket']}").status_code == 404
    # Respuesta pública: a Ana y a las tres copias. Nota interna: a nadie.
    tec.post(f"{ficha}/responder", data={"csrf": tec.csrf, "cuerpo": "Nota solo nuestra", "tipo": "interno"})
    tec.post(f"{ficha}/responder", data={"csrf": tec.csrf, "cuerpo": "Cambiamos el tóner", "tipo": "publico"})
    with nueva_sesion(d["t"].id) as db:
        enviados = list(db.execute(select(CorreoSaliente)).scalars())
        assert sorted(c.para for c in enviados) == ["ajeno@otro.es", "ana@cli.es", "berta@cli.es", "jefe@proveedor.com"]
        assert all("Nota solo nuestra" not in c.cuerpo for c in enviados)
        db.execute(CorreoSaliente.__table__.delete())
        # El externo contesta por correo: se añade al ticket y avisa a Ana y a las otras copias, no a él mismo.
        ten = db.get(Tenant, d["t"].id)
        b = _buzon(db, d["t"])
        base = dict(nombre="Jefe", html="", referencias=[], cabeceras={}, archivos=[])
        r = correo_entrante.procesar(db, ten, b, remitente="jefe@proveedor.com", asunto=f"RE: [#{d['ticket']}] No imprime",
                                     texto="Autorizo el cambio", message_id="<cc1@x>", **base)
        assert r == "respuesta"
        m = db.execute(select(Mensaje).where(Mensaje.cuerpo == "Autorizo el cambio")).scalar_one()
        assert m.tipo == "publico" and m.autor_nombre == "jefe@proveedor.com" and m.autor_contacto_id is None
        assert sorted(c.para for c in db.execute(select(CorreoSaliente)).scalars()) == ["ajeno@otro.es", "ana@cli.es", "berta@cli.es"]
        # El contacto de otro cliente en copia también puede contestar (como externo, sin crear otro ticket).
        r = correo_entrante.procesar(db, ten, b, remitente="ajeno@otro.es", asunto=f"RE: [#{d['ticket']}] No imprime",
                                     texto="Recibido", message_id="<cc2@x>", **base)
        assert r == "respuesta" and db.execute(select(Ticket)).scalars().all().__len__() == 1
        db.commit()
    # Quitar: Berta no puede quitar a otros (no abrió la solicitud), pero sí a sí misma; Ana puede quitar a cualquiera.
    with nueva_sesion(d["t"].id) as db:
        copias = {c.email: c.id for c in db.execute(select(TicketCopia)).scalars()}
    r = berta.post(f"/portal/tickets/{d['ticket']}/copias/{copias['jefe@proveedor.com']}/quitar", data={"csrf": berta.csrf})
    assert r.status_code == 303
    with nueva_sesion(d["t"].id) as db:
        assert db.get(TicketCopia, copias["jefe@proveedor.com"]) is not None
    ana = _entrar(web, d["ids"]["usuario"][1], fabrica)
    assert ana.post(f"/portal/tickets/{d['ticket']}/copias/{copias['jefe@proveedor.com']}/quitar", data={"csrf": ana.csrf}).status_code == 303
    r = berta.post(f"/portal/tickets/{d['ticket']}/copias/{copias['berta@cli.es']}/quitar", data={"csrf": berta.csrf})
    assert r.status_code == 303 and r.headers["location"].startswith("/portal")
    assert berta.get(f"/portal/tickets/{d['ticket']}").status_code == 404
    with nueva_sesion(d["t"].id) as db:
        assert {c.email for c in db.execute(select(TicketCopia)).scalars()} == {"ajeno@otro.es"}


def test_copia_al_crear_desde_el_portal(web, fabrica):
    d = _escenario(fabrica)
    ana = _entrar(web, d["ids"]["usuario"][1], fabrica)
    r = _ok(ana, "/portal/nuevo")
    assert 'value="carlos@cli.es"' in r.text and 'value="ana@cli.es"' not in r.text
    r = ana.post("/portal/nuevo", data={"csrf": ana.csrf, "asunto": "Sin correo", "descripcion": "No llega el correo",
                                        "copia": "carlos@cli.es, externo@asesoria.es; mal"})
    assert r.status_code == 303
    numero = int(re.search(r"/portal/tickets/(\d+)", r.headers["location"]).group(1))
    with nueva_sesion(d["t"].id) as db:
        tk = db.execute(select(Ticket).where(Ticket.numero == numero)).scalar_one()
        assert {c.email for c in svc.copias_de(db, tk)} == {"carlos@cli.es", "externo@asesoria.es"}
        aviso = db.execute(select(CorreoSaliente).where(CorreoSaliente.para == "externo@asesoria.es")).scalar_one()
        assert "Ana le ha puesto en copia" in aviso.cuerpo and "No llega el correo" in aviso.cuerpo
    r = _ok(ana, f"/portal/tickets/{numero}")
    assert "Externo, solo por correo" in r.text and "carlos@cli.es" in r.text


def test_copia_al_crear_y_al_responder(web, fabrica):
    d = _escenario(fabrica)
    tec = _entrar(web, d["tec"], fabrica)
    # Nuevo ticket del equipo con copia y acuse: la persona en copia recibe el aviso
    r = tec.post("/tickets/nuevo", data={"csrf": tec.csrf, "asunto": "Alta de usuario", "descripcion": "Para el lunes",
                                         "empresa_id": str(d["empresa_id"]), "contacto_id": str(d["ids"]["usuario"][0]),
                                         "origen": "telefono", "tipo": "incidencia", "copia": "rrhh@cli.es, mal", "avisar_cliente": "1"})
    assert r.status_code == 303
    with nueva_sesion(d["t"].id) as db:
        nuevo = db.execute(select(Ticket).where(Ticket.asunto == "Alta de usuario")).scalar_one()
        assert [c.email for c in svc.copias_de(db, nuevo)] == ["rrhh@cli.es"]
        assert db.execute(select(CorreoSaliente).where(CorreoSaliente.para == "rrhh@cli.es")).scalars().first()
        db.execute(CorreoSaliente.__table__.delete())
        db.commit()
    # Responder poniendo a alguien en copia: recibe esa respuesta (un solo correo, sin aviso aparte)
    tec.post(f"/tickets/{d['ticket']}/responder", data={"csrf": tec.csrf, "cuerpo": "Cambiamos el tóner", "tipo": "publico",
                                                        "copia": "jefe@proveedor.com"})
    with nueva_sesion(d["t"].id) as db:
        correos = [c for c in db.execute(select(CorreoSaliente).where(CorreoSaliente.para == "jefe@proveedor.com")).scalars()]
        assert len(correos) == 1 and "Cambiamos el tóner" in correos[0].cuerpo
        db.execute(CorreoSaliente.__table__.delete())
        db.commit()
    # Desde el portal, igual
    ana = _entrar(web, d["ids"]["usuario"][1], fabrica)
    ana.post(f"/portal/tickets/{d['ticket']}/responder", data={"csrf": ana.csrf, "cuerpo": "Os paso a Berta", "copia": "berta@cli.es"})
    with nueva_sesion(d["t"].id) as db:
        tk = db.execute(select(Ticket).where(Ticket.numero == d["ticket"])).scalar_one()
        assert {c.email for c in svc.copias_de(db, tk)} == {"jefe@proveedor.com", "berta@cli.es"}
        correos = [c for c in db.execute(select(CorreoSaliente).where(CorreoSaliente.para == "berta@cli.es")).scalars()]
        assert len(correos) == 1 and "Os paso a Berta" in correos[0].cuerpo
