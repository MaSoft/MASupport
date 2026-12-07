"""Escalado de tickets, destacados y seguimiento personales, y proyectos con archivos y técnicos asignados."""

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Contacto, Escalado, Notificacion, Proyecto, Tenant, Ticket, TicketMarca, TicketNovedad, Usuario
from app.servicios import tickets as svc
from tests.test_cierre import _base
from tests.test_it import _entrar
from tests.test_pantallas import _ok


def _avisados(tid, titulo):
    with nueva_sesion(tid) as db:
        return {n.usuario_id for n in db.execute(select(Notificacion).where(Notificacion.titulo.like(titulo + "%"))).scalars()}


def test_escalar_avisa_a_coordinacion_y_administracion_ve_solo_lo_suyo(web, fabrica):
    t, tec, coord, n = _base(fabrica)
    adm = fabrica.usuario(t, "administracion", nombre="Rosa Administración")
    c = _entrar(web, tec, fabrica)
    assert "Escalar a coordinación" in _ok(c, f"/tickets/{n}").text
    r = c.post(f"/tickets/{n}/escalar", data={"csrf": c.csrf, "tipo": "apoyo", "motivo": " "}, follow_redirects=True)
    assert "Explica el motivo" in r.text
    c.post(f"/tickets/{n}/escalar", data={"csrf": c.csrf, "tipo": "apoyo", "motivo": "No sé configurar el RAID"})
    assert _avisados(t.id, f"Escalado #{n}") == {coord.id}  # todo a coordinación
    ficha = _ok(c, f"/tickets/{n}").text
    assert "Escalado: Necesito apoyo técnico" in ficha and "Dar por atendido" not in ficha  # el técnico no lo atiende
    r = c.post(f"/tickets/{n}/escalar", data={"csrf": c.csrf, "tipo": "conflicto", "motivo": "otra vez"}, follow_redirects=True)
    assert "ya está escalado" in r.text
    g = _entrar(web, coord, fabrica)
    assert "Escalados" in _ok(g, "/coordinacion").text and "No sé configurar el RAID" in _ok(g, "/escalados").text
    g.post(f"/tickets/{n}/escalado/atendido", data={"csrf": g.csrf, "respuesta": "Te mando a Javier"})
    assert tec.id in _avisados(t.id, f"Escalado atendido en #{n}")
    # Escalado para administración: le llega también a ese rol, que ve solo ese ticket mientras siga escalado
    c.post(f"/tickets/{n}/escalar", data={"csrf": c.csrf, "tipo": "administracion", "motivo": "El cliente pide la factura del mes"})
    assert _avisados(t.id, f"Escalado #{n}: Ticket para administración") == {coord.id, adm.id}
    a = _entrar(web, adm, fabrica)
    assert "Escalados" in _ok(a, "/escalados").text
    vista = _ok(a, f"/escalados/{n}").text
    assert "El cliente pide la factura" in vista and "Nota interna" in vista
    assert a.get(f"/tickets/{n}").status_code in (403, 303)  # la ficha completa del equipo, no
    a.post(f"/escalados/{n}/nota", data={"csrf": a.csrf, "texto": "Factura enviada por correo"})
    a.post(f"/tickets/{n}/escalado/atendido", data={"csrf": a.csrf})
    assert a.get(f"/escalados/{n}").status_code == 404  # ya atendido: deja de verlo
    with nueva_sesion(t.id) as db:
        assert db.execute(select(Escalado).where(Escalado.atendido_en.is_(None))).first() is None
        cuerpos = [m.cuerpo for m in db.execute(select(svc.Mensaje)).scalars()]
    assert "Factura enviada por correo" in cuerpos and any(x.startswith("Escalado atendido por Rosa") for x in cuerpos)


