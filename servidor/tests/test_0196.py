"""0.19.6: conocimiento con DOS soluciones por artículo (interna y a mostrar), kilómetros dentro de Asistencias (ver
test_014) y dominio de una raíz ya verificada que se verifica solo con el CNAME."""

from types import SimpleNamespace

import dns.resolver
from sqlalchemy import select

from app.bd import fijar_tenant, nueva_sesion
from app.modelos import ArticuloConocimiento, Contacto, Dominio, Empresa
from app.servicios import conocimiento as kb
from app.servicios.dominios import raiz
from tests.test_it import _entrar


def _portal(web, fabrica, t, nivel, email):
    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        e = db.execute(select(Empresa)).scalars().first() or Empresa(tenant_id=t.id, nombre="Cliente SL")
        db.add(e)
        db.flush()
        c = Contacto(tenant_id=t.id, nombre=email, email=email, empresa_id=e.id, nivel=nivel)
        db.add(c)
        db.commit()
        cid = c.id
    return _entrar(web, fabrica.usuario(t, "cliente", email=email, contacto_id=cid, con_2fa=False), fabrica)


def test_articulo_con_dos_soluciones_y_quien_ve_cada_una(web, fabrica):
    t = fabrica.empresa()
    a = _entrar(web, fabrica.usuario(t, "admin", con_2fa=False), fabrica)
    a.post("/conocimiento", data={"csrf": a.csrf, "titulo": "La VPN no conecta", "sintomas": "Error 809",
                                  "solucion": "Técnico: revisar el puerto 1701 en el router.", "niveles_ver": ["directivo"],
                                  "solucion_mostrar": "1. Reinicia el router de casa.\n2. Vuelve a conectar."})
    a.post("/conocimiento", data={"csrf": a.csrf, "titulo": "Certificado del servidor", "solucion": "Renovar con certbot."})
    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        arts = {x.titulo: x for x in db.execute(select(ArticuloConocimiento)).scalars()}
        for x in arts.values():
            x.estado = "publicado"
        db.commit()
        vpn, cert = arts["La VPN no conecta"], arts["Certificado del servidor"]
    assert vpn.solucion and vpn.solucion_mostrar and vpn.niveles_ver == ",directivo," and vpn.publico
    assert not cert.solucion_mostrar and not cert.publico
    # El equipo ve las dos en la ficha y la lista ya no está partida en «Internas / A mostrar».
    ficha = a.get(f"/conocimiento/{vpn.id}").text
    assert "Solución interna" in ficha and "Solución a mostrar" in ficha and "puerto 1701" in ficha and "Reinicia el router" in ficha
    lista = a.get("/conocimiento").text
    assert "vista=mostrar" not in lista and "La VPN no conecta" in lista and "Certificado del servidor" in lista
    # Usuario: solo la parte a mostrar; el artículo solo interno no existe para él.
    u = _portal(web, fabrica, t, "usuario", "usu@cli.es")
    p = u.get(f"/portal/ayuda/{vpn.id}").text
    assert "Reinicia el router" in p and "puerto 1701" not in p
    assert u.get(f"/portal/ayuda/{cert.id}").status_code == 404
    assert "Certificado del servidor" not in u.get("/portal/ayuda").text
    # Directivo (marcado en la interna): las dos.
    d = _portal(web, fabrica, t, "directivo", "dir@cli.es")
    p = d.get(f"/portal/ayuda/{vpn.id}").text
    assert "Reinicia el router" in p and "puerto 1701" in p and "Solución detallada" in p


def test_parte_mostrar_quita_los_pasos_de_tecnico():
    texto = "1. Apaga la impresora.\n2. Técnico: vaciar la cola del spooler.\n3. Vuelve a imprimir."
    assert kb.parte_mostrar(texto) == "1. Apaga la impresora.\n2. Vuelve a imprimir."


def test_raiz_de_dominio():
    assert raiz("clientes.masoft.es") == "masoft.es" and raiz("soporte.empresa.com.es") == "empresa.com.es" and raiz("masoft.es") == "masoft.es"


