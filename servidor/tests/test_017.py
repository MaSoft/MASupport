"""0.17.0: IT interino como rol propio (Administración › Equipo, atado a una empresa cliente).

Ve todos los tickets y el inventario de SU empresa con pantallas de consulta y lo único que puede hacer es añadir notas
moradas para el equipo: ni responder al cliente, ni cambiar estados, ni crear tickets, ni tocar equipos. El nivel de
contacto «it_interino» desaparece.
"""

from sqlalchemy import func, select

from app.bd import nueva_sesion
from app.modelos import (
    Adjunto, Auditoria, CodigoVinculacion, Contacto, Empresa, Equipo, Mensaje, Notificacion, Tenant, Ticket, TicketEquipo, Usuario,
)
from app.permisos import exige_2fa
from app.servicios import tickets as svc
from tests.test_cierre import _base
from tests.test_it import _entrar
from tests.test_pantallas import _ok


def _escenario(fabrica):
    """Cliente «Cli» (ticket de Ana con nota interna y equipo) y otra empresa con su ticket y su equipo."""
    t, tec, coord, n = _base(fabrica)
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        cli = db.execute(select(Empresa).where(Empresa.nombre == "Cli")).scalar_one()
        otra = Empresa(tenant_id=t.id, nombre="Otra SL")
        db.add(otra)
        db.flush()
        luis = Contacto(tenant_id=t.id, nombre="Luis", email="luis@otra.es", empresa_id=otra.id)
        db.add(luis)
        db.flush()
        tk = db.execute(select(Ticket).where(Ticket.numero == n)).scalar_one()
        db.add(Mensaje(tenant_id=t.id, ticket_id=tk.id, autor_usuario_id=tec.id, autor_nombre="Técnica Uno", tipo="interno",
                       cuerpo="SECRETO-INTERNO: revisar el contrato"))
        db.add(Mensaje(tenant_id=t.id, ticket_id=tk.id, autor_nombre="", tipo="sistema", cuerpo="SISTEMA-OCULTO asignado"))
        ana = db.execute(select(Contacto).where(Contacto.email == "ana@cli.es")).scalar_one()
        segundo = svc.crear_ticket(db, ten, asunto="Impresora de recepción", cuerpo="Atasco", origen="manual", contacto=ana,
                                   empresa=cli, avisar_cliente=False)
        ajeno = svc.crear_ticket(db, ten, asunto="Ticket de otra empresa", cuerpo="x", origen="manual", contacto=luis,
                                 empresa=otra, avisar_cliente=False)
        eq = Equipo(tenant_id=t.id, empresa_id=cli.id, tipo="portatil", marca="Dell", modelo="Latitude 5440", numero_serie="CLI-001",
                    notas="Dock en recepción")
        eq_ajeno = Equipo(tenant_id=t.id, empresa_id=otra.id, tipo="portatil", marca="HP", modelo="EliteBook", numero_serie="OTRA-9")
        db.add_all([eq, eq_ajeno])
        db.flush()
        db.add(TicketEquipo(tenant_id=t.id, ticket_id=tk.id, equipo_id=eq.id))
        interno = db.execute(select(Mensaje).where(Mensaje.tipo == "interno")).scalar_one()
        adj = Adjunto(tenant_id=t.id, ticket_id=tk.id, mensaje_id=interno.id, nombre="interno.txt", tipo_mime="text/plain", tamano=1,
                      ruta="no-existe", sha256="0" * 64, interno=True)
        db.add(adj)
        db.commit()
        d = {"t": t, "tec": tec, "coord": coord, "n": n, "segundo": segundo.numero, "ajeno": ajeno.numero, "cli": cli.id,
             "eq": eq.id, "eq_ajeno": eq_ajeno.id, "adj": adj.id}
    d["it"] = fabrica.usuario(t, "it_interino", email="pablo@cli.es", nombre="Pablo IT", empresa_id=d["cli"], con_2fa=True,
                              registra_jornada=False)
    return d