def test_destacados_personales_con_observaciones_y_archivo(web, fabrica):
    t, tec, coord, n = _base(fabrica)
    c = _entrar(web, tec, fabrica)
    assert 'href="/destacados"' not in _ok(c, "/inicio").text  # sin destacados no sale la sección
    # La nota se pide en un diálogo al pulsar «Destacar», no en un cuadro suelto en la ficha ni en el listado
    ficha = _ok(c, f"/tickets/{n}").text
    assert 'data-abrir-dialogo="dlg-destacar"' in ficha and ficha.index("<textarea id=\"m-nota\"") > ficha.index('<dialog id="dlg-destacar"')
    c.post(f"/tickets/{n}/marca/destacado", data={"csrf": c.csrf, "nota": "Revisar el lunes con el cliente"})
    assert 'href="/destacados"' in _ok(c, "/inicio").text
    lista = _ok(c, "/destacados").text
    assert "Revisar el lunes con el cliente" in lista
    cuerpo_tabla = lista[lista.index("<tbody>"):lista.index("</tbody>")]
    assert "<textarea" not in cuerpo_tabla and "Guardar" not in cuerpo_tabla and 'data-abrir-dialogo="obs-' in cuerpo_tabla
    with nueva_sesion(t.id) as db:
        m = db.execute(select(TicketMarca)).scalar_one()
    c.post(f"/marcas/{m.id}/archivar", data={"csrf": c.csrf})
    pagina = _ok(c, "/destacados").text
    assert "Ver archivados (1)" in pagina and "Revisar el lunes" not in pagina
    assert 'href="/destacados"' in _ok(c, "/inicio").text  # archivado: la sección sigue
    assert "Revisar el lunes" in _ok(c, "/destacados?archivados=1").text
    # Personales: coordinación no ve los destacados del técnico
    assert 'href="/destacados"' not in _ok(_entrar(web, coord, fabrica), "/inicio").text
    c.post(f"/marcas/{m.id}/quitar", data={"csrf": c.csrf})
    assert 'href="/destacados"' not in _ok(c, "/inicio").text


def test_seguimiento_solo_gestion_y_novedades_aparte(web, fabrica):
    t, tec, coord, n = _base(fabrica)
    c = _entrar(web, tec, fabrica)
    assert c.post(f"/tickets/{n}/marca/seguimiento", data={"csrf": c.csrf}).status_code == 403
    g = _entrar(web, coord, fabrica)
    assert "Seguir este ticket" in _ok(g, f"/tickets/{n}").text
    g.post(f"/tickets/{n}/marca/seguimiento", data={"csrf": g.csrf})
    with nueva_sesion(t.id) as db:
        ten, tk = db.get(Tenant, t.id), db.execute(select(Ticket)).scalar_one()
        svc.responder(db, ten, tk, "Sigue fallando", contacto=db.execute(select(Contacto)).scalars().first(), avisar=False)
        svc.responder(db, ten, tk, "Nota del coordinador", usuario=db.get(Usuario, coord.id), interno=True, avisar=False)  # suya: no cuenta
        db.commit()
    c.post(f"/tickets/{n}/propiedades", data={"csrf": c.csrf, "estado": "abierto", "prioridad": "alta", "tipo": "peticion"})
    with nueva_sesion(t.id) as db:
        textos = [x.texto for x in db.execute(select(TicketNovedad).where(TicketNovedad.usuario_id == coord.id)).scalars()]
    assert any(x.startswith("Mensaje de Ana") for x in textos) and any("Prioridad: Alta" in x for x in textos)
    assert any(x.startswith("Tipo: Petición") for x in textos) and not any("Nota del coordinador" in x for x in textos)
    inicio = _ok(g, "/inicio").text
    assert 'href="/seguimiento"' in inicio and "contador rojo" in inicio
    assert "Sigue fallando" in _ok(g, "/seguimiento").text
    _ok(g, f"/tickets/{n}")  # al abrirlo, sus novedades pasan a leídas
    with nueva_sesion(t.id) as db:
        assert db.execute(select(TicketNovedad).where(TicketNovedad.leida.is_(False))).first() is None