def test_subdominio_de_raiz_verificada_solo_con_cname(web, fabrica, monkeypatch):
    t = fabrica.empresa(host="soporte.masoft.test")  # su dominio principal ya está verificado (raíz masoft.test)
    a = _entrar(web, fabrica.usuario(t, "admin", con_2fa=False), fabrica, host="soporte.masoft.test")
    a.post("/admin/dominios", data={"csrf": a.csrf, "host": "clientes.masoft.test", "tipo": "usuarios"})
    pantalla = a.get("/admin/dominios").text
    assert "un solo registro" in pantalla
    with nueva_sesion(t.id) as db:
        did = db.execute(select(Dominio.id).where(Dominio.host == "clientes.masoft.test")).scalar_one()

    def sin_cname(nombre, tipo, lifetime=10):
        raise dns.resolver.NXDOMAIN()
    monkeypatch.setattr(dns.resolver, "resolve", sin_cname)
    r = a.post(f"/admin/dominios/{did}/comprobar", data={"csrf": a.csrf}, follow_redirects=True)
    assert "CNAME clientes.masoft.test: no existe" in r.text and "TXT" not in r.text.split("Aún no está verificado")[1][:300]

    def con_cname(nombre, tipo, lifetime=10):
        if tipo == "CNAME" and nombre == "clientes.masoft.test":
            return [SimpleNamespace(to_text=lambda: "plataforma.test.")]
        if tipo == "A":
            return [SimpleNamespace(to_text=lambda: "203.0.113.10")]
        raise dns.resolver.NXDOMAIN()
    monkeypatch.setattr(dns.resolver, "resolve", con_cname)
    a.post(f"/admin/dominios/{did}/comprobar", data={"csrf": a.csrf})
    with nueva_sesion(t.id) as db:
        assert db.get(Dominio, did).verificado is True
    # Otra empresa sin esa raíz verificada: con el CNAME no basta, necesita el TXT.
    otra = fabrica.empresa(nombre="Otra", host="otra.test")
    b = _entrar(web, fabrica.usuario(otra, "admin", con_2fa=False), fabrica, host="otra.test")
    b.post("/admin/dominios", data={"csrf": b.csrf, "host": "tecnicos.masoft.test", "tipo": "soporte"})
    with nueva_sesion(otra.id) as db:
        oid = db.execute(select(Dominio.id).where(Dominio.host == "tecnicos.masoft.test")).scalar_one()
    b.post(f"/admin/dominios/{oid}/comprobar", data={"csrf": b.csrf})
    with nueva_sesion(otra.id) as db:
        assert db.get(Dominio, oid).verificado is False


def test_asignar_pulsando_sobre_el_nombre_segun_jerarquia(web, fabrica):
    """Sin asignar: el menú sale al pulsar «Sin asignar» (técnico: solo él; supervisor: él y técnicos). Asignado: solo
    administrador y coordinador reasignan pulsando sobre el nombre del técnico."""
    from app.modelos import Tenant, Ticket, Usuario
    from app.servicios import tickets as svc
    t = fabrica.empresa(ajustes={"tecnicos_ven_cola": True})
    coord = fabrica.usuario(t, "coordinador", nombre="Laura", con_2fa=False)
    tec = fabrica.usuario(t, "tecnico", nombre="Ana", con_2fa=False)
    tec2 = fabrica.usuario(t, "tecnico", nombre="Javier", con_2fa=False)
    fabrica.usuario(t, "supervisor", nombre="Carlos", con_2fa=False)
    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        tk = svc.crear_ticket(db, db.get(Tenant, t.id), asunto="Sin red en la oficina", cuerpo="x", origen="telefono", avisar_cliente=False)
        db.commit()
        n = tk.numero
    c = _entrar(web, coord, fabrica)
    lista = c.get("/tickets?vista=todos").text
    assert "asignador-nombre sin" in lista and "Técnicos" in lista and "Supervisores" in lista and ">Ana<" in lista
    assert '<select name="usuario"' not in lista  # ya no hay desplegable + botón «Asignar»
    a = _entrar(web, tec, fabrica)
    p = a.get("/tickets?vista=todos").text
    assert f'action="/tickets/{n}/asignarme"' in p and ">Javier<" not in p  # el técnico solo se asigna a sí mismo
    a.post(f"/tickets/{n}/asignar", data={"csrf": a.csrf, "usuario": str(tec2.id)})
    a.post(f"/tickets/{n}/asignarme", data={"csrf": a.csrf})
    with nueva_sesion(t.id) as db:
        assert db.get(Ticket, db.execute(select(Ticket.id).where(Ticket.numero == n)).scalar_one()).asignado_id == tec.id
    # Asignado: el coordinador lo reasigna desde el nombre; el técnico ya no tiene menú.
    assert f'action="/tickets/{n}/asignar"' in c.get("/tickets?vista=todos").text
    assert f'action="/tickets/{n}/asignar"' not in a.get("/tickets?vista=todos").text
    c.post(f"/tickets/{n}/asignar", data={"csrf": c.csrf, "usuario": str(tec2.id)})
    with nueva_sesion(t.id) as db:
        assert db.execute(select(Ticket.asignado_id).where(Ticket.numero == n)).scalar_one() == tec2.id
    _ = Usuario