def test_alta_desde_equipo_atada_a_una_empresa(web, fabrica):
    t = fabrica.empresa()
    admin = fabrica.usuario(t, "admin")
    with nueva_sesion(t.id) as db:
        e = Empresa(tenant_id=t.id, nombre="Cliente Alfa")
        db.add(e)
        db.commit()
        eid = e.id
    a = _entrar(web, admin, fabrica)
    pagina = _ok(a, "/admin/usuarios").text
    assert 'value="it_interino"' in pagina and "Empresa cliente" in pagina
    r = a.post("/admin/usuarios/nuevo", data={"csrf": a.csrf, "nombre": "Sin Empresa", "email": "sin@alfa.es", "rol": "it_interino"})
    assert r.status_code == 303
    r = a.post("/admin/usuarios/nuevo", data={"csrf": a.csrf, "nombre": "Pablo IT", "email": "pablo@alfa.es", "rol": "it_interino",
                                              "empresa": str(eid)})
    assert r.status_code == 303
    with nueva_sesion(t.id) as db:
        assert db.execute(select(Usuario).where(Usuario.email == "sin@alfa.es")).scalar_one_or_none() is None
        u = db.execute(select(Usuario).where(Usuario.email == "pablo@alfa.es")).scalar_one()
        assert (u.rol, u.empresa_id, u.registra_jornada) == ("it_interino", eid, False)
        assert not exige_2fa(u)  # de partida nadie tiene el doble factor obligatorio (0.17.0)
        assert db.execute(select(Auditoria).where(Auditoria.accion == "usuario_it_interino_creado")).first() is not None
        uid = u.id
    pagina = _ok(a, "/admin/usuarios").text
    assert "IT interino de clientes" in pagina and "Cliente Alfa" in pagina
    # Su rol no se cambia desde la tabla del equipo (ni a técnico ni a nada)
    a.post(f"/admin/usuarios/{uid}", data={"csrf": a.csrf, "accion": "rol", "rol": "admin"})
    a.post(f"/admin/usuarios/{uid}", data={"csrf": a.csrf, "accion": "jornada"})
    with nueva_sesion(t.id) as db:
        u = db.get(Usuario, uid)
        assert u.rol == "it_interino" and u.registra_jornada is False
    assert "IT interino de clientes" in _ok(a, "/admin/doble-factor").text


def test_ve_todo_lo_de_su_empresa_y_nada_de_otras(web, fabrica):
    d = _escenario(fabrica)
    p = _entrar(web, d["it"], fabrica)
    r = p.get("/inicio")
    assert r.status_code == 303 and r.headers["location"] == "/it-cliente"
    inicio = _ok(p, "/it-cliente").text
    assert "IT interino de Cli" in inicio and "/it-cliente/inventario" in inicio
    assert 'href="/tickets"' not in inicio and 'href="/agenda"' not in inicio and 'href="/asistencias"' not in inicio
    lista = _ok(p, "/it-cliente/tickets").text
    assert f"/it-cliente/tickets/{d['n']}" in lista and f"/it-cliente/tickets/{d['segundo']}" in lista
    assert f"/it-cliente/tickets/{d['ajeno']}" not in lista and "Ticket de otra empresa" not in lista
    assert "Impresora de recepción" not in _ok(p, "/it-cliente/tickets?q=VPN").text
    assert p.get(f"/it-cliente/tickets/{d['ajeno']}").status_code == 404
    ficha = _ok(p, f"/it-cliente/tickets/{d['n']}").text
    assert "No conecta" in ficha  # conversación pública
    assert "SECRETO-INTERNO" not in ficha and "SISTEMA-OCULTO" not in ficha  # ni notas internas ni mensajes del sistema
    assert "Técnica Uno" in ficha and "Latitude 5440" in ficha
    assert 'action="/tickets/' not in ficha and "/responder" not in ficha and "/propiedades" not in ficha
    # Inventario: solo su empresa y solo consulta
    inv = _ok(p, "/it-cliente/inventario").text
    assert "CLI-001" in inv and "OTRA-9" not in inv
    eq = _ok(p, f"/it-cliente/equipos/{d['eq']}").text
    assert "Dock en recepción" in eq and "<form" not in eq.split('<main class="contenido">')[1].split("</main>")[0]
    assert p.get(f"/it-cliente/equipos/{d['eq_ajeno']}").status_code == 404
    r = p.get(f"/equipos/{d['eq']}")
    assert r.status_code == 303 and r.headers["location"] == f"/it-cliente/equipos/{d['eq']}"
    # Adjunto de una nota interna: nunca
    assert p.get(f"/adjuntos/{d['adj']}").status_code == 404