def test_proyecto_con_archivos_y_tecnicos_asignados(web, fabrica):
    t, tec, coord, n = _base(fabrica)
    otro = fabrica.usuario(t, "tecnico", nombre="Javier Técnico")
    with nueva_sesion(t.id) as db:
        tk = db.execute(select(Ticket)).scalar_one()
        p = Proyecto(tenant_id=t.id, numero=1, nombre="Migración del servidor", empresa_id=tk.empresa_id, estado="en_curso",
                     descripcion="Pasar el servidor a la nube", notas_equipo="Accesos en el gestor de claves de la oficina")
        db.add(p)
        db.flush()
        tk.proyecto_id = p.id
        db.commit()
    j = _entrar(web, otro, fabrica)
    assert j.get("/proyectos/1").status_code == 404 and j.get(f"/tickets/{n}").status_code == 404
    g = _entrar(web, coord, fabrica)
    g.post("/proyectos/1/tecnicos", data={"csrf": g.csrf, "tecnicos": [str(otro.id)]})
    assert otro.id in _avisados(t.id, "Te han asignado al proyecto 1")
    r = g.post("/proyectos/1/archivos", data={"csrf": g.csrf}, files={"archivos": ("plano_red.pdf", b"%PDF-1.4 plano", "application/pdf")}, follow_redirects=True)
    assert "1 archivo añadido" in r.text
    # El técnico asignado ve el proyecto, sus notas, el archivo y los tickets del proyecto, sin los controles de coordinación
    j = _entrar(web, otro, fabrica)
    assert 'href="/proyectos"' in _ok(j, "/inicio").text
    ficha = _ok(j, "/proyectos/1").text
    assert "Accesos en el gestor de claves" in ficha and "plano_red.pdf" in ficha and "Enviar informe" not in ficha and "Vincular" not in ficha
    assert "Pasar el servidor a la nube" in ficha
    with nueva_sesion(t.id) as db:
        from app.modelos import Adjunto
        aid = db.execute(select(Adjunto).where(Adjunto.proyecto_id.is_not(None))).scalar_one().id
    assert j.get(f"/adjuntos/{aid}").content == b"%PDF-1.4 plano"
    assert j.get(f"/tickets/{n}").status_code == 200
    assert j.post("/proyectos/1/notas", data={"csrf": j.csrf, "notas_equipo": "x"}).status_code == 403
    assert j.post(f"/proyectos/1/archivos/{aid}/quitar", data={"csrf": j.csrf}).status_code == 403  # no lo subió él
    assert _entrar(web, fabrica.usuario(t, "tecnico"), fabrica).get(f"/adjuntos/{aid}").status_code == 404


def test_coordinacion_asigna_la_configuracion_de_un_equipo_a_un_tecnico(web, fabrica):
    from app.modelos import ConfiguracionEquipo, Empresa, Equipo, PlantillaConfig
    t, tec, coord, _n = _base(fabrica)
    with nueva_sesion(t.id) as db:
        emp = db.execute(select(Empresa)).scalar_one()
        e = Equipo(tenant_id=t.id, empresa_id=emp.id, tipo="portatil", marca="Dell", modelo="Latitude", numero_serie="D-77", estado="por_preparar")
        pl = PlantillaConfig(tenant_id=t.id, nombre="Portátil nuevo", tipo_equipo="portatil", pasos=["Actualizar", "Cifrar el disco"], activa=True)
        db.add_all([e, pl])
        db.commit()
        eid, plid = e.id, pl.id
    c = _entrar(web, tec, fabrica)
    assert c.get(f"/equipos/{eid}").status_code == 404  # aún no es suyo
    g = _entrar(web, coord, fabrica)
    assert "Asignar a Técnica Uno" in _ok(g, f"/equipos/{eid}").text
    r = g.post(f"/equipos/{eid}/configurar", data={"csrf": g.csrf, "plantilla": str(plid), "tecnico": str(tec.id)}, follow_redirects=True)
    assert "asignada a Técnica Uno" in r.text
    assert tec.id in _avisados(t.id, "Configuración asignada: Portátil nuevo")
    assert "Configuraciones a tu cargo" in _ok(c, "/inicio").text and "Portátil nuevo" in _ok(c, f"/equipos/{eid}").text
    with nueva_sesion(t.id) as db:
        cf = db.execute(select(ConfiguracionEquipo)).scalar_one()
        assert cf.tecnico_id == tec.id and db.get(Equipo, eid).estado == "preparando"
    for i in (0, 1):
        c.post(f"/configuraciones/{cf.id}/paso", data={"csrf": c.csrf, "indice": str(i), "hecho": "1"})
    assert "Configuraciones a tu cargo" not in _ok(c, "/inicio").text  # terminada


def test_api_movil_escalar_destacar_y_seguir(web, fabrica):
    from tests.test_it import _api
    t, tec, coord, n = _base(fabrica)
    c, cab = _api(web, tec, fabrica)
    assert {x["clave"] for x in c.get("/api/v1/escalado/tipos", headers=cab).json()["tipos"]} == {"apoyo", "administracion", "externo", "conflicto", "otros"}
    assert c.post(f"/api/v1/tickets/{n}/escalar", headers=cab | {"Idempotency-Key": "e1"}, json={"tipo": "apoyo", "motivo": " "}).status_code == 400
    assert c.post(f"/api/v1/tickets/{n}/escalar", headers=cab | {"Idempotency-Key": "e2"}, json={"tipo": "conflicto", "motivo": "El cliente amenaza con irse"}).status_code == 200
    assert c.post(f"/api/v1/tickets/{n}/escalar", headers=cab | {"Idempotency-Key": "e2"}, json={"tipo": "conflicto", "motivo": "repetida"}).status_code == 200  # misma clave: no duplica
    c.post(f"/api/v1/tickets/{n}/marca/destacado", headers=cab | {"Idempotency-Key": "d1"}, json={"nota": "Llamar mañana"})
    assert c.post(f"/api/v1/tickets/{n}/marca/seguimiento", headers=cab | {"Idempotency-Key": "s1"}, json={}).status_code == 403
    d = c.get(f"/api/v1/tickets/{n}", headers=cab).json()
    assert d["escalado"]["tipo_texto"] == "Situación de conflicto" and d["destacado"] == {"nota": "Llamar mañana"} and d["puede_seguir"] is False
    assert c.get("/api/v1/tickets", headers=cab).json()["tickets"][0]["escalado"] is True
    m = c.get("/api/v1/marcas", headers=cab).json()
    assert m["destacados"][0]["nota"] == "Llamar mañana" and m["seguimiento"] == []
    g, gcab = _api(web, coord, fabrica)
    g.post(f"/api/v1/tickets/{n}/marca/seguimiento", headers=gcab | {"Idempotency-Key": "s2"}, json={})
    c.post(f"/api/v1/tickets/{n}/mensajes", headers=cab | {"Idempotency-Key": "m1"}, json={"texto": "Revisado en remoto", "interno": True})
    mg = g.get("/api/v1/marcas", headers=gcab).json()
    assert mg["seguimiento"][0]["sin_leer"] >= 1 and any("Revisado en remoto" in x["texto"] for x in mg["novedades"])
    g.post("/api/v1/marcas/leidas", headers=gcab)
    assert g.get("/api/v1/marcas", headers=gcab).json()["seguimiento"][0]["sin_leer"] == 0
    c.post(f"/api/v1/tickets/{n}/marca/destacado", headers=cab | {"Idempotency-Key": "d2"}, json={"quitar": True})
    assert c.get("/api/v1/marcas", headers=cab).json()["destacados"] == []
    with nueva_sesion(t.id) as db:
        assert len(db.execute(select(Escalado)).scalars().all()) == 1