def test_solo_puede_anadir_notas(web, fabrica):
    d = _escenario(fabrica)
    n = d["n"]
    with nueva_sesion(d["t"].id) as db:
        antes = db.execute(select(Ticket).where(Ticket.numero == n)).scalar_one()
        estado_antes, prioridad_antes = antes.estado, antes.prioridad
        mensajes_antes = db.execute(select(func.count()).select_from(Mensaje)).scalar()
        tickets_antes = db.execute(select(func.count()).select_from(Ticket)).scalar()
    p = _entrar(web, d["it"], fabrica)
    c = p.csrf
    # Nada de lo del personal ni del portal del cliente
    for url in ("/tickets", f"/tickets/{n}", "/tickets/nuevo", "/inventario", "/portal", "/portal/nuevo", f"/portal/tickets/{n}",
                "/agenda", "/asistencias", "/tiempo", "/tiempo/cronometros", "/pedidos", "/coordinacion", "/admin", "/contactos",
                "/empresas", "/documentacion", "/control-horario", "/conocimiento", "/estadisticas", "/perfil/app.apk"):
        assert p.get(url).status_code in (403, 404), url
    for url, datos in ((f"/tickets/{n}/responder", {"cuerpo": "hola", "tipo": "publico"}),
                       (f"/tickets/{n}/propiedades", {"estado": "resuelto", "prioridad": "baja"}),
                       (f"/tickets/{n}/resolver", {"modo": "resumen", "texto": "x"}),
                       ("/tickets/nuevo", {"asunto": "x", "cuerpo": "x"}),
                       (f"/portal/tickets/{n}/responder", {"cuerpo": "hola"}),
                       (f"/portal/tickets/{n}/cerrar", {}),
                       (f"/equipos/{d['eq']}", {"modelo": "Cambiado"}),
                       (f"/equipos/{d['eq']}/nota", {"texto": "x"})):
        assert p.post(url, data={"csrf": c, **datos}).status_code in (403, 404), url
    p.post("/perfil/movil/vincular", data={"csrf": c})  # redirige con aviso: la aplicación es para técnicos
    # La aplicación móvil tampoco
    assert web().post("/api/v1/sesion", json={"email": d["it"].email, "clave": fabrica.clave}).status_code == 401
    with nueva_sesion(d["t"].id) as db:
        t = db.execute(select(Ticket).where(Ticket.numero == n)).scalar_one()
        assert (t.estado, t.prioridad) == (estado_antes, prioridad_antes)
        assert db.execute(select(func.count()).select_from(Mensaje)).scalar() == mensajes_antes
        assert db.execute(select(func.count()).select_from(Ticket)).scalar() == tickets_antes
        assert db.get(Equipo, d["eq"]).modelo == "Latitude 5440"
        assert db.execute(select(func.count()).select_from(CodigoVinculacion)).scalar() == 0
    # Una clave en la nota no se guarda
    p.post(f"/it-cliente/tickets/{n}/nota", data={"csrf": c, "cuerpo": "La contraseña: Router2026!"})
    # La nota sí
    r = p.post(f"/it-cliente/tickets/{n}/nota", data={"csrf": c, "cuerpo": "El router se reinicia solo por las noches"})
    assert r.status_code == 303
    with nueva_sesion(d["t"].id) as db:
        notas = db.execute(select(Mensaje).where(Mensaje.tipo == "it")).scalars().all()
        assert len(notas) == 1 and notas[0].autor_usuario_id == d["it"].id and notas[0].autor_nombre == "Pablo IT"
        assert db.execute(select(Notificacion).where(Notificacion.usuario_id == d["coord"].id,
                                                     Notificacion.titulo.like("Nota del IT del cliente%"))).first()
    assert p.post(f"/it-cliente/tickets/{d['ajeno']}/nota", data={"csrf": c, "cuerpo": "x"}).status_code == 404
    assert "El router se reinicia" in _ok(p, f"/it-cliente/tickets/{n}").text
    # El equipo la ve en morado; los usuarios del cliente, nunca
    e = _entrar(web, d["tec"], fabrica)
    ficha = _ok(e, f"/tickets/{n}").text
    assert "El router se reinicia" in ficha and "IT del cliente" in ficha
    with nueva_sesion(d["t"].id) as db:
        ana = db.execute(select(Contacto).where(Contacto.email == "ana@cli.es")).scalar_one()
    usuaria = fabrica.usuario(d["t"], "cliente", email="ana@cli.es", contacto_id=ana.id)
    u = _entrar(web, usuaria, fabrica)
    assert "El router se reinicia" not in _ok(u, f"/portal/tickets/{n}").text
    assert u.post(f"/it-cliente/tickets/{n}/nota", data={"csrf": u.csrf, "cuerpo": "x"}).status_code == 403
    assert u.get("/it-cliente/tickets").status_code == 403


def test_sin_empresa_no_ve_nada(web, fabrica):
    d = _escenario(fabrica)
    with nueva_sesion(d["t"].id) as db:
        db.get(Usuario, d["it"].id).empresa_id = None
        db.commit()
    p = _entrar(web, d["it"], fabrica)
    assert p.get("/it-cliente/tickets").status_code == 403
    assert p.get(f"/it-cliente/tickets/{d['n']}").status_code == 403


def test_nivel_de_contacto_it_interino_eliminado(web, fabrica):
    t, tec, coord, n = _base(fabrica)
    admin = fabrica.usuario(t, "admin")
    with nueva_sesion(t.id) as db:
        ana = db.execute(select(Contacto).where(Contacto.email == "ana@cli.es")).scalar_one()
        cid = ana.id
    a = _entrar(web, admin, fabrica)
    pagina = _ok(a, f"/contactos/{cid}").text
    assert 'value="it_interino"' not in pagina and "Administración › Equipo" in pagina
    a.post(f"/contactos/{cid}", data={"csrf": a.csrf, "nombre": "Ana", "email": "ana@cli.es", "nivel": "it_interino"})
    with nueva_sesion(t.id) as db:
        assert db.get(Contacto, cid).nivel == "usuario"
